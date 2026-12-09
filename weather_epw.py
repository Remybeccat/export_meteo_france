"""Normalisation des observations de fin d'heure et export EnergyPlus Weather."""
import calendar
import csv
from dataclasses import dataclass
from datetime import timedelta, timezone
from io import StringIO

import numpy as np
import pandas as pd
from pvlib.irradiance import erbs
from pvlib.solarposition import get_solarposition

HOUR = pd.Timedelta(hours=1)
J_CM2_TO_WH_M2 = 10_000 / 3600


@dataclass(frozen=True)
class Station:
    name: str
    code: str
    latitude: float
    longitude: float
    altitude: float
    utc_offset: int = 1
    wmo: str = ""


ORLY = Station("Orly - Athis-Mons", "91027002", 48.71806, 2.39694, 86, wmo="07149")

ESSENTIAL = {
    "temperature_C": "Température",
    "rosee_C": "Point de rosée",
    "humidite_pct": "Humidité relative",
    "pression_Pa": "Pression station",
    "vent_ms": "Vitesse de vent",
    "direction_deg": "Direction de vent",
    "global_horizontal_Wh_m2": "Global horizontal",
    "diffus_horizontal_Wh_m2": "Diffus horizontal",
    "direct_normal_Wh_m2": "Direct normal",
}


def hourly_index(first_day, last_day, station):
    """Séquence des fins d'heure UTC de jours exprimés en heure locale standard."""
    tz = timezone(timedelta(hours=station.utc_offset))
    start = pd.Timestamp(first_day, tz=tz) + HOUR
    end = pd.Timestamp(last_day, tz=tz) + pd.Timedelta(days=1)
    return pd.date_range(start, end, freq="h", name="fin_heure_utc").tz_convert("UTC")


def observed_number(data, name, minimum, maximum):
    if name not in data:
        return pd.Series(np.nan, index=data.index)
    number = pd.to_numeric(data[name].astype(str).str.strip().str.replace(",", ".", regex=False), errors="coerce")
    valid = number.between(minimum, maximum)
    if f"Q{name}" in data:
        quality = pd.to_numeric(data[f"Q{name}"].astype(str).str.strip(), errors="coerce")
        valid &= quality.ne(2).fillna(True)
    return number.where(valid)


def _fill_short_gaps(values, max_hours):
    missing = values.isna()
    group = missing.ne(missing.shift(fill_value=False)).cumsum()
    length = missing.groupby(group).transform("sum")
    eligible = missing & length.le(max_hours)
    filled = values.interpolate(limit_area="inside")
    return values.mask(eligible, filled)


def _solar_position(index, station):
    samples = np.arange(2.5, 60, 5)
    times = (index.repeat(len(samples)) - pd.to_timedelta(np.tile(samples, len(index)), unit="min"))
    positions = get_solarposition(times, station.latitude, station.longitude, station.altitude)
    elevation = positions["elevation"].to_numpy().reshape(len(index), len(samples))
    cosine = np.clip(np.sin(np.deg2rad(elevation)), 0, None)
    # Inclut les petits intervalles où le soleil franchit l'horizon.
    edges = get_solarposition(index.append(index - HOUR), station.latitude, station.longitude, station.altitude)
    above_horizon = (elevation.max(axis=1) > -0.833) | (
        edges["elevation"].to_numpy().reshape(2, len(index)).max(axis=0) > -0.833
    )
    return pd.Series(cosine.mean(axis=1), index=index), pd.Series(~above_horizon, index=index)


