"""Primal Blueprint Content Factory: Streamlit entry point.   Run:  streamlit run app.py"""
import os
from dotenv import load_dotenv

# Load environment variables before anything else
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

import streamlit as st

st.set_page_config(page_title="Primal Blueprint Factory", page_icon="🦴", layout="wide")

pages = [
    st.Page("streamlit_app/views/dashboard.py", title="Dashboard", icon="🏠", default=True),
    st.Page("streamlit_app/views/create.py", title="New Episode", icon="✍️"),
    st.Page("streamlit_app/views/script_review.py", title="Script Review", icon="📝"),
    st.Page("streamlit_app/views/storyboard.py", title="Storyboard QA", icon="🖼️"),
    st.Page("streamlit_app/views/render.py", title="Render", icon="🎬"),
    st.Page("streamlit_app/views/publish.py", title="Publish", icon="🚀"),
]
st.navigation(pages).run()
