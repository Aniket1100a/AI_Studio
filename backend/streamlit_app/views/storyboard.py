import streamlit as st

from streamlit_app import ui

ui.init("Storyboard QA", "🖼️")
m = ui.models()
from factory.services import media_pipeline as mp  # noqa: E402
from factory.services.comfy_service import get_backend  # noqa: E402

ep = ui.episode_picker([s for s in m.Episode.Status.values if s not in ("DRAFT", "SCRIPTING", "QC_FAILED", "SCRIPT_READY")])
if not ep:
    st.stop()
E = m.Episode.Status
key = f"media-{ep.pk}"

c1, c2, c3 = st.columns([2, 1, 1])
backend = c1.selectbox("Image engine", ["comfy", "gemini", "cloudflare", "placeholder"], key="sb_backend")
offline = c2.checkbox("Test voice (tone)", key="sb_offline")
scenes = list(ep.scenes.order_by("scene_number"))
done = sum(s.status == "GENERATED" for s in scenes)
failed = sum(s.status == "FAILED" for s in scenes)
c3.metric("Scenes ready", f"{done}/{len(scenes)}", delta=f"{failed} failed" if failed else None, delta_color="inverse")

running = ui.jobs().running(key)
if c3.button("Generate missing media", disabled=running or done == len(scenes)):
    ui.jobs().submit(key, lambda progress: mp.run_media(m.Episode.objects.get(pk=ep.pk), backend, offline_tts=offline, progress=progress))
    st.rerun()
ui.job_panel(key, "Media")
if running:
    st.caption("Cards below fill in as scenes finish; this page refreshes when the batch is done.")

# --- thumbnail and puzzle image
with st.expander("Thumbnail and 4:5 puzzle image"):
    t1, t2 = st.columns(2)
    with t1:
        p = ui.media_file(ep.thumbnail_image)
        if p:
            st.image(str(p), caption="Thumbnail 16:9")
        if st.button("Generate thumbnail", disabled=not ep.thumbnail_prompt):
            with st.spinner("Generating..."):
                mp.make_thumbnail(ep, backend)
            st.rerun()
    with t2:
        pp = (ep.puzzle_post_data or {}).get("image_path")
        from django.conf import settings
        if pp and (settings.MEDIA_ROOT / pp).exists():
            st.image(str(settings.MEDIA_ROOT / pp), caption="Puzzle post 4:5")
        if st.button("Generate puzzle image", disabled=not (ep.puzzle_post_data or {}).get("image_prompt")):
            with st.spinner("Generating..."):
                mp.make_puzzle_image(ep, backend)
            st.rerun()

# --- grid
PER_PAGE = 20
pages = max(1, -(-len(scenes) // PER_PAGE))
page = st.number_input("Page", 1, pages, 1) if pages > 1 else 1
only_bad = st.toggle("Only scenes with missing media / failures")
shown = [s for s in scenes if not only_bad or s.status != "GENERATED"]
shown = shown[(page - 1) * PER_PAGE: page * PER_PAGE]
ncols = 5 if ep.is_reel else 4
cols = st.columns(ncols)
for i, s in enumerate(shown):
    with cols[i % ncols].container(border=True):
        img, aud = ui.media_file(s.image_file), ui.media_file(s.audio_file)
        if img:
            st.image(str(img), width="stretch")
        else:
            st.caption("🕒 no image yet" if s.status != "FAILED" else "❌ failed")
        st.markdown(f"**{s.scene_number}** · `{s.expression_tag}`" + (f" · **{s.overlay_text}**" if s.overlay_text else ""))
        st.caption(s.script_text)
        if aud:
            st.audio(aud.read_bytes(), format="audio/mpeg")
        with st.expander("Edit prompt"):
            new = st.text_area("Image prompt", s.image_prompt, key=f"p{s.pk}", height=100)
        b1, b2 = st.columns(2)
        if b1.button("🔁 Image", key=f"ri{s.pk}", disabled=running, help="Regenerate this frame only"):
            if new != s.image_prompt:
                s.image_prompt = new
                s.save(update_fields=["image_prompt"])
            try:
                with st.spinner("Regenerating..."):
                    mp.make_image(s, get_backend(backend))
            except Exception as e:  # noqa: BLE001
                st.error(str(e)[:200])
            else:
                st.rerun()
        if b2.button("🔁 Voice", key=f"rv{s.pk}", disabled=running, help="Redo voiceover for this scene"):
            try:
                mp.make_audio(s, offline=offline)
            except Exception as e:  # noqa: BLE001
                st.error(str(e)[:200])
            else:
                st.rerun()

st.divider()
all_ready = done == len(scenes) and len(scenes) > 0
if st.button("➡️ Looks good, go to Render", type="primary", disabled=not all_ready):
    if ep.status in (E.GENERATING_MEDIA, E.SCRIPT_APPROVED):
        ep.status = E.MEDIA_READY
        ep.save(update_fields=["status"])
    st.switch_page("streamlit_app/views/render.py")