def prepare_weather(raw, index, station, solar_raw=None, solar_station="", direct_basis="ignore", gap_hours=0):
    """Retourne des données horaires avec la provenance de chaque reconstitution."""
    data = raw.reindex(index)
    wx = pd.DataFrame(index=index)
    wx["temperature_C"] = observed_number(data, "T", -70, 70)
    wx["rosee_C"] = observed_number(data, "TD", -70, 70)
    wx["humidite_pct"] = observed_number(data, "U", 1, 100)
    wx["vent_ms"] = observed_number(data, "FF", 0, 40)
    wx["direction_deg"] = observed_number(data, "DD", 0, 360)
    wx["pression_Pa"] = 100 * observed_number(data, "PSTAT", 310, 1200)
    wx["ciel_dixiemes"] = (10 / 8 * observed_number(data, "N", 0, 8)).round()
    wx["pluie_mm"] = observed_number(data, "RR1", 0, 500)
    wx["visibilite_km"] = observed_number(data, "VV", 0, 160_000) / 1000

    interpolated = pd.Series("", index=index)
    if gap_hours:
        for column in ("temperature_C", "rosee_C", "humidite_pct", "vent_ms", "pression_Pa"):
            series = wx[column]
            filled = _fill_short_gaps(series, gap_hours)
            changed = series.isna() & filled.notna()
            interpolated.loc[changed] += column + " "
            wx[column] = filled
        # Dérouler les angles relevés évite une interpolation par le sud entre 350 et 10°.
        direction = wx["direction_deg"].dropna()
        unwrapped = pd.Series(np.rad2deg(np.unwrap(np.deg2rad(direction))), index=direction.index)
        filled = _fill_short_gaps(unwrapped.reindex(index), gap_hours) % 360
        changed = wx["direction_deg"].isna() & filled.notna() & wx["vent_ms"].ne(0)
        interpolated.loc[changed] += "direction_deg "
        wx.loc[changed, "direction_deg"] = filled[changed]
    wx["champs_interpoles"] = interpolated.str.strip()
    wx.loc[wx["vent_ms"].eq(0), "direction_deg"] = 0

    temp, dew, rh = wx["temperature_C"], wx["rosee_C"], wx["humidite_pct"]
    alpha = 17.625 * temp / (243.04 + temp) + np.log(rh / 100)
    derived_dew = 243.04 * alpha / (17.625 - alpha)
    derived_rh = (100 * np.exp(17.625 * dew / (243.04 + dew) - 17.625 * temp / (243.04 + temp))).clip(1, 100)
    wx["rosee_calculee"] = dew.isna() & derived_dew.notna()
    wx["humidite_calculee"] = rh.isna() & derived_rh.notna()
    wx["rosee_C"] = dew.fillna(derived_dew)
    wx["humidite_pct"] = rh.fillna(derived_rh)

    sea_pressure = observed_number(data, "PMER", 850, 1120) * 100
    layer_kelvin = temp + 273.15 + 0.00325 * station.altitude
    pressure = sea_pressure * np.exp(-9.80665 * station.altitude / (287.05 * layer_kelvin))
    wx["pression_estimee"] = wx["pression_Pa"].isna() & pressure.notna()
    wx["pression_Pa"] = wx["pression_Pa"].fillna(pressure)

    cos_zenith, night = _solar_position(index, station)
    def solar(name, source):
        return observed_number(source, name, 0, 1600 / J_CM2_TO_WH_M2) * J_CM2_TO_WH_M2

    ghi, dhi, direct = (solar(name, data) for name in ("GLO", "DIF", "DIR"))
    wx["station_solaire"] = station.code
    if solar_raw is not None:
        backup = solar_raw.reindex(index)
        use_backup = ghi.isna() & solar("GLO", backup).notna()
        ghi = ghi.mask(use_backup, solar("GLO", backup))
        dhi = dhi.mask(use_backup, solar("DIF", backup))
        direct = direct.mask(use_backup, solar("DIR", backup))
        wx.loc[use_backup, "station_solaire"] = solar_station
    wx.loc[ghi.isna(), "station_solaire"] = ""
    irradiance_zero = ghi.eq(0) | (ghi.isna() & night)
    absent_night = ghi.isna() & night
    ghi = ghi.mask(absent_night, 0)
    wx["global_nuit_reconstitue"] = absent_night

    # L'angle utilisé pour la conversion représente l'intervalle de mesure.
    # Erbs accepte les flux horaires moyens dont la valeur numérique est celle des Wh/m² sur une heure.
    estimated = erbs(
        ghi.to_numpy(), np.rad2deg(np.arccos(cos_zenith.to_numpy())), index - HOUR / 2,
    ).set_axis(index)
    ghi_dhi_valid = ghi.gt(0) & dhi.le(ghi + J_CM2_TO_WH_M2)
    dhi = dhi.clip(upper=ghi).where(ghi_dhi_valid)
    observed_dni = direct.where(ghi.gt(0))
    if direct_basis == "horizontal":
        observed_dni = observed_dni.div(cos_zenith.where(cos_zenith.ge(0.065)))
    elif direct_basis == "ignore":
        observed_dni[:] = np.nan
    observed_dni = observed_dni.where(observed_dni.le(1500) & (observed_dni * cos_zenith).le(ghi + 3))
    dni_from_diffuse = (ghi - dhi).div(cos_zenith.where(cos_zenith.ge(0.065)))
    dni_from_diffuse = dni_from_diffuse.where(dni_from_diffuse.le(1500))
    dni_from_diffuse = dni_from_diffuse.mask(ghi_dhi_valid & (ghi - dhi).le(1), 0)

    dni = observed_dni.fillna(dni_from_diffuse).fillna(estimated["dni"])
    dhi_from_direct = (ghi - observed_dni * cos_zenith).clip(lower=0)
    wx["direct_origine"] = np.select(
        [irradiance_zero, observed_dni.notna(), dni_from_diffuse.notna(), ghi.notna()],
        ["nul (global nul ou nuit)", "mesure DIR", "bilan GLO-DIF", "Erbs"], default="",
    )
    wx["diffus_origine"] = np.select(
        [irradiance_zero, ghi_dhi_valid, dhi_from_direct.notna(), ghi.notna()],
        ["nul (global nul ou nuit)", "mesure DIF", "bilan GLO-DIR", "Erbs"], default="",
    )
    wx["global_horizontal_Wh_m2"] = ghi
    wx["diffus_horizontal_Wh_m2"] = dhi.fillna(dhi_from_direct).fillna(estimated["dhi"]).mask(irradiance_zero, 0)
    wx["direct_normal_Wh_m2"] = dni.mask(irradiance_zero, 0)
    return wx


