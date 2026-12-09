"""Courbes interactives des séries traitées et des paramètres horaires bruts."""
from datetime import timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

PANELS = {
    "Température et point de rosée": ("°C", {"temperature_C": "Température", "rosee_C": "Point de rosée"}),
    "Humidité relative": ("%", {"humidite_pct": "Humidité relative"}),
    "Rayonnement solaire": (
        "Wh/m² sur l’heure",
        {"global_horizontal_Wh_m2": "Global horizontal", "diffus_horizontal_Wh_m2": "Diffus horizontal",
         "direct_normal_Wh_m2": "Direct normal"},
    ),
    "Vitesse du vent": ("m/s", {"vent_ms": "Vitesse du vent"}),
    "Direction du vent": ("°", {"direction_deg": "Direction du vent"}),
    "Pression station": ("hPa", {"pression_hPa": "Pression station"}),
    "Précipitations": ("mm sur l’heure", {"pluie_mm": "Précipitations"}),
    "Nébulosité": ("dixièmes", {"ciel_dixiemes": "Nébulosité totale"}),
    "Visibilité": ("km", {"visibilite_km": "Visibilité"}),
}


@st.fragment
def show_weather_charts(weather, raw, utc_offset):
    st.subheader("Graphiques horaires")
    options = list(PANELS)
    raw_parameters = [
        column for column in raw.columns
        if column not in {"NUM_POSTE", "NOM_USUEL", "LAT", "LON", "ALTI"}
        and not (column.startswith("Q") and column[1:] in raw.columns)
        and pd.to_numeric(raw[column].astype(str).str.replace(",", ".", regex=False), errors="coerce").notna().any()
    ]
    if raw_parameters:
        options.append("Paramètre brut Météo-France")

    panel = st.selectbox("Variable à visualiser", options)
    if panel == "Paramètre brut Météo-France":
        column = st.selectbox("Code du paramètre", sorted(raw_parameters))
        values = pd.to_numeric(raw[column].astype(str).str.replace(",", ".", regex=False), errors="coerce")
        data = values.reindex(weather.index).to_frame(column)
        unit, labels = "Unité du paramètre Météo-France", {column: column}
        st.caption("Valeurs source, telles que retournées par l’API avant contrôle qualité et conversion.")
    else:
        unit, labels = PANELS[panel]
        data = weather.assign(pression_hPa=weather["pression_Pa"] / 100)[list(labels)]

    if not data.notna().any().any():
        st.info("Aucune valeur disponible pour cette variable sur la période.")
        return

    local_end = data.index.tz_convert(timezone(timedelta(hours=utc_offset))).tz_localize(None)
    figure = go.Figure()
    for column, label in labels.items():
        values = data[column].to_numpy(dtype=float)
        if column == "pluie_mm":
            trace = go.Bar(x=local_end, y=values, name=label)
        else:
            mode = "markers" if column == "direction_deg" else "lines"
            trace = go.Scattergl(x=local_end, y=values, name=label, mode=mode, connectgaps=False)
        figure.add_trace(trace)
    figure.update_layout(
        height=470,
        margin=dict(l=12, r=16, t=16, b=24),
        xaxis_title=f"Fin de l’heure locale standard (UTC{utc_offset:+d})",
        yaxis_title=unit,
        hovermode="x unified",
        legend=dict(orientation="h", y=1.05, yanchor="bottom"),
    )
    figure.update_xaxes(rangeslider_visible=True, tickformat="%d/%m/%y", hoverformat="%d/%m/%Y %H:%M")
    st.plotly_chart(figure, width="stretch", config={"displaylogo": False, "scrollZoom": True})
