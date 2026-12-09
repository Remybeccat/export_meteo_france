"""Courbes horaires des variables traitées et des paramètres bruts."""
from dataclasses import dataclass
from datetime import timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

TREATED = {
    "temperature_C": ("Température", "°C"),
    "rosee_C": ("Point de rosée", "°C"),
    "humidite_pct": ("Humidité relative", "%"),
    "global_horizontal_Wh_m2": ("Global horizontal", "Wh/m²"),
    "diffus_horizontal_Wh_m2": ("Diffus horizontal", "Wh/m²"),
    "direct_normal_Wh_m2": ("Direct normal", "Wh/m²"),
    "vent_ms": ("Vitesse du vent", "m/s"),
    "direction_deg": ("Direction du vent", "°"),
    "pression_hPa": ("Pression station", "hPa"),
    "pluie_mm": ("Précipitations", "mm"),
    "ciel_dixiemes": ("Nébulosité totale", "dixièmes"),
    "visibilite_km": ("Visibilité", "km"),
}


# Unités des mesures brutes selon le descriptif horaire de Météo-France.
RAW_UNITS = {
    **dict.fromkeys("T TD TN TX TW T10 T20 T50 T100 TNSOL TN50 TCHAUSSEE".split(), "°C"),
    **dict.fromkeys("U UN UX".split(), "%"),
    **dict.fromkeys("FF FF2 FXY FXI FXI2 FXI3S".split(), "m/s"),
    **dict.fromkeys("DD DD2 DXY DXI DXI2 DXI3S".split(), "°"),
    **dict.fromkeys("PSTAT PMER PMERMIN TSV".split(), "hPa"),
    **dict.fromkeys("GLO GLO2 DIR DIR2 DIF DIF2 INFRAR INFRAR2".split(), "J/cm²"),
    **dict.fromkeys("N NBAS N1 N2 N3 N4".split(), "octas"),
    **dict.fromkeys("DRR1 INS DG DHUMEC DHUMI40 DHUMI80 DVV200".split(), "min"),
    "RR1": "mm",
    "VV": "m",
    "UABS": "g/m³",
}

METADATA_COLUMNS = {"NUM_POSTE", "NOM_USUEL", "LAT", "LON", "ALTI"}


@dataclass(frozen=True)
class WeatherSeries:
    label: str
    unit: str
    values: pd.Series
    style: str = "lines"


def collect_series(weather, raw):
    data = weather.assign(pression_hPa=weather["pression_Pa"] / 100)
    series = {}
    for key, (label, unit) in TREATED.items():
        values = data[key]
        if values.notna().any():
            style = {"pluie_mm": "bar", "direction_deg": "markers"}.get(key, "lines")
            series[key] = WeatherSeries(label, unit, values, style)

    for column in sorted(raw.columns):
        if column in METADATA_COLUMNS or (column.startswith("Q") and column[1:] in raw.columns):
            continue
        values = pd.to_numeric(raw[column].astype(str).str.replace(",", ".", regex=False), errors="coerce")
        if values.notna().any():
            unit = RAW_UNITS.get(column, f"Unité native de {column}")
            style = "bar" if column == "RR1" else "markers" if unit == "°" else "lines"
            series[f"brut:{column}"] = WeatherSeries(f"{column} (brut)", unit, values.reindex(weather.index), style)
    return series


def build_weather_figure(series, utc_offset):
    units = list(dict.fromkeys(item.unit for item in series))
    axis_ids = dict(zip(units, ("y", "y2")))
    local_end = series[0].values.index.tz_convert(timezone(timedelta(hours=utc_offset))).tz_localize(None)
    figure = go.Figure()
    for item in series:
        style = dict(
            x=local_end, y=item.values.to_numpy(dtype=float), name=item.label, yaxis=axis_ids[item.unit],
            hovertemplate=f"%{{y:.2f}} {item.unit}",
        )
        if item.style == "bar":
            trace = go.Bar(**style)
        else:
            trace = go.Scattergl(**style, mode=item.style, connectgaps=False)
        figure.add_trace(trace)

    figure.update_layout(
        height=470,
        margin=dict(l=12, r=16, t=16, b=24),
        xaxis_title=f"Fin de l’heure locale standard (UTC{utc_offset:+d})",
        yaxis=dict(title=units[0], automargin=True),
        hovermode="x unified",
        barmode="overlay",
        legend=dict(orientation="h", y=1.05, yanchor="bottom"),
    )
    if len(units) == 2:
        figure.update_layout(yaxis2=dict(
            title=units[1], overlaying="y", side="right", showgrid=False, automargin=True,
        ))
    figure.update_xaxes(rangeslider_visible=True, tickformat="%d/%m/%y", hoverformat="%d/%m/%Y %H:%M")
    return figure


@st.fragment
def show_weather_charts(weather, raw, utc_offset):
    st.subheader("Graphiques horaires")
    series = collect_series(weather, raw)
    if not series:
        st.info("Aucune variable disponible sur cette période.")
        return

    defaults = [key for key in ("temperature_C", "rosee_C") if key in series]
    selected = st.multiselect(
        "Variables à afficher",
        options=list(series),
        default=defaults or [next(iter(series))],
        format_func=lambda key: f"{series[key].label} · {series[key].unit}",
        help="Ajoute ou retire chaque courbe individuellement. Le graphique accepte deux unités différentes.",
    )
    if not selected:
        return

    selected_series = [series[key] for key in selected]
    units = list(dict.fromkeys(item.unit for item in selected_series))
    visible = [item for item in selected_series if item.unit in units[:2]]
    if len(units) > 2:
        omitted = ", ".join(item.label for item in selected_series if item.unit not in units[:2])
        st.warning(f"Deux unités par graphique. Variables non affichées : {omitted}. Retire une unité pour les afficher.")
    if any(key.startswith("brut:") for key in selected):
        st.caption("Les variables brutes affichent les valeurs de l’API avant contrôle qualité et conversion.")

    figure = build_weather_figure(visible, utc_offset)
    st.plotly_chart(figure, width="stretch", config={"displaylogo": False, "scrollZoom": True})
