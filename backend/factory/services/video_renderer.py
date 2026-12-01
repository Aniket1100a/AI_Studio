"""Phase 3: GPU-accelerated FFmpeg assembler (h264_nvenc, falls back to libx264).

Per scene: Ken Burns zoompan for audio_duration + PAD, burned UPPERCASE overlay, watermark, optional SFX.
Reels also get word-synced ASS captions inside the safe zone. Then concat, BGM with sidechain ducking, loudnorm.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path

from django.conf import settings

from ..constants import VIDEO_FORMATS
from ..models import Episode, Scene
from .validators import RuleValidator

FPS = 30
PAD = 0.15  # tail after the last word, keeps dead air far below 1s
AUDIO_EXT = (".mp3", ".wav", ".ogg", ".m4a")


class RenderError(RuntimeError):
    pass


def run(cmd, cwd=None):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RenderError(f"{' '.join(map(str, cmd))[:300]}\n{r.stderr[-1800:]}")
    return r


def pick_encoder(force_cpu=False):
    cpu = ("libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"])
    if force_cpu:
        return cpu
    probe = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.1",
         "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    if probe.returncode == 0:
        return "h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"]
    return cpu


def ass_time(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(words, total, path, W, H, safe, group=3):
    """Word-synced karaoke captions, 3 words at a time, kept above the bottom 25% and left of the right 15%."""
    margin_v = H - safe["y1"] + 40
    margin_r = W - safe["x1"]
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


def zoompan_expr(cue, frames):
    c = "ih/2-(ih/zoom/2)"
    return {
        "ZOOM_IN": f"z='1+0.15*on/{frames}':x='iw/2-(iw/zoom/2)':y='{c}'",
        "ZOOM_OUT": f"z='1.15-0.15*on/{frames}':x='iw/2-(iw/zoom/2)':y='{c}'",
        "PAN_LEFT": f"z='1.12':x='(iw-iw/zoom)*(1-on/{frames})':y='{c}'",
        "PAN_RIGHT": f"z='1.12':x='(iw-iw/zoom)*on/{frames}':y='{c}'",
        "STATIC": f"z='1':x='iw/2-(iw/zoom/2)':y='{c}'",
    }.get(cue, f"z='1':x='iw/2-(iw/zoom/2)':y='{c}'")


def _find_audio(folder: Path, stem: str):
    if not stem:
        return None
    for ext in AUDIO_EXT:
        p = folder / f"{stem}{ext}"
        if p.exists():
            return p
    return None


def media_path(f) -> Path:
    return Path(settings.MEDIA_ROOT) / f.name


class VideoRenderer:
    def __init__(self, ep: Episode, force_cpu=False, font: str | None = None, logo: str | None = None):
        self.ep = ep
        self.W, self.H = VIDEO_FORMATS[ep.video_format]["size"]
        self.is_reel = ep.is_reel
        self.safe = RuleValidator.reel_safe_rect(self.W, self.H) if self.is_reel else None
        self.enc_name, self.enc = pick_encoder(force_cpu)
        self.font = font or os.getenv("PB_FONT")  # Windows e.g. C\:/Windows/Fonts/impact.ttf
        self.logo = Path(logo or settings.ASSETS_DIR / "logo.png")
        self.logo = self.logo if self.logo.exists() else None
        self.root = Path(settings.MEDIA_ROOT) / "episodes" / str(ep.pk)
        self.work = self.root / "work"
        self.clips_dir = self.root / "clips"
        self.work.mkdir(parents=True, exist_ok=True)
        self.clips_dir.mkdir(parents=True, exist_ok=True)

    # -- one scene ----------------------------------------------------------
    def render_scene(self, scene: Scene) -> Path:
        if not (scene.image_file and scene.audio_file and scene.audio_duration):
            raise RenderError(f"Scene {scene.scene_number} is missing image or audio.")
        W, H, n = self.W, self.H, scene.scene_number
        dur = scene.audio_duration + PAD
        frames = max(1, round(dur * FPS))
        ov_name = f"ov{n:03d}.txt"
        (self.work / ov_name).write_text(scene.overlay_text or "", encoding="utf-8")

        chain = [
            f"[0:v]scale={int(W * 1.5)}:{int(H * 1.5)}:force_original_aspect_ratio=increase,crop={int(W * 1.5)}:{int(H * 1.5)}",
            f"zoompan={zoompan_expr(scene.motion_cue, frames)}:d={frames}:s={W}x{H}:fps={FPS}",
            "format=yuv420p",
        ]
        if scene.overlay_text:
            if self.is_reel:
                x, y, size = f"({self.safe['x1']}-text_w)/2", self.safe["y0"] + 40, 92
            else:
                x, y, size = "(w-text_w)/2", 70, 84
            dt = (f"drawtext=textfile={ov_name}:fontsize={size}:fontcolor=white:borderw=8:bordercolor=black:"
                  f"shadowx=5:shadowy=5:shadowcolor=black@0.6:x={x}:y={y}")
            if self.font:
                dt += f":fontfile='{self.font}'"
            chain.append(dt)
        if self.is_reel:
            ass = f"s{n:03d}.ass"
            write_ass(scene.word_timestamps or [], dur, self.work / ass, W, H, self.safe)
            if scene.word_timestamps:
                chain.append(f"subtitles={ass}")
        graph = ",".join(chain) + "[v0]"

        inputs = ["-i", media_path(scene.image_file), "-i", media_path(scene.audio_file)]
        nxt = 2
        if self.logo:
            inputs += ["-i", self.logo]
            if self.is_reel:  # inside the safe zone, not under Facebook's UI
                pos = f"x={self.safe['x1']}-w-20:y={self.safe['y0']}+20"
            else:
                pos = "x=W-w-30:y=H-h-30"
            graph += f";[{nxt}:v]scale={150 if self.is_reel else 170}:-1[wm];[v0][wm]overlay={pos}[v]"
            nxt += 1
        else:
            graph += ";[v0]null[v]"
        sfx = _find_audio(settings.ASSETS_DIR / "sfx", scene.sfx_tag)
        if sfx:
            inputs += ["-i", sfx]
            graph += (f";[1:a]aresample=48000,apad[vo];[{nxt}:a]aresample=48000,volume=0.55[fx];"
                      "[vo][fx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        else:
            graph += ";[1:a]aresample=48000,apad[a]"

        out = self.clips_dir / f"c{n:03d}.mp4"
        run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
             "-t", f"{dur:.3f}", "-r", FPS, *self.enc, "-pix_fmt", "yuv420p", "-g", "60",
             "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out], cwd=self.work)
        scene.rendered_clip.name = str(out.relative_to(settings.MEDIA_ROOT)).replace("\\", "/")
        scene.save(update_fields=["rendered_clip"])
        return out

    # -- whole episode ------------------------------------------------------
    def _pick_bgm(self, scenes):
        moods = [s.bgm_mood for s in scenes if s.bgm_mood]
        folder = settings.ASSETS_DIR / "bgm"
        for mood in [*(m for m, _ in Counter(moods).most_common()), "default"]:
            p = _find_audio(folder, mood)
            if p:
                return p
        return None

    def stitch(self, clips, bgm=None) -> Path:
        lst = self.work / "list.txt"
        lst.write_text("".join(f"file '{c.resolve().as_posix()}'\n" for c in clips), encoding="utf-8")
        raw = self.work / "raw.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", raw])
        final = self.root / "final.mp4"
        if bgm:
            fc = ("[0:a]asplit=2[vo][sc];[1:a]volume=0.30[bg];"
                  "[bg][sc]sidechaincompress=threshold=0.04:ratio=10:attack=15:release=350[duck];"
                  "[vo][duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix];"
                  "[mix]loudnorm=I=-16:TP=-1.5:LRA=11[a]")
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", raw, "-stream_loop", "-1", "-i", bgm, "-filter_complex", fc,
                   "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                   "-movflags", "+faststart", final]
        else:
            cmd = ["ffmpeg", "-y", "-v", "error", "-i", raw, "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:v", "copy",
                   "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", final]
        run(cmd)
        return final

    def render_episode(self, progress=None, rerender_all=False) -> Path:
        scenes = list(self.ep.scenes.order_by("scene_number"))
        bad = [s.scene_number for s in scenes if not (s.image_file and s.audio_file)]
        if bad:
            raise RenderError(f"Scenes missing media: {bad[:15]}{'...' if len(bad) > 15 else ''}")
        self.ep.status = Episode.Status.RENDERING
        self.ep.save(update_fields=["status"])
        clips = []
        try:
            for i, s in enumerate(scenes, 1):
                existing = media_path(s.rendered_clip) if s.rendered_clip else None
                if existing and existing.exists() and not rerender_all:
                    clips.append(existing)
                else:
                    clips.append(self.render_scene(s))
                if progress:
                    progress(i, len(scenes) + 1, f"Rendered scene {s.scene_number} ({self.enc_name})")
            final = self.stitch(clips, self._pick_bgm(scenes))
            self.ep.final_video.name = str(final.relative_to(settings.MEDIA_ROOT)).replace("\\", "/")
            self.ep.status = Episode.Status.READY
            self.ep.save(update_fields=["final_video", "status"])
            if progress:
                progress(len(scenes) + 1, len(scenes) + 1, "Stitched and mixed")
            return final
        except Exception:
            self.ep.status = Episode.Status.MEDIA_READY
            self.ep.save(update_fields=["status"])
            raise
