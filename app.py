"""Sardinia Fare Tracker dashboard.

    uv run streamlit run app.py
"""

import streamlit as st

from agent.config import load_dotenv
from dashboard import live_run

load_dotenv()
st.set_page_config(page_title="Sardinia Fare Tracker", page_icon="✈️", layout="wide")
st.sidebar.markdown("**Sardinia Fare Tracker**  \nSimulated fares MCO → CAG, Dec 20 – Jan 4")
st.navigation([st.Page(live_run.render, title="Live run", icon="🛫", default=True)]).run()
