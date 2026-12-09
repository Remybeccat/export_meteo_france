"""Interface Streamlit pour les données horaires Météo-France."""
import calendar
from datetime import date, timedelta
import os

import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from degree_days import show_degree_days
from meteo_france import (
    ACCESS_TOKEN, API_KEY, APPLICATION_ID, MeteoFranceAuth, MeteoFranceError, check_access, fetch_hourly,
)
from station_picker import select_station
from weather_charts import show_weather_charts
from weather_epw import ESSENTIAL, epw_rows, hourly_index, prepare_weather, write_epw


def _configured_value(name):
    try:
        value = st.secrets.get(name, "")
    except StreamlitSecretNotFoundError:
        value = ""
    if isinstance(value, str) and value.strip():
        return value.strip(), "les secrets Streamlit"
    value = os.getenv(name, "").strip()
    return value, "une variable d’environnement" if value else ""


def _access_controls(station):
    app_id, app_source = _configured_value("METEOFRANCE_APP_ID")
    api_key, key_source = _configured_value("METEOFRANCE_API_KEY")
    modes = {
        API_KEY: "Clé API",
        ACCESS_TOKEN: "Jeton OAuth2",
        APPLICATION_ID: "OAuth2 automatique",
    }
    default = APPLICATION_ID if app_id else API_KEY
    mode = st.radio("Accès Météo-France", list(modes), index=list(modes).index(default),
                    format_func=modes.__getitem__, horizontal=True)
    label, hint, value, source = {
        API_KEY: ("Clé API Météo-France", "Clé créée en mode API Key sur le portail.", api_key, key_source),
        ACCESS_TOKEN: ("Jeton OAuth2 Météo-France", "Jeton temporaire obtenu avec Generate Token.", "", ""),
        APPLICATION_ID: ("Identifiant d’application OAuth2", "Valeur qui suit Basic dans la commande curl du portail.", app_id, app_source),
    }[mode]
    if value:
        st.caption(f"Identifiant chargé depuis {source}.")
    else:
        value = st.text_input(label, type="password", help=hint, key=f"meteo_secret_{mode}")
    auth = st.session_state.get("meteo_auth")
    if auth is None or not auth.matches(mode, value):
        auth = MeteoFranceAuth(mode, value)
        st.session_state["meteo_auth"] = auth
    if st.button("Tester l’accès à l’API"):
        try:
            with st.spinner(f"Vérification de l’accès à la station {station.name}…"):
                check_access(auth, station.code)
        except MeteoFranceError as exc:
            st.error(str(exc))
        else:
            st.success(f"Accès confirmé pour {station.name} ({station.code}).")
    return auth


