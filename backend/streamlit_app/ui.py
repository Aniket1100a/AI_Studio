"""Shared Streamlit helpers: Django bootstrap, episode picker, job progress panel, environment checks."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import streamlit as st

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")


@st.cache_resource(show_spinner="Starting database...")
def _boot():
    import django
    from django.core.management import call_command
    django.setup()
    call_command("migrate", verbosity=0, interactive=False)
    call_command("seed_assets", verbosity=0)
    return True


def init(title: str, icon: str = ""):
    _boot()
    st.header(f"{icon} {title}".strip())


# Django models are importable only after _boot(), so pages import them lazily through these helpers.
def models():
    from factory import models as m
    return m


def jobs():
    from factory.services.jobs import JOBS
    return JOBS


STATUS_ICON = {
    "DRAFT": "⚪", "SCRIPTING": "🟡", "QC_FAILED": "🔴", "SCRIPT_READY": "🟠", "SCRIPT_APPROVED": "🟢",
    "GENERATING_MEDIA": "🟡", "MEDIA_READY": "🟢", "RENDERING": "🟡", "READY": "✅", "PUBLISHED": "🚀",
}


def episode_picker(statuses: list[str] | None = None, key="ep_id"):
    """Sidebar selector that remembers the choice across pages. Returns an Episode or None."""
    m = models()
    qs = m.Episode.objects.all().order_by("-topic_number")
    if statuses:
        qs = qs.filter(status__in=statuses)
    eps = list(qs)
    if not eps:
        st.info("No episodes here yet." + (" Create one on the New Episode page." if not statuses else ""))
        return None
    ids = [e.pk for e in eps]
    current = st.session_state.get(key)
    idx = ids.index(current) if current in ids else 0
    label = lambda pk: next(f"{STATUS_ICON.get(e.status, '')} #{e.topic_number} {e.title or e.topic_idea[:40]}" for e in eps if e.pk == pk)  # noqa: E731
    pk = st.sidebar.selectbox("Episode", ids, index=idx, format_func=label)
    st.session_state[key] = pk
    return next(e for e in eps if e.pk == pk)


def media_file(f):
    """Absolute path of a Django FieldFile, or None if missing on disk."""
    from django.conf import settings
    if not f:
        return None
    p = Path(settings.MEDIA_ROOT) / f.name
    return p if p.exists() else None


@st.fragment(run_every=2)
def job_panel(key: str, label: str = "Working"):
    """Polls a background job; triggers one full rerun when it finishes so the page shows fresh data."""
    job = jobs().get(key)
    if not job:
        return
    if job.state == "running":
        progress_text = job.message or f"{label}: Working... ({job.done}/{job.total})"
        st.progress(job.fraction, text=progress_text)
        return
    flag = f"seen_{key}_{job.started}"
    if job.state == "error":
        st.error(f"{label} failed")
        st.code(job.error)
        if st.button("Dismiss", key=f"dismiss_{key}"):
            jobs().clear(key)
            st.rerun()
    elif job.state == "done":
        st.success(f"{label} finished.")
    if not st.session_state.get(flag):
        st.session_state[flag] = True
        st.rerun()


def env_checks() -> list[tuple[str, bool, str]]:
    from factory.services.comfy_service import COMFY_URL, comfy_online
    from factory.services.video_renderer import pick_encoder
    ff = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    enc = pick_encoder()[0] if ff else "n/a"
    return [
        ("Gemini API key", bool(os.getenv("GEMINI_API_KEY")), "GEMINI_API_KEY in .env"),
        ("FFmpeg + ffprobe on PATH", ff, "Install FFmpeg and add it to PATH"),
        (f"GPU encoder ({enc})", enc == "h264_nvenc", "libx264 CPU fallback is used otherwise"),
        (f"ComfyUI at {COMFY_URL}", comfy_online(), "Start ComfyUI with --lowvram, or use placeholder/gemini images"),
        ("Facebook credentials", bool(os.getenv("FB_PAGE_ID") and os.getenv("FB_SYSTEM_USER_ACCESS_TOKEN")),
         "FB_PAGE_ID and FB_SYSTEM_USER_ACCESS_TOKEN in .env"),
        ("Logo at assets/logo.png", (BACKEND / "assets" / "logo.png").exists(), "Optional watermark"),
    ]
