"""Catalogue des postes horaires, carte et recherche d'adresse."""
from html import escape
from pathlib import Path
import re

import folium
from folium.plugins import FastMarkerCluster
import numpy as np
import pandas as pd
import requests
import streamlit as st
from streamlit_folium import st_folium

from weather_epw import ORLY, Station

GEOCODER = "https://data.geopf.fr/geocodage/search"
CATALOGUE = Path(__file__).with_name("stations_metropole.csv")


@st.cache_data(show_spinner=False)
def load_catalogue():
    return pd.read_csv(CATALOGUE, dtype={"code": str, "departement": str}).set_index("code")


def geocode(address):
    response = requests.get(GEOCODER, params={"q": address, "index": "address", "limit": 5}, timeout=(5, 10))
    response.raise_for_status()
    results = []
    for feature in response.json()["features"]:
        longitude, latitude = feature["geometry"]["coordinates"][:2]
        # Le catalogue couvre la France métropolitaine.
        if 41 <= latitude <= 52 and -6 <= longitude <= 10:
            results.append((feature["properties"]["label"], latitude, longitude))
    return results


def closest_stations(catalogue, latitude, longitude, limit=12):
    lat1, lat2 = np.radians(latitude), np.radians(catalogue["latitude"])
    delta_lat = lat2 - lat1
    delta_lon = np.radians(catalogue["longitude"] - longitude)
    a = np.sin(delta_lat / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(delta_lon / 2) ** 2
    distance = 6371.0088 * 2 * np.arcsin(np.sqrt(a.clip(0, 1)))
    return catalogue.assign(distance_km=distance).nsmallest(limit, "distance_km")


@st.cache_data(show_spinner=False)
def _map_rows(catalogue):
    return [
        (row.latitude, row.longitude, f"{escape(row.nom)} [{row.Index}] · {row.altitude:g} m")
        for row in catalogue.itertuples()
    ]


def rendered_map(catalogue):
    france = folium.Map(location=(46.5, 2.5), zoom_start=6, tiles="OpenStreetMap", control_scale=True)
    FastMarkerCluster(
        _map_rows(catalogue),
        callback="""function (row) {
            return L.marker([row[0], row[1]], {alt: row[2]}).bindTooltip(row[2]);
        }""",
        options={"showCoverageOnHover": False},
    ).add_to(france)
    return france


@st.cache_data(show_spinner=False)
def _catalogue_labels(catalogue):
    ordered = catalogue.sort_values(["nom", "departement"])
    return {
        row.Index: f"{row.nom} ({row.Index}) · {row.altitude:g} m"
        for row in ordered.itertuples()
    }


def _catalogue_selection(catalogue, previous, key):
    labels = _catalogue_labels(catalogue)
    if key not in st.session_state:
        st.session_state[key] = previous
    return st.selectbox("Station météo", list(labels), format_func=labels.__getitem__, key=key)


def _station_label(catalogue, code):
    row = catalogue.loc[code]
    distance = f" · {row.distance_km:.1f} km" if "distance_km" in row else ""
    return f"{row.nom} ({code}) · {row.altitude:g} m{distance}"


def _map_selection(catalogue, previous):
    st.caption("Zoome sur la carte et clique sur un marqueur pour choisir un poste.")
    event = st_folium(
        rendered_map(catalogue),
        key="carte_stations",
        height=490,
        use_container_width=True,
        returned_objects=["last_object_clicked_tooltip", "last_object_clicked_count"],
    )
    match = re.search(r"\[(\d{8})\]", event.get("last_object_clicked_tooltip") or "")
    clicked = match[1] if match else None
    click = (clicked, event.get("last_object_clicked_count"))
    if clicked in catalogue.index and click != st.session_state.get("dernier_clic_station"):
        st.session_state["dernier_clic_station"] = click
        st.session_state["poste_carte"] = clicked

    return _catalogue_selection(catalogue, previous, "poste_carte")


def _address_selection(catalogue, previous):
    with st.form("geocodage"):
        address = st.text_input("Adresse ou commune", placeholder="Ex. 1 place de la mairie, Orly")
        searched = st.form_submit_button("Rechercher les stations proches")
    if searched:
        st.session_state.pop("adresses_trouvees", None)
        st.session_state.pop("adresse_confirmee", None)
        if not address.strip():
            st.info("Renseigne une adresse ou une commune.")
            return previous
        try:
            addresses = geocode(address.strip())
        except (requests.RequestException, ValueError, KeyError, TypeError):
            st.warning("Le service de recherche d’adresse ne répond pas. La sélection sur carte reste disponible.")
            return previous
        if not addresses:
            st.info("Aucune adresse trouvée en métropole. Essaie d’ajouter le code postal.")
            return previous
        st.session_state["adresses_trouvees"] = addresses

    addresses = st.session_state.get("adresses_trouvees", [])
    if not addresses:
        return previous
    _, latitude, longitude = st.selectbox(
        "Adresse trouvée", addresses, format_func=lambda hit: hit[0], key="adresse_confirmee",
    )
    nearby = closest_stations(catalogue, latitude, longitude)
    # Un autre résultat de géocodage initialise une nouvelle liste de stations.
    return st.selectbox(
        "Stations proches par distance à vol d’oiseau",
        nearby.index.to_list(),
        format_func=lambda code: _station_label(nearby, code),
        key=f"poste_proche_{latitude}_{longitude}",
    )


def select_station():
    catalogue = load_catalogue()
    previous = st.session_state.get("station_actuelle", ORLY.code)
    mode = st.radio(
        "Sélection de la station", ["Nom ou code", "À partir d’une adresse", "Carte de France"], horizontal=True,
    )
    if mode == "Carte de France":
        code = _map_selection(catalogue, previous)
    else:
        st.session_state.pop("dernier_clic_station", None)
        if mode == "À partir d’une adresse":
            code = _address_selection(catalogue, previous)
        else:
            code = _catalogue_selection(catalogue, previous, "poste_catalogue")
    st.session_state["station_actuelle"] = code
    row = catalogue.loc[code]
    station = ORLY if code == ORLY.code else Station(row.nom, code, row.latitude, row.longitude, row.altitude)
    st.markdown(f"**Station sélectionnée** · {station.name} · `{code}` · {station.altitude:g} m")
    if pd.notna(row.fermeture):
        st.caption(f"Le catalogue indique une fermeture le {row.fermeture}.")
    return station
