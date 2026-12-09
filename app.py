import streamlit as st

from meteo_ui import show_meteo_france

st.set_page_config(page_title="Données météo Météo-France", layout="wide")
st.title("Données météo Météo-France")
show_meteo_france()
