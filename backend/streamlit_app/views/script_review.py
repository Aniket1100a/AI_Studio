import pandas as pd
import streamlit as st

from streamlit_app import ui

ui.init("Script Review", "📝")
m = ui.models()
from factory.constants import EXPRESSIONS, MOTION_CUES  # noqa: E402
from factory.services.gemini_service import GeminiScriptService  # noqa: E402
from factory.services.media_pipeline import run_media  # noqa: E402
from factory.services.validators import RuleValidator, count_words, sanitize_tts  # noqa: E402

ep = ui.episode_picker()
if not ep:
    st.stop()
E = m.Episode.Status
if st.session_state.get("script_job") == f"script-{ep.pk}":
    ui.job_panel(f"script-{ep.pk}", "Writing script")
if ui.jobs().running(f"script-{ep.pk}"):
    st.stop()

scenes = list(ep.scenes.order_by("scene_number"))
st.markdown(f"### #{ep.topic_number} {ep.title or '(untitled)'}  \n{ui.STATUS_ICON.get(ep.status, '')} `{ep.status}` · Bucket {ep.bucket} · {ep.video_format} · {len(scenes)} scenes")
if not scenes:
    st.warning("No scenes yet. The script job may have failed.")
    if st.button("Retry script generation"):
        ui.jobs().submit(f"script-{ep.pk}", lambda progress: GeminiScriptService().run_full_script(
            m.Episode.objects.get(pk=ep.pk), progress=progress))
        st.session_state.script_job = f"script-{ep.pk}"
        st.rerun()
    st.stop()

locked = ep.status not in (E.SCRIPT_READY, E.QC_FAILED, E.SCRIPT_APPROVED)
if ep.status in (E.GENERATING_MEDIA, E.MEDIA_READY, E.RENDERING, E.READY, E.PUBLISHED):
    st.info("Media already exists for this episode. Edits here change the script but won't redo media until you regenerate scenes on Storyboard QA.")


def to_dict(s):
    return {"scene_number": s.scene_number, "script_text": s.script_text, "image_prompt": s.image_prompt,
            "characters_present": s.characters_present, "expression_tag": s.expression_tag,
            "overlay_text": s.overlay_text, "motion_cue": s.motion_cue}


def full_report():
    return RuleValidator.validate_episode(ep.title, ep.thumbnail_prompt, ep.fb_metadata, ep.topic_idea, ep.bucket,
                                          [to_dict(s) for s in m.Scene.objects.filter(episode=ep).order_by("scene_number")],
                                          ep.video_format)


# ------------------------------------------------------------------ packaging
with st.expander("Title, thumbnail and Facebook copy", expanded=ep.status == E.QC_FAILED):
    fb = ep.fb_metadata or {}
    title = st.text_input("Title", ep.title)
    thumb = st.text_area("Thumbnail prompt (no text, no cast names)", ep.thumbnail_prompt, height=80)
    c1, c2 = st.columns(2)
    fb_title = c1.text_input("Facebook clean title", fb.get("clean_title", ""))
    cta = c2.text_input("Binary CTA (must include YES or NO / A or B)", fb.get("cta", ""))
    body = st.text_area("Facebook body", fb.get("body", ""), height=90)
    tags = st.text_input("Hashtags (3-5, space separated)", " ".join(fb.get("hashtags", [])))
    bible = ep.story_bible or {}
    if bible:
        st.caption(f"Protagonist: {bible.get('protagonist', '')} · Stakes: {bible.get('personal_stakes', '')}")
        st.caption("Survival hacks: " + " | ".join(bible.get("survival_hacks", [])))
        st.caption(f"Twist: {bible.get('climax_twist', '')}")
    if st.button("Save packaging"):
        ep.title, ep.thumbnail_prompt = title.strip(), thumb.strip()
        ep.fb_metadata = {**fb, "clean_title": fb_title.strip(), "cta": cta.strip(), "body": body.strip(),
                          "hashtags": [t if t.startswith("#") else f"#{t}" for t in tags.split()]}
        ep.save(update_fields=["title", "thumbnail_prompt", "fb_metadata"])
        st.rerun()

# ------------------------------------------------------------------ scenes
rows = []
for s in scenes:
    res = RuleValidator.validate_scene(to_dict(s), ep.video_format)
    rows.append({
        "#": s.scene_number, "script_text": s.script_text, "words": count_words(sanitize_tts(s.script_text)),
        "image_prompt": s.image_prompt, "characters": ", ".join(s.characters_present), "expression": s.expression_tag,
        "motion": s.motion_cue, "overlay": s.overlay_text, "QC": "✅" if res.ok else "❌ " + "; ".join(v.message[:90] for v in res.errors),
    })
