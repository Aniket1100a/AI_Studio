import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from streamlit_app import ui

ui.init("Publish Review", "🚀")
m = ui.models()
from django.conf import settings  # noqa: E402
from django.utils import timezone  # noqa: E402

from factory.services import media_pipeline as mp  # noqa: E402
from factory.services.facebook_service import FacebookError, FacebookPublisher  # noqa: E402
from factory.services.validators import RuleValidator  # noqa: E402

ep = ui.episode_picker(["READY", "PUBLISHED"])
if not ep:
    st.info("Episodes show up here after they've been rendered.")
    st.stop()
E = m.Episode.Status
tz = ZoneInfo(settings.TIME_ZONE)

left, right = st.columns([3, 2])

# ------------------------------------------------------------------ left: video + thumbnail
with left:
    video = ui.media_file(ep.final_video)
    if video:
        st.video(video.read_bytes())
    thumb = ui.media_file(ep.thumbnail_image)
    if thumb:
        from PIL import Image, ImageDraw
        show_zone = st.toggle("Show centre 45% safe zone (9:16 crop check)", value=True)
        img = Image.open(thumb).convert("RGB")
        if show_zone:
            r = RuleValidator.thumbnail_safe_rect(*img.size)
            shade = Image.new("RGBA", img.size, (0, 0, 0, 0))
            d = ImageDraw.Draw(shade)
            d.rectangle([0, 0, r["x0"], img.height], fill=(0, 0, 0, 150))
            d.rectangle([r["x1"], 0, img.width, img.height], fill=(0, 0, 0, 150))
            d.rectangle([r["x0"], 0, r["x1"] - 1, img.height - 1], outline=(255, 220, 0, 255), width=4)
            img = Image.alpha_composite(img.convert("RGBA"), shade).convert("RGB")
        st.image(img, caption="Thumbnail" + (" with safe zone" if show_zone else ""))
    else:
        st.warning("No thumbnail yet. Generate it on Storyboard QA.")

# ------------------------------------------------------------------ right: caption + publish
with right:
    fb = dict(ep.fb_metadata or {})
    st.subheader("Facebook caption")
    fb["clean_title"] = st.text_input("Title", fb.get("clean_title", ep.title))
    fb["body"] = st.text_area("Body", fb.get("body", ""), height=110)
    fb["cta"] = st.text_input("Binary CTA", fb.get("cta", ""))
    fb["hashtags"] = [t if t.startswith("#") else f"#{t}" for t in st.text_input("Hashtags", " ".join(fb.get("hashtags", []))).split()]
    res = RuleValidator.check_fb_metadata(fb)
    res.extend(RuleValidator.check_names_in_packaging(ep.title, ep.thumbnail_prompt, fb))
    if res.ok:
        st.success("✅ Facebook rules pass")
    else:
        for v in res.errors:
            st.error(str(v))
    caption = RuleValidator.build_caption(fb)
    st.text_area("Final caption (read-only)", caption, height=160, disabled=True)
    if st.button("Save caption"):
        ep.fb_metadata = fb
        ep.save(update_fields=["fb_metadata"])
        st.toast("Saved")

    st.subheader("When")
    mode = st.radio("Publish", ["Now", "Schedule"], horizontal=True)
    when = None
    if mode == "Schedule":
        soon = datetime.now(tz) + timedelta(minutes=30)
        d = st.date_input("Date", soon.date())
        t = st.time_input("Time", soon.time().replace(second=0, microsecond=0))
        when = datetime.combine(d, t, tzinfo=tz)
        if not timedelta(minutes=10) <= when - datetime.now(tz) <= timedelta(days=30):
            st.error("Facebook needs a schedule between 10 minutes and 30 days from now.")
            when = False
        else:
            st.caption(f"Scheduled for {when:%a %d %b %Y %H:%M %Z}")

    key = f"publish-{ep.pk}"
    running = ui.jobs().running(key)
    blocked = (not res.ok) or when is False or running or not video or (ep.status == E.PUBLISHED)
    if ep.status == E.PUBLISHED:
        st.info(f"Published. Facebook id: `{ep.fb_post_id}`")

    def _publish(ep_id, fb_meta, schedule, progress):
        e = m.Episode.objects.get(pk=ep_id)
        pub = FacebookPublisher()
        path = ui.media_file(e.final_video)
        cap = RuleValidator.build_caption(fb_meta)
        if e.is_reel:
            progress(0, 1, "Uploading reel")
            vid = pub.publish_reel(path, cap, fb_meta.get("clean_title", ""), schedule)
        else:
            thumb_path = ui.media_file(e.thumbnail_image)
            jpg = None
            if thumb_path:  # Graph API thumbnails must stay small, so ship a JPEG
                from PIL import Image
                jpg = thumb_path.with_suffix(".jpg")
                Image.open(thumb_path).convert("RGB").save(jpg, quality=88)
            vid = pub.publish_long(path, fb_meta.get("clean_title", e.title), cap, jpg, schedule, progress)
        e.fb_post_id = str(vid)
        e.scheduled_publish_time = schedule
        e.status = m.Episode.Status.PUBLISHED  # now feeds the continuity check forever
        e.save(update_fields=["fb_post_id", "scheduled_publish_time", "status"])

    if st.button("🚀 Publish to Facebook" if mode == "Now" else "🗓️ Schedule on Facebook", type="primary", disabled=blocked):
        ep.fb_metadata = fb
        ep.save(update_fields=["fb_metadata"])
        ui.jobs().submit(key, _publish, ep.pk, fb, when or None)
        st.rerun()
    ui.job_panel(key, "Publishing")

# ------------------------------------------------------------------ puzzle post
st.divider()
st.subheader("4:5 puzzle post")
pz = ep.puzzle_post_data or {}
pimg = (settings.MEDIA_ROOT / pz["image_path"]) if pz.get("image_path") else None
if pimg and pimg.exists():
    c1, c2 = st.columns([1, 2])
    c1.image(str(pimg))
    pcap = c2.text_area("Follower-bridge caption", pz.get("caption", ""), height=120)
    if c2.button("Publish puzzle photo", disabled=running):
        try:
            with st.spinner("Uploading..."):
                pid = FacebookPublisher().publish_photo(pimg, pcap, None)
            ep.puzzle_post_data = {**pz, "caption": pcap, "fb_post_id": pid}
            ep.save(update_fields=["puzzle_post_data"])
            st.success(f"Posted: {pid}")
        except FacebookError as e:
            st.error(str(e))
else:
    st.caption("Generate the puzzle image on Storyboard QA first.")
