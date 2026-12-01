#!/usr/bin/env python
"""End-to-end 10-beat Reel prototype: edge-tts -> per-scene FFmpeg clips -> stitch -> audio mix.

Usage (from backend/):
  python scripts/reel_prototype.py                       # NVENC, real edge-tts voice
  python scripts/reel_prototype.py --cpu                 # libx264 if no NVIDIA GPU
  python scripts/reel_prototype.py --offline --cpu       # no network: synthetic tone voice (for testing)
  python scripts/reel_prototype.py --images my_imgs/     # use 01.png..10.png (e.g. from ComfyUI) instead of placeholders
  python scripts/reel_prototype.py --script beats.json --bgm music.mp3 --logo logo.png

Per clip: Ken Burns zoompan, burned UPPERCASE overlay (drawtext), word-synced ASS captions, optional logo.
All text lives inside the Reel safe zone: middle 60% vertically, right 15% clear.
Phase 3 adds: sfx_tag layering, 16:9 long-form, concat of hundreds of clips.
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from factory.sample_reel import SAMPLE_REEL  # noqa: E402
from factory.services.validators import RuleValidator, sanitize_tts  # noqa: E402

W, H, FPS = 1080, 1920, 30
PAD = 0.15  # tail after the last word; keeps dead air well under 1s
SAFE = RuleValidator.reel_safe_rect(W, H)


def run(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"FFmpeg/ffprobe failed:\n{' '.join(map(str, cmd))}\n{r.stderr[-2500:]}")
    return r


def probe_duration(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(r.stdout.strip())


def pick_encoder(force_cpu):
    cpu = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    if force_cpu:
        return "libx264", cpu
    probe = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
         "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    if probe.returncode == 0:
        return "h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"]
    print("NVENC unavailable, falling back to libx264.")
    return "libx264", cpu


# ----------------------------------------------------------------------------- audio


async def tts_edge(text, voice, rate, mp3_path):
    import edge_tts
    try:
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # older edge-tts emits word boundaries by default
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


def tts_offline(text, mp3_path):
    """Synthetic voice stand-in: quiet tone, evenly spaced word times. Only for pipeline tests."""
    toks = text.split()
    dur = len(toks) * 0.36
    run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=180:sample_rate=44100:duration={dur}",
         "-af", "volume=0.25", "-c:a", "libmp3lame", str(mp3_path)])
    step = dur / len(toks)
    return [{"text": t, "start": i * step, "end": (i + 1) * step} for i, t in enumerate(toks)]


# ----------------------------------------------------------------------------- captions


def ass_time(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(words, total, path, group=3):
    """Word-synced karaoke captions, 3 words at a time, bottom-anchored inside the safe zone."""
    margin_v = H - SAFE["y1"] + 40  # keep text above the bottom 25% band
    margin_r = W - SAFE["x1"]  # keep right 15% clear
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\nWrapStyle: 2\n\n"
        "[V4+ Styles]\nFormat: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,"
        "Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
        "Style: Cap,Arial Black,76,&H0000E5FF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,6,3,2,40,%d,%d,1\n\n"
        "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n"
    ) % (W, H, margin_r, margin_v)
    lines = []
    for i in range(0, len(words), group):
        grp = words[i:i + group]
        g_end = words[i + group]["start"] if i + group < len(words) else total
        parts = []
        for j, w in enumerate(grp):
            nxt = grp[j + 1]["start"] if j + 1 < len(grp) else g_end
            parts.append("{\\k%d}%s" % (max(1, round((nxt - w["start"]) * 100)), w["text"].upper()))
        lines.append(f"Dialogue: 0,{ass_time(grp[0]['start'])},{ass_time(g_end)},Cap,,0,0,0,,{' '.join(parts)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ----------------------------------------------------------------------------- video


def zoompan_expr(cue, frames):
    c = "ih/2-(ih/zoom/2)"
    return {
        "ZOOM_IN": f"z='1+0.15*on/{frames}':x='iw/2-(iw/zoom/2)':y='{c}'",
        "ZOOM_OUT": f"z='1.15-0.15*on/{frames}':x='iw/2-(iw/zoom/2)':y='{c}'",
        "PAN_LEFT": f"z='1.12':x='(iw-iw/zoom)*(1-on/{frames})':y='{c}'",
        "PAN_RIGHT": f"z='1.12':x='(iw-iw/zoom)*on/{frames}':y='{c}'",
        "STATIC": f"z='1':x='iw/2-(iw/zoom/2)':y='{c}'",
    }[cue]


def make_placeholder(path, n):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        s = int(30 * y / H)
        d.line([(0, y), (W, y)], fill=(224 - s, 198 - s, 150 - s))
    cx, cy = W // 2 - 80, H // 2 - 60
    d.ellipse([cx - 80, cy - 320, cx + 80, cy - 160], outline="black", width=14, fill=(242, 222, 182))
    for a, b in [((cx, cy - 160), (cx, cy + 90)), ((cx, cy - 100), (cx - 130, cy)), ((cx, cy - 100), (cx + 130, cy - 20)),
                 ((cx, cy + 90), (cx - 90, cy + 260)), ((cx, cy + 90), (cx + 90, cy + 260))]:
        d.line([a, b], fill="black", width=14)
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:
        font = ImageFont.load_default()
    d.text((cx, cy + 380), f"PLACEHOLDER {n:02d}", font=font, fill=(60, 40, 20), anchor="mm")
    img.save(path)


def render_clip(work, idx, scene, dur, enc_args, image, logo):
    frames = max(1, round(dur * FPS))
    (work / f"ov{idx:02d}.txt").write_text(scene.get("overlay_text", ""), encoding="utf-8")
    font = os.getenv("PB_FONT")  # e.g. C\:/Windows/Fonts/impact.ttf (colon escaped on Windows)
    chain = [
        "[0:v]scale=1620:2880:force_original_aspect_ratio=increase,crop=1620:2880",
        f"zoompan={zoompan_expr(scene['motion_cue'], frames)}:d={frames}:s={W}x{H}:fps={FPS}",
        "format=yuv420p",
    ]
    if scene.get("overlay_text"):
        dt = (f"drawtext=textfile=ov{idx:02d}.txt:fontsize=92:fontcolor=white:borderw=8:bordercolor=black:"
              f"shadowx=5:shadowy=5:shadowcolor=black@0.6:x=({SAFE['x1']}-text_w)/2:y={SAFE['y0'] + 40}")
        if font:
            dt += f":fontfile='{font}'"
        chain.append(dt)
    chain.append(f"subtitles=s{idx:02d}.ass")
    graph = ",".join(chain) + "[v0]"
    inputs = ["-i", str(image), "-i", f"a{idx:02d}.mp3"]
    if logo:  # inside the safe zone corner, never under the platform UI
        inputs += ["-i", str(logo)]
        graph += f";[2:v]scale=150:-1[wm];[v0][wm]overlay=x={SAFE['x1']}-w-20:y={SAFE['y0']}+20[v]"
    else:
        graph += ";[v0]null[v]"
    graph += ";[1:a]aresample=48000,apad[a]"
    out = f"c{idx:02d}.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           "-t", f"{dur:.3f}", "-r", str(FPS), *enc_args, "-pix_fmt", "yuv420p", "-g", "60",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out]
    run(cmd, cwd=work)
    return work / out


def stitch_and_mix(work, clips, final, bgm):
    (work / "list.txt").write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "raw.mp4"], cwd=work)
    if bgm:
        fc = ("[0:a]asplit=2[vo][sc];[1:a]aloop=loop=-1:size=2147483647,volume=0.30[bg];"
              "[bg][sc]sidechaincompress=threshold=0.04:ratio=10:attack=15:release=350[duck];"
              "[vo][duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix];"
              "[mix]loudnorm=I=-16:TP=-1.5:LRA=11[a]")
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", "raw.mp4", "-stream_loop", "-1", "-i", str(Path(bgm).resolve()),
               "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
               "-shortest", "-movflags", "+faststart", str(final.resolve())]
    else:
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", "raw.mp4", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
               "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(final.resolve())]
    run(cmd, cwd=work)


# ----------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="media/prototype")
    ap.add_argument("--script", help="JSON list of beats (script_text, overlay_text, motion_cue)")
    ap.add_argument("--images", help="dir with 01.png..10.png; default = generated placeholders")
    ap.add_argument("--voice", default="en-US-AndrewNeural")
    ap.add_argument("--rate", default="+0%")
    ap.add_argument("--bgm")
    ap.add_argument("--logo")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--offline", action="store_true", help="skip edge-tts; synthetic audio")
    ap.add_argument("--force", action="store_true", help="render even if QC fails")
    a = ap.parse_args()

    beats = json.loads(Path(a.script).read_text(encoding="utf-8")) if a.script else SAMPLE_REEL
    for i, b in enumerate(beats, 1):
        b["scene_number"] = i
        b["script_text"] = sanitize_tts(b["script_text"])
        b.setdefault("image_prompt", "placeholder")
        b.setdefault("characters_present", [])
        b.setdefault("overlay_text", "")
        b.setdefault("motion_cue", "ZOOM_IN")
        b.setdefault("expression_tag", "CONFUSED")
    qc = RuleValidator.validate_reel_total(beats)
    for b in beats:
        qc.extend(RuleValidator.validate_scene(b, "REEL_9_16"))
    for v in qc.violations:
        print("QC:", v)
    if not qc.ok and not a.force:
        sys.exit("QC failed; fix the script or pass --force.")

    work = Path(a.out).resolve()
    work.mkdir(parents=True, exist_ok=True)
    enc_name, enc_args = pick_encoder(a.cpu)
    print(f"Encoder: {enc_name}")

    clips = []
    for i, b in enumerate(beats, 1):
        mp3 = work / f"a{i:02d}.mp3"
        words = tts_offline(b["script_text"], mp3) if a.offline else asyncio.run(
            tts_edge(b["script_text"], a.voice, a.rate, mp3))
        dur = probe_duration(mp3) + PAD
        write_ass(words, dur, work / f"s{i:02d}.ass")
        if a.images:
            image = next(p for p in Path(a.images).glob(f"{i:02d}.*"))
        else:
            image = work / f"img{i:02d}.png"
            make_placeholder(image, i)
        clips.append(render_clip(work, i, b, dur, enc_args, image.resolve(), Path(a.logo).resolve() if a.logo else None))
        print(f"beat {i:02d}: {dur:.2f}s  {b['script_text']}")

    final = work / "reel_final.mp4"
    stitch_and_mix(work, clips, final, a.bgm)
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name",
             "-of", "csv=p=0", str(final)])
    print(f"\nDONE {final}\n  stream: {r.stdout.strip()}  duration: {probe_duration(final):.1f}s")


if __name__ == "__main__":
    main()
