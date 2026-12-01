"""One-click pipeline: script -> QC gate -> voice + images -> render. Stops at READY.

Publishing stays a manual click on purpose until you have verified the Graph API on a test Page.
If QC fails after the automatic retries, autopilot stops and leaves the episode in QC_FAILED for you to fix.
"""
from __future__ import annotations

from ..models import Episode
from .gemini_service import GeminiScriptService
from .media_pipeline import make_puzzle_image, make_thumbnail, run_media
from .video_renderer import VideoRenderer


def run_autopilot(ep_id: int, image_backend="comfy", offline_tts=False, force_cpu=False, progress=None):
    P = (lambda *a: progress(*a)) if progress else (lambda *a: None)
    ep = Episode.objects.get(pk=ep_id)
    if not ep.scenes.exists():
        P(0, 4, "Writing script")
        GeminiScriptService().run_full_script(ep)
        ep.refresh_from_db()
    if ep.status != Episode.Status.SCRIPT_READY:
        raise RuntimeError("Script did not pass QC after automatic retries. Open Script Review, fix the flagged scenes, "
                           "then approve (or run Autopilot again).")
    ep.status = Episode.Status.SCRIPT_APPROVED
    ep.save(update_fields=["status"])
    P(1, 4, "Generating voice and images")
    run_media(ep, image_backend, offline_tts=offline_tts)
    ep.refresh_from_db()
    P(2, 4, "Thumbnail and puzzle image")
    for fn in (make_thumbnail, make_puzzle_image):
        try:
            fn(ep, image_backend)
        except Exception:  # noqa: BLE001  non-fatal: fix on Storyboard QA
            pass
    P(3, 4, "Rendering video")
    VideoRenderer(ep, force_cpu=force_cpu).render_episode()
    P(4, 4, "Ready for review")
