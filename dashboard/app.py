"""Zippto Night Owl Intelligence: public dashboard.

Run locally:   streamlit run dashboard/app.py
Data:          only the aggregated files in data/public/ and reports/ (see dashboard/data.py).
"""
import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

st.set_page_config(page_title="Zippto Night Owl Intelligence", page_icon=None, layout="wide",
                   initial_sidebar_state="auto")

import theme  # noqa: E402  (after set_page_config)
import views_a_d as v1  # noqa: E402
import views_e_h as v2  # noqa: E402
import views_sim as v3  # noqa: E402
import views_ask as v4  # noqa: E402

theme.inject_css()

PAGES = [
    st.Page(v1.overview, title="Overview", url_path="overview", default=True),
    st.Page(v1.night_vs_day, title="Night vs day", url_path="night-vs-day"),
    st.Page(v1.cities, title="Cities", url_path="cities"),
    st.Page(v1.store_nights, title="Store-nights", url_path="store-nights"),
    st.Page(v2.customers, title="Customers", url_path="customers"),
    st.Page(v2.experiment, title="Free delivery test", url_path="experiment"),
    st.Page(v3.simulator, title="Decision simulator", url_path="simulator"),
    st.Page(v4.ask, title="Ask the data", url_path="ask"),
    st.Page(v2.methods, title="Methods & data", url_path="methods"),
]
page = st.navigation(PAGES, position="top")
st.session_state["_nav_page"] = page.url_path   # lets the shared filters notice a page change
page.run()
theme.footer()
