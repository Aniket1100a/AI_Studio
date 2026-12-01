import streamlit as st

from streamlit_app import ui

ui.init("New Episode", "✍️")
m = ui.models()
from factory.constants import BUCKETS, VIDEO_FORMATS  # noqa: E402
from factory.services.gemini_service import GeminiError, GeminiScriptService  # noqa: E402

st.session_state.setdefault("topic_idea", "")
st.session_state.setdefault("pitches", [])

c1, c2, c3 = st.columns(3)
bucket = c1.selectbox("Bucket", list(BUCKETS), format_func=lambda k: f"{k}: {BUCKETS[k]}")
fmt = c2.selectbox("Format", list(VIDEO_FORMATS), format_func=lambda k: "Long-form 16:9" if k == "LONG_16_9" else "Reel 9:16")
cfg = VIDEO_FORMATS[fmt]
if cfg["min_scenes"] == cfg["max_scenes"]:
    scenes = c3.number_input("Scenes (fixed for Reels)", value=cfg["min_scenes"], disabled=True)
else:
    scenes = c3.slider("Scene count", cfg["min_scenes"], cfg["max_scenes"], 280)
    c3.caption(f"≈ {scenes * 3 / 60:.0f} min at ~3 s per scene")

st.subheader("Topic")
if st.button("🎲 Auto-pitch 3 ideas", help="Checks every existing episode first so ideas don't repeat."):
    try:
        with st.spinner("Asking Gemini (rate-limited, about 10-20 s)..."):
            st.session_state.pitches = [p.model_dump() for p in GeminiScriptService().pitch_ideas(bucket, 3)]
    except GeminiError as e:
        st.error(str(e))

def _use(text):
    st.session_state.topic_idea = text

for i, p in enumerate(st.session_state.pitches):
    with st.container(border=True):
        st.markdown(f"**{p['title']}**")
        st.caption(p["hook"])
        st.button("Use this idea", key=f"use{i}", on_click=_use, args=(f"{p['title']}. {p['hook']}",))

st.text_area("Topic idea", key="topic_idea", height=100,
             placeholder="A visceral daily-life problem, e.g. what did cavemen do about bad breath?")

auto = st.checkbox("🤖 Autopilot: continue through voice, images, thumbnail and render if QC passes",
                   help="Stops at READY. Publishing stays a manual click.")
if auto:
    a1, a2, a3 = st.columns(3)
    ap_backend = a1.selectbox("Image engine", ["comfy", "gemini", "cloudflare", "placeholder"], key="ap_backend")
    ap_offline = a2.checkbox("Test voice (tone)", key="ap_offline")
    ap_cpu = a3.checkbox("Force CPU render", key="ap_cpu")

if st.button("Create episode and write script", type="primary", disabled=not st.session_state.topic_idea.strip()):
    ep = m.Episode(topic_idea=st.session_state.topic_idea.strip(), bucket=bucket, video_format=fmt, target_scene_count=scenes)
    ep.full_clean(exclude=["topic_number"])
    ep.save()
    st.session_state.ep_id = ep.pk

    def _script(ep_id, progress):
        e = m.Episode.objects.get(pk=ep_id)
        GeminiScriptService().run_full_script(e, progress=progress)

    if auto:
        from factory.services.autopilot import run_autopilot
        ui.jobs().submit(f"script-{ep.pk}", lambda progress: run_autopilot(
            ep.pk, ap_backend, ap_offline, ap_cpu, progress=progress))
    else:
        ui.jobs().submit(f"script-{ep.pk}", _script, ep.pk)
    st.session_state.script_job = f"script-{ep.pk}"
    st.rerun()

key = st.session_state.get("script_job")
if key:
    ui.job_panel(key, "Writing script")
    job = ui.jobs().get(key)
    if job and job.state == "done":
        st.page_link("streamlit_app/views/script_review.py", label="Open Script Review →", icon="📝")
    st.caption("Long-form takes a while on the free tier (about 6 s per Gemini call, 40 scenes per call). You can leave this page; "
               "the job keeps running while Streamlit stays open.")
