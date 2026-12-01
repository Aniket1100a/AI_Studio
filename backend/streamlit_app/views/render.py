import streamlit as st

from streamlit_app import ui

ui.init("Render", "🎬")
m = ui.models()
from factory.services.video_renderer import VideoRenderer, pick_encoder  # noqa: E402

ep = ui.episode_picker(["MEDIA_READY", "RENDERING", "READY", "PUBLISHED"])
if not ep:
    st.info("An episode appears here once all of its scenes have an image and a voice clip.")
    st.stop()

key = f"render-{ep.pk}"
enc = pick_encoder()[0]
st.write(f"Encoder available: **{enc}**" + ("" if enc == "h264_nvenc" else " (NVENC not detected; CPU render is much slower)"))
c1, c2, c3 = st.columns(3)
cpu = c1.checkbox("Force CPU (libx264)")
again = c2.checkbox("Re-render every scene", help="Otherwise only scenes without a cached clip are rendered.")
running = ui.jobs().running(key)
if c3.button("🎬 Render video", type="primary", disabled=running):
    ui.jobs().submit(key, lambda progress: VideoRenderer(m.Episode.objects.get(pk=ep.pk), force_cpu=cpu).render_episode(
        progress=progress, rerender_all=again))
    st.rerun()
ui.job_panel(key, "Rendering")

video = ui.media_file(ep.final_video)
if video:
    st.video(video.read_bytes())
    st.caption(f"{video} · {video.stat().st_size / 1e6:.1f} MB")
    st.page_link("streamlit_app/views/publish.py", label="Go to Publish →", icon="🚀")