df = pd.DataFrame(rows)
total_words = int(df["words"].sum())
if ep.is_reel:
    lo, hi = RuleValidator.REEL_TOTAL_WORDS
    st.metric("Reel total words", total_words, delta="OK" if lo <= total_words <= hi else f"need {lo}-{hi}",
              delta_color="normal" if lo <= total_words <= hi else "inverse")
bad_only = st.toggle("Show only failing scenes", value=False)
view = df[df["QC"] != "✅"] if bad_only else df
edited = st.data_editor(
    view, hide_index=True, width="stretch", num_rows="fixed", key=f"editor{ep.pk}{bad_only}",
    disabled=["#", "words", "QC"],
    column_config={
        "script_text": st.column_config.TextColumn(width="large"),
        "image_prompt": st.column_config.TextColumn(width="large"),
        "expression": st.column_config.SelectboxColumn(options=list(EXPRESSIONS)),
        "motion": st.column_config.SelectboxColumn(options=MOTION_CUES),
        "QC": st.column_config.TextColumn(width="large"),
    })

by_num = {s.scene_number: s for s in scenes}
if st.button("💾 Save edits and re-run QC"):
    changed = 0
    for _, r in edited.iterrows():
        s = by_num[int(r["#"])]
        new = dict(script_text=sanitize_tts(str(r["script_text"])), image_prompt=str(r["image_prompt"]).strip(),
                   characters_present=[c.strip().upper() for c in str(r["characters"]).split(",") if c.strip()],
                   expression_tag=r["expression"], motion_cue=r["motion"], overlay_text=str(r["overlay"]).strip().upper()[:40])
        if any(getattr(s, k) != v for k, v in new.items()):
            if new["script_text"] != s.script_text:  # stale voice: force it to be redone
                s.audio_file, s.audio_duration, s.word_timestamps = None, None, []
                s.status = m.Scene.Status.PENDING
            s.rendered_clip = None
            for k, v in new.items():
                setattr(s, k, v)
            s.save()
            changed += 1
    report = full_report()
    ep.qc_report = [v.as_dict() for v in report.violations]
    if ep.status in (E.QC_FAILED, E.SCRIPT_READY):
        ep.status = E.SCRIPT_READY if report.ok else E.QC_FAILED
    ep.save(update_fields=["qc_report", "status"])
    st.toast(f"Saved {changed} scene(s).")
    st.rerun()

report = full_report()
if report.ok:
    st.success("All rules pass.")
else:
    with st.expander(f"❌ {len(report.errors)} rule violation(s)", expanded=True):
        for v in report.errors[:60]:
            st.write(f"- {v}")
for v in report.violations:
    if v.severity == "warning":
        st.warning(str(v))

# ------------------------------------------------------------------ approve
st.divider()
c1, c2, c3 = st.columns([2, 1, 1])
backend = c1.selectbox("Image engine", ["comfy", "gemini", "cloudflare", "placeholder"],
                       help="comfy = local RTX 4050. placeholder draws stick figures so you can test the pipeline.")
offline = c2.checkbox("Test voice (tone)", help="Offline tone instead of edge-tts. Testing only.")
can_approve = report.ok and ep.status in (E.SCRIPT_READY, E.QC_FAILED, E.SCRIPT_APPROVED)
if c3.button("✅ Approve and generate media", type="primary", disabled=not can_approve):
    ep.status = E.SCRIPT_APPROVED
    ep.save(update_fields=["status"])
    ui.jobs().submit(f"media-{ep.pk}", lambda progress: run_media(
        m.Episode.objects.get(pk=ep.pk), backend, offline_tts=offline, progress=progress))
    st.session_state.ep_id = ep.pk
    st.switch_page("streamlit_app/views/storyboard.py")
if not report.ok:
    st.caption("Approval stays disabled until every rule passes. That's deliberate.")

# ------------------------------------------------------------------ batch 5: standalone reels
if not ep.is_reel and ep.story_bible:
    st.divider()
    kids = list(ep.reels.all())
    if kids:
        st.write("Spun-off Reels: " + ", ".join(f"#{k.topic_number} {k.title or '(untitled)'}" for k in kids))
    rk = f"reels-{ep.pk}"
    if st.button("🎞️ Spin off 3 standalone Reels from this episode", disabled=ui.jobs().running(rk) or bool(kids),
                 help="Picks the 3 most shocking hacks; each Reel delivers Problem, Science, Payoff on its own."):
        ui.jobs().submit(rk, lambda progress: GeminiScriptService().spin_off_reels(m.Episode.objects.get(pk=ep.pk), progress=progress))
        st.rerun()
    ui.job_panel(rk, "Scripting Reels")
