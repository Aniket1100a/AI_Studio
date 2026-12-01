"""Phase 2 orchestration: per-scene voice + image generation, regeneration, thumbnail and puzzle image."""
from __future__ import annotations

import logging
import random
from pathlib import Path

from django.conf import settings

from ..constants import EXPRESSIONS, STYLE_LOCK
from ..models import CharacterAsset, Episode, Scene
from . import tts_service
from .comfy_service import NEGATIVE, get_backend

log = logging.getLogger(__name__)

SIZES = {"LONG_16_9": (1344, 768), "REEL_9_16": (768, 1344), "THUMB": (1344, 768), "PUZZLE_4_5": (896, 1120)}


def ep_root(ep: Episode) -> Path:
    p = Path(settings.MEDIA_ROOT) / "episodes" / str(ep.pk)
    for sub in ("images", "audio", "clips"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def _rel(p: Path) -> str:
    return str(Path(p).relative_to(settings.MEDIA_ROOT)).replace("\\", "/")


def build_prompt(characters: list[str], expression: str, image_prompt: str, extra: str = "") -> str:
    """Trigger words + locked look + expression + scene action. Cast looks come from the DB, never from Gemini."""
    assets = {c.name: c for c in CharacterAsset.objects.filter(is_active=True)}
    present = [assets[c.upper()] for c in characters if c.upper() in assets]
    parts = [STYLE_LOCK]
    for c in present:
        parts.append(f"{c.trigger_word}, {c.visual_lock_prompt}")
    if present and expression in EXPRESSIONS:
        parts.append(EXPRESSIONS[expression])
    parts.append(image_prompt)
    if extra:
        parts.append(extra)
    parts.append("no text, no letters")
    return ", ".join(p.strip().rstrip(",") for p in parts if p)


def refresh_status(scene: Scene):
    scene.status = Scene.Status.GENERATED if (scene.image_file and scene.audio_file) else Scene.Status.PENDING
    scene.save(update_fields=["status"])


def make_audio(scene: Scene, voice=None, rate=None, offline=False):
    ep = scene.episode
    mp3 = ep_root(ep) / "audio" / f"{scene.scene_number:03d}.mp3"
    words, dur = tts_service.synthesize(
        scene.script_text, mp3, voice or tts_service.DEFAULT_VOICE, rate or tts_service.DEFAULT_RATE, offline)
    scene.audio_file.name = _rel(mp3)
    scene.audio_duration, scene.word_timestamps = dur, words
    scene.rendered_clip = None  # any cached clip is now stale
    scene.save(update_fields=["audio_file", "audio_duration", "word_timestamps", "rendered_clip"])
    refresh_status(scene)


def make_image(scene: Scene, backend, new_seed=True):
    ep = scene.episode
    w, h = SIZES[ep.video_format]
    out = ep_root(ep) / "images" / f"{scene.scene_number:03d}.png"
    prompt = build_prompt(scene.characters_present, scene.expression_tag, scene.image_prompt)
    refs = [Path(settings.MEDIA_ROOT) / c.reference_image.name
            for c in CharacterAsset.objects.filter(name__in=[x.upper() for x in scene.characters_present])
            if c.reference_image and (Path(settings.MEDIA_ROOT) / c.reference_image.name).exists()]
    backend.generate(prompt, NEGATIVE, w, h, random.randint(1, 2**31 - 1), out, refs=refs)
    scene.image_file.name = _rel(out)
    scene.rendered_clip = None
    scene.save(update_fields=["image_file", "rendered_clip"])
    refresh_status(scene)


def run_media(ep: Episode, backend_name="comfy", voice=None, rate=None, offline_tts=False,
              only_missing=True, progress=None):
    """Audio + images for every scene that needs them. One failed scene never stops the batch."""
    backend = get_backend(backend_name)
    ep.status = Episode.Status.GENERATING_MEDIA
    ep.save(update_fields=["status"])
    scenes = list(ep.scenes.order_by("scene_number"))
    failures = []
    for i, s in enumerate(scenes, 1):
        try:
            if not (only_missing and s.audio_file):
                make_audio(s, voice, rate, offline_tts)
            if not (only_missing and s.image_file):
                make_image(s, backend)
        except Exception as e:  # noqa: BLE001
            log.exception("scene %s failed", s.scene_number)
            s.status = Scene.Status.FAILED
            s.save(update_fields=["status"])
            failures.append(f"scene {s.scene_number}: {e}")
        if progress:
            progress(i, len(scenes), f"Scene {s.scene_number}/{len(scenes)}" + (f" ({len(failures)} failed)" if failures else ""))
    ready = not ep.scenes.exclude(status=Scene.Status.GENERATED).exists()
    ep.status = Episode.Status.MEDIA_READY if ready else Episode.Status.SCRIPT_APPROVED
    ep.save(update_fields=["status"])
    if failures:
        raise RuntimeError(f"{len(failures)} scene(s) failed; fix and click Generate again (only missing media is redone).\n"
                           + "\n".join(failures[:8]))


def make_thumbnail(ep: Episode, backend_name="comfy"):
    out = ep_root(ep) / "thumbnail.png"
    w, h = SIZES["THUMB"]
    get_backend(backend_name).generate(f"{STYLE_LOCK}, {ep.thumbnail_prompt}, no text, no letters", NEGATIVE, w, h,
                                       random.randint(1, 2**31 - 1), out)
    ep.thumbnail_image.name = _rel(out)
    ep.save(update_fields=["thumbnail_image"])


def make_puzzle_image(ep: Episode, backend_name="comfy"):
    out = ep_root(ep) / "puzzle.png"
    w, h = SIZES["PUZZLE_4_5"]
    prompt = ep.puzzle_post_data.get("image_prompt", "")
    get_backend(backend_name).generate(f"{STYLE_LOCK}, {prompt}, no text, no letters", NEGATIVE, w, h,
                                       random.randint(1, 2**31 - 1), out)
    ep.puzzle_post_data = {**ep.puzzle_post_data, "image_path": _rel(out)}
    ep.save(update_fields=["puzzle_post_data"])