def show_meteo_france():
    today = date.today()
    default_year = today.year - 1
    station = select_station()
    st.subheader("Période et récupération")
    period = st.radio("Période", ["Année civile", "Dates personnalisées"], horizontal=True)
    auth = _access_controls(station)
    with st.form("meteo_france_hourly"):
        if period == "Année civile":
            year = int(st.number_input("Année des observations", 1850, default_year, default_year, step=1))
            start, end = date(year, 1, 1), date(year, 12, 31)
        else:
            col_start, col_end = st.columns(2)
            start = col_start.date_input(
                "Premier jour local", date(default_year, 1, 1), date(1850, 1, 1), today - timedelta(days=1),
                format="DD/MM/YYYY",
            )
            end = col_end.date_input(
                "Dernier jour local inclus", date(default_year, 12, 31), date(1850, 1, 1), today - timedelta(days=1),
                format="DD/MM/YYYY",
            )
            year = start.year

        is_annual = start == date(year, 1, 1) and end == date(year, 12, 31)
        with st.expander("Options de traitement"):
            backup = st.text_input(
                "Identifiant d’une station solaire de secours (facultatif)",
                placeholder="Ex. 75114001 pour Paris-Montsouris",
                help="Les observations de cette station sont utilisées aux heures où le global d’Orly ou de la station sélectionnée manque.",
            ).strip()
            basis_option = st.selectbox(
                "Traitement de la colonne DIR",
                ["Calcul à partir de GLO et DIF", "DIR mesuré sur plan normal", "DIR mesuré sur plan horizontal"],
                help="Choisis la nature de DIR uniquement si elle est confirmée pour les stations utilisées. Si DIF manque, le calcul utilise le modèle d’Erbs.",
            )
            basis = {
                "Calcul à partir de GLO et DIF": "ignore",
                "DIR mesuré sur plan normal": "normal",
                "DIR mesuré sur plan horizontal": "horizontal",
            }[basis_option]
            fill_gaps = st.checkbox("Interpoler les trous météo de 3 heures ou moins")
            include_leap = st.checkbox(
                "Conserver le 29 février dans l’EPW si l’année est bissextile (8 784 h)",
                help="Par défaut, le fichier EPW contient 8 760 lignes. Le CSV conserve les dates réelles.",
            )
        submitted = st.form_submit_button("Récupérer les données et préparer les exports", type="primary")

    settings = (station, start, end, backup, basis, fill_gaps, include_leap)
    if submitted:
        st.session_state.pop("meteo_france_result", None)
        if start > end:
            st.error("Le dernier jour doit être égal ou postérieur au premier.")
            return
        if backup and (len(backup) != 8 or not backup.isascii() or not backup.isdecimal()):
            st.error("L’identifiant de la station solaire doit contenir 8 chiffres.")
            return

        index = hourly_index(start, end, station)
        try:
            with st.spinner("Commande et récupération des observations horaires…"):
                raw = fetch_hourly(auth, station.code, index[0], index[-1])
                solar_raw = None
                backup_warning = None
                if backup and backup != station.code:
                    try:
                        solar_raw = fetch_hourly(auth, backup, index[0], index[-1])
                    except MeteoFranceError as exc:
                        backup_warning = f"Station solaire {backup} indisponible. {exc}"
                wx = prepare_weather(raw, index, station, solar_raw, backup, basis, 3 if fill_gaps else 0)
        except (MeteoFranceError, ValueError) as exc:
            st.error(str(exc))
            return

        epw, epw_warning = None, None
        if is_annual:
            used_backup = backup if backup and wx["station_solaire"].eq(backup).any() else ""
            try:
                epw = write_epw(wx, station, year, include_leap, used_backup)
            except ValueError as exc:
                epw_warning = str(exc)
        st.session_state["meteo_france_result"] = settings, raw, wx, backup_warning, epw, epw_warning

    saved = st.session_state.get("meteo_france_result")
    if saved is None or saved[0] != settings:
        return
    _, raw, wx, backup_warning, epw, epw_warning = saved
    if backup_warning:
        st.warning(backup_warning)
    st.caption(f"{station.name} · du {start:%d/%m/%Y} au {end:%d/%m/%Y} · UTC{station.utc_offset:+d} fixe")
    show_weather_charts(wx, raw, station.utc_offset)
    st.subheader("Couverture et téléchargements")
    counts = wx[list(ESSENTIAL)].notna().sum()
    coverage = pd.DataFrame({
        "Variable": counts.index.map(ESSENTIAL.get),
        "Heures disponibles": counts.to_numpy(),
        "Heures manquantes": (len(wx) - counts).to_numpy(),
    })
    st.dataframe(coverage, hide_index=True)
    if wx["global_horizontal_Wh_m2"].isna().any():
        st.info("Pour compléter le global solaire, renseigne une station solaire de secours dans les options.")

    prefix = f"{station.code}_{start.isoformat()}_{end.isoformat()}"
    cleaned_csv = wx.to_csv(sep=";", decimal=",").encode("utf-8-sig")
    raw_csv = raw.to_csv(sep=";").encode("utf-8-sig")
    col_csv, col_raw, col_epw = st.columns(3)
    col_csv.download_button("CSV horaire traité", cleaned_csv, f"meteo_{prefix}.csv", "text/csv")
    col_raw.download_button("CSV brut Météo-France", raw_csv, f"meteo_brut_{prefix}.csv", "text/csv")
    if epw_warning:
        st.warning(epw_warning)
    elif epw is not None:
        col_epw.download_button("Fichier météo IES VE (.epw)", epw, f"meteo_{station.code}_{year}.epw", "application/octet-stream")
        if calendar.isleap(year) and not include_leap:
            st.caption("Le 29 février figure dans les CSV. L’EPW contient 8 760 heures.")
        if epw_rows(wx, station, year, include_leap)["ciel_dixiemes"].isna().any():
            st.caption("Les heures sans nébulosité mesurée portent le code EPW de donnée manquante.")
    else:
        st.caption("Sélectionne une année civile complète pour générer un EPW.")
    with st.expander("Aperçu horaire et provenance des données"):
        st.dataframe(wx.head(168))
    show_degree_days(raw, wx.index, station.utc_offset, prefix)
