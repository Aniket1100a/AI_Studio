"""Phase 2: edge-tts voiceover with word-level timestamps (feeds Reel captions)."""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

DEFAULT_VOICE = os.getenv("PB_VOICE", "en-US-AndrewNeural")
DEFAULT_RATE = os.getenv("PB_RATE", "+0%")


def probe_duration(path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {r.stderr[-500:]}")
    return float(r.stdout.strip())


async def _edge(text, voice, rate, mp3_path):
    import edge_tts
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # older versions emit word boundaries by default
        comm = edge_tts.Communicate(text, voice, rate=rate)
    words = []
    with open(mp3_path, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7  # 100-ns ticks -> seconds
                words.append({"text": chunk["text"], "start": start, "end": start + chunk["duration"] / 1e7})
    return words


def _even_words(text, duration):
    toks = text.split()
    step = duration / max(1, len(toks))
    return [{"text": t, "start": i * step, "end": (i + 1) * step} for i, t in enumerate(toks)]


def _offline(text, mp3_path):
    """Synthetic tone voice for pipeline tests when there is no network. Never for real output."""
    dur = max(1, len(text.split())) * 0.36
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=180:sample_rate=44100:duration={dur}",
         "-af", "volume=0.25", "-c:a", "libmp3lame", str(mp3_path)], check=True)
    return _even_words(text, dur)


def synthesize(text: str, mp3_path, voice: str = DEFAULT_VOICE, rate: str = DEFAULT_RATE, offline: bool = False):
    """Returns (word_timestamps, duration_seconds). Runs safely inside worker threads."""
    mp3_path = Path(mp3_path)
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    if offline or os.getenv("PB_OFFLINE_TTS") == "1":
        words = _offline(text, mp3_path)
    else:
        words = asyncio.run(_edge(text, voice, rate, mp3_path))
    dur = probe_duration(mp3_path)
    if not words:
        words = _even_words(text, dur)
    return words, dur
