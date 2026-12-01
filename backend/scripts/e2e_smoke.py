#!/usr/bin/env python
"""Headless smoke test of Phases 2-3 with no GPU, ComfyUI or network:
sample Reel -> DB -> placeholder images + tone voice -> FFmpeg render.   Run from backend/:  python scripts/e2e_smoke.py"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["PB_OFFLINE_TTS"] = "1"
import django  # noqa: E402

django.setup()
from django.core.management import call_command  # noqa: E402

call_command("migrate", verbosity=0)
call_command("seed_assets", verbosity=0)
from factory.models import Episode, Scene  # noqa: E402
from factory.sample_reel import SAMPLE_REEL  # noqa: E402
from factory.services.media_pipeline import make_puzzle_image, make_thumbnail, run_media  # noqa: E402
from factory.services.validators import RuleValidator, sanitize_tts  # noqa: E402
from factory.services.video_renderer import VideoRenderer  # noqa: E402

ep = Episode.objects.create(
    title="SMOKE TEST: why no cavities?", topic_idea="smoke test", bucket="A", video_format="REEL_9_16", target_scene_count=10,
    thumbnail_prompt="one shocked caveman holding a twig, center composition",
    fb_metadata={"clean_title": "No toothbrush, no cavities?", "body": "Fifty thousand years ago nobody brushed.",
                 "cta": "Comment YES or NO: would you chew a twig?", "hashtags": ["#history", "#health", "#caveman"]},
    puzzle_post_data={"image_prompt": "a cave wall with five tools, one is different", "caption": "92% miss it."},
    status="SCRIPT_APPROVED")
for i, b in enumerate(SAMPLE_REEL, 1):
    Scene.objects.create(episode=ep, scene_number=i, script_text=sanitize_tts(b["script_text"]), image_prompt="caveman chewing a twig",
                         characters_present=["KAEL"], expression_tag=b["expression_tag"], overlay_text=b["overlay_text"],
                         motion_cue=b["motion_cue"], sfx_tag="", bgm_mood="calm")
print("QC:", [str(v) for v in RuleValidator.validate_reel_total(
    [{"script_text": s.script_text} for s in ep.scenes.all()]).violations] or "total words OK")
run_media(ep, "placeholder", offline_tts=True, progress=lambda d, t, m="": print(f"  media {d}/{t} {m}"))
make_thumbnail(ep, "placeholder")
make_puzzle_image(ep, "placeholder")
final = VideoRenderer(ep, force_cpu=True).render_episode(progress=lambda d, t, m="": print(f"  render {d}/{t} {m}"))
ep.refresh_from_db()
print("DONE", ep.status, final, f"{final.stat().st_size / 1e6:.1f} MB")
