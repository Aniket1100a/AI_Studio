import pandas as pd
import streamlit as st

from streamlit_app import ui

ui.init("Primal Blueprint Content Factory", "🦴")
m = ui.models()

with st.expander("Environment checks", expanded=False):
    for name, ok, hint in ui.env_checks():
        st.write(f"{'✅' if ok else '⚠️'} {name}" + ("" if ok else f"  —  {hint}"))

eps = list(m.Episode.objects.all().order_by("-topic_number"))
if not eps:
    st.info("No episodes yet. Open **New Episode** to pitch or write your first one.")
else:
    cols = st.columns(4)
    cols[0].metric("Episodes", len(eps))
    cols[1].metric("Awaiting review", sum(e.status in ("SCRIPT_READY", "QC_FAILED") for e in eps))
    cols[2].metric("Ready to publish", sum(e.status == "READY" for e in eps))
    cols[3].metric("Published", sum(e.status == "PUBLISHED" for e in eps))
    df = pd.DataFrame([{
        "#": e.topic_number, "Status": f"{ui.STATUS_ICON.get(e.status, '')} {e.status}", "Title": e.title or "(untitled)",
        "Bucket": e.bucket, "Format": e.video_format, "Scenes": e.scenes.count(), "Created": e.created_at.strftime("%Y-%m-%d"),
    } for e in eps])
    st.dataframe(df, hide_index=True, width="stretch")
    st.caption("Every episode, published or not, feeds the repetition check for future pitches.")
