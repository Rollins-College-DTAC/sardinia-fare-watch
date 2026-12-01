"""Sardinia Fare Tracker dashboard.

    uv run streamlit run app.py
"""

import streamlit as st

from agent.config import load_dotenv

load_dotenv()
st.set_page_config(page_title="Sardinia Fare Tracker", page_icon="✈️", layout="wide")
st.sidebar.markdown("**Sardinia Fare Tracker**  \nSimulated fares MCO → CAG, Dec 20 – Jan 4")
st.navigation([
    st.Page("dashboard/pages/live_run.py", title="Live run", icon="🛫", default=True),
    st.Page("dashboard/pages/data_page.py", title="Data", icon="📋"),
    st.Page("dashboard/pages/models_page.py", title="Models (MoE)", icon="🧠"),
    st.Page("dashboard/pages/history_page.py", title="Pipeline history", icon="⏱️"),
    st.Page("dashboard/pages/analytics_page.py", title="Analytics", icon="📈"),
    st.Page("dashboard/pages/governance_page.py", title="Governance", icon="🛡️"),
]).run()
