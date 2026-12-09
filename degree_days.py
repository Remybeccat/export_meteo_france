"""DJU de chauffage à partir des extrêmes horaires Météo-France."""
from datetime import timedelta, timezone

import pandas as pd
import streamlit as st

from weather_epw import HOUR, observed_number


def calculate_degree_days(raw, index, utc_offset, reference):
    local_starts = (index.tz_convert(timezone(timedelta(hours=utc_offset))) - HOUR).tz_localize(None)
    observations = raw.reindex(index)
    lows = observed_number(observations, "TN", -70, 70)
    highs = observed_number(observations, "TX", -70, 70)
    valid = lows.le(highs)
    extrema = pd.DataFrame({"Tmin (°C)": lows.where(valid), "Tmax (°C)": highs.where(valid)})
    extrema.index = local_starts
    days = extrema.resample("D")
    daily = days.agg({"Tmin (°C)": "min", "Tmax (°C)": "max"})
    coverage = days["Tmin (°C)"].count()
    daily = daily.where(coverage.eq(24), axis=0)
    low, high = daily["Tmin (°C)"], daily["Tmax (°C)"]
    meteo = (reference - (low + high) / 2).clip(lower=0)
    costic = (reference - low) * (0.08 + 0.42 * (reference - low) / (high - low).where(high.gt(low)))
    costic = costic.mask(reference >= high, meteo).mask(reference <= low, 0)
    return daily.assign(**{"DJU météo": meteo, "DJU COSTIC": costic, "Heures valides": coverage})


@st.fragment
def show_degree_days(raw, index, utc_offset, prefix):
    with st.expander("DJU de chauffage"):
        st.caption("Calcul sur les extrêmes horaires Météo-France TN et TX. Chaque journée calculée comporte 24 paires valides.")
        reference = st.number_input("Température de base DJU (°C)", -30.0, 50.0, 18.0, step=0.5)
        scale = st.radio("Échelle DJU", ["Journalière", "Mensuelle"], horizontal=True)
        daily = calculate_degree_days(raw, index, utc_offset, reference)
        valid_days = daily["DJU météo"].count()
        if not valid_days:
            st.info("Aucune journée complète de TN et TX sur la période sélectionnée.")
            return
        columns = st.columns(3)
        columns[0].metric("DJU météo", f"{daily['DJU météo'].sum():.2f}")
        columns[1].metric("DJU COSTIC", f"{daily['DJU COSTIC'].sum():.2f}")
        columns[2].metric("Jours calculés", f"{valid_days} / {len(daily)}")

        if scale == "Mensuelle":
            totals = daily[["DJU météo", "DJU COSTIC"]].resample("MS").sum(min_count=1)
            totals["Jours calculés"] = daily["DJU météo"].resample("MS").count()
            totals["Jours de la période"] = daily.resample("MS").size()
            totals.index = totals.index.strftime("%m/%Y")
            totals.index.name = "Mois"
        else:
            totals = daily.copy()
            totals.index = totals.index.strftime("%d/%m/%Y")
            totals.index.name = "Date"
        st.dataframe(totals.round(2), width="stretch")
        st.download_button(
            "Télécharger les DJU (CSV)", totals.to_csv(sep=";", decimal=",").encode("utf-8-sig"),
            f"dju_{prefix}_{scale.lower()}.csv", "text/csv",
        )