def epw_rows(weather, station, year, include_leap=False):
    """Associe chaque fin d'heure UTC à la date et à l'heure EPW de son intervalle."""
    expected = hourly_index(f"{year}-01-01", f"{year}-12-31", station)
    if not weather.index.equals(expected):
        raise ValueError("L’export EPW nécessite une année civile complète en heure locale standard.")
    if not include_leap:
        local_starts = expected.tz_convert(timezone(timedelta(hours=station.utc_offset))) - HOUR
        weather = weather.loc[~((local_starts.month == 2) & (local_starts.day == 29))]
    return weather


def write_epw(weather, station, year, include_leap=False, solar_station=""):
    data = epw_rows(weather, station, year, include_leap)
    gaps = data[list(ESSENTIAL)].isna().sum()
    if gaps.any():
        detail = ", ".join(f"{ESSENTIAL[column]} ({count} h)" for column, count in gaps.items() if count)
        raise ValueError(f"Données manquantes pour générer l’EPW. {detail}.")
    data = data.copy()
    data.index = data.index.tz_convert(timezone(timedelta(hours=station.utc_offset))) - HOUR
    leap = "Yes" if include_leap and calendar.isleap(year) else "No"
    weekdays = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

    output = StringIO()
    writer = csv.writer(output, lineterminator="\n")
    epw_name = station.name.replace(",", " ").replace("\r", " ").replace("\n", " ")
    writer.writerows([
        ("LOCATION", epw_name, "", "FRA", "Meteo-France", station.wmo or station.code,
         station.latitude, station.longitude, station.utc_offset, station.altitude),
        ("DESIGN CONDITIONS", 0),
        ("TYPICAL/EXTREME PERIODS", 0),
        ("GROUND TEMPERATURES", 0),
        ("HOLIDAYS/DAYLIGHT SAVINGS", leap, 0, 0, 0),
        ("COMMENTS 1", f"Meteo-France {station.code}. Observed year {year}. Standard local time."),
        ("COMMENTS 2", f"Solar backup {solar_station or 'none'}. See companion CSV for reconstructed values."),
        ("DATA PERIODS", 1, 1, "Data", weekdays[data.index[0].weekday()], "1/1", "12/31"),
    ])

    def optional(value, missing, precision=0):
        return round(value, precision) if pd.notna(value) else missing

    for h in data.itertuples():
        writer.writerow([
            h.Index.year, h.Index.month, h.Index.day, h.Index.hour + 1, 60, "?0" * 23,
            round(h.temperature_C, 2), round(h.rosee_C, 2), round(h.humidite_pct), round(h.pression_Pa),
            9999, 9999, 9999, round(h.global_horizontal_Wh_m2), round(h.direct_normal_Wh_m2),
            round(h.diffus_horizontal_Wh_m2), 999999, 999999, 999999, 9999,
            round(h.direction_deg) % 360, round(h.vent_ms, 2), optional(h.ciel_dixiemes, 99),
            99, optional(h.visibilite_km, 9999, 3), 99999, 9, 999999999, 999, 0.999,
            999, 99, 999, optional(h.pluie_mm, 999, 1), 1 if pd.notna(h.pluie_mm) else 99,
        ])
    # Plusieurs versions de VE lisent les fichiers météo en ASCII.
    return output.getvalue().encode("ascii", errors="replace")
