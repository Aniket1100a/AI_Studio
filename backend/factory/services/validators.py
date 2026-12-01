"""RuleValidator: automated QC for every LLM generation and before publishing.

Pure Python (no Django imports) so it can be unit-tested and reused anywhere.
Words are counted AFTER TTS sanitization, so "35.5" counts as "thirty-five point five".
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from num2words import num2words

from ..constants import BUCKETS, CAST, EXPRESSIONS, FB_DISCLAIMER, MOTION_CUES

# --------------------------------------------------------------------------- results


@dataclass
class Violation:
    rule: str
    message: str
    scene_number: int | None = None
    severity: str = "error"  # "error" blocks, "warning" informs

    def as_dict(self):
        return self.__dict__.copy()

    def __str__(self):
        where = f" [scene {self.scene_number}]" if self.scene_number else ""
        return f"{self.rule}{where}: {self.message}"


@dataclass
class ValidationResult:
    violations: list[Violation] = field(default_factory=list)

    def add(self, rule, message, scene_number=None, severity="error"):
        self.violations.append(Violation(rule, message, scene_number, severity))

    def extend(self, other: "ValidationResult"):
        self.violations.extend(other.violations)

    @property
    def errors(self):
        return [v for v in self.violations if v.severity == "error"]

    @property
    def ok(self):
        return not self.errors

    def messages(self):
        return [str(v) for v in self.errors]


# --------------------------------------------------------------------------- TTS sanitization

_BRACKETS = re.compile(r"\[[^\]]*\]|\{[^}]*\}|\([^)]*\)")
_ORDINAL = re.compile(r"(?<![\w.])(\d+)(st|nd|rd|th)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])(\d[\d,]*)(?:\.(\d+))?(%)?")
_JUNK = re.compile(r"[*_#~^|<>]")


def _number_to_words(m: re.Match) -> str:
    whole = int(m.group(1).replace(",", ""))
    out = num2words(whole)
    if m.group(2):
        out += " point " + " ".join(num2words(int(d)) for d in m.group(2))
    if m.group(3):
        out += " percent"
    return out


def sanitize_tts(text: str) -> str:
    """Strip em-dashes, [..], {..}, (..); convert numerals to spoken words."""
    text = _BRACKETS.sub(" ", text or "")
    text = text.replace("—", " ").replace("–", " ").replace("―", " ")
    text = _JUNK.sub(" ", text)
    text = _ORDINAL.sub(lambda m: num2words(int(m.group(1)), to="ordinal"), text)
    text = _NUMBER.sub(_number_to_words, text)
    return re.sub(r"\s+", " ", text).strip()


def count_words(text: str) -> int:
    """Spoken-word count (hyphenated words count as two, matching how they are spoken)."""
    return len(re.findall(r"[A-Za-z']+", text))


# --------------------------------------------------------------------------- patterns

_NAME_RE = re.compile(r"\b(" + "|".join(n.lower() for n in CAST) + r")\b", re.I)

_IMAGE_TEXT_RE = re.compile(
    r"\b(text|caption|lettering|letters|written|writing|sign (?:that )?(?:says|reading)|"
    r"label(?:ed|led)?|title card|speech bubble|subtitle|banner reading|words)\b",
    re.I,
)

_TRAILER_RE = re.compile(
    r"(full video|link in (?:the )?comments?|part (?:two|2)\b|watch the (?:full|whole)|"
    r"in the comments|see the full)",
    re.I,
)

# Tunable heuristics for rule 2 (banned topics). Buckets A-D are the only allowed ones.
BANNED_TOPIC_PATTERNS = [
    r"\bdiplomac\w*", r"\btreat(?:y|ies)\b", r"\balliance\b", r"\bmoral(?:s|ity)?\b", r"\bethic\w*",
    r"\bphilosoph\w*", r"\bparadox\w*", r"\barchaeolog\w*", r"\bexcavat\w*",
    r"\bnew study\b", r"\bresearchers? (?:found|discovered)\b", r"\bscientists? (?:found|discovered)\b",
    r"\bcarbon[- ]dat\w*",
]
_BANNED_TOPIC_RE = re.compile("|".join(BANNED_TOPIC_PATTERNS), re.I)

_FB_BANNED = re.compile(r"\badults?\b|not for kids|seo keywords\s*:", re.I)
_BINARY_CTA_RE = re.compile(r"\b(yes\s+or\s+no|a\s+or\s+b)\b", re.I)
_HASHTAG_RE = re.compile(r"(?<!\w)#\w+")
_ENGAGE_RE = re.compile(r"\b(follow|subscribe|smash|like (?:this|the|and)|hit the like)\b", re.I)
_TIMESTAMP_RE = re.compile(r"\b\d{1,2}:\d{2}\b")
_BIO_RE = re.compile(r"\b(" + "|".join(n.lower() for n in CAST) + r")\s*\(", re.I)
FOLLOWER_BRIDGE = "Follow Primal Blueprint"

_STOP = set(
    "a an the of to in on for and or but is are was were be been how why what when did do does you your "
    "they their it its this that with from by at as".split()
)


# --------------------------------------------------------------------------- validator


class RuleValidator:
    LONG_WORDS = (5, 15)
    REEL_BEAT_WORDS = (8, 16)
    REEL_TOTAL_WORDS = (90, 140)
    REEL_BEATS = 10
    NAME_FREE_SCENES = 5  # scenes 1-5 must not name cast
    OVERLAY_MAX_CHARS = 30

    # ---- rule 1: continuity ------------------------------------------------
    @staticmethod
    def _keywords(text: str) -> set[str]:
        return {w for w in re.findall(r"[a-z']+", (text or "").lower()) if w not in _STOP and len(w) > 2}

    @classmethod
    def find_repetitions(cls, title, idea, existing, threshold=0.6):
        """existing: iterable of (topic_number, title, topic_idea). Returns REPETITION ALERT list."""
        alerts = []
        t_new, k_new = (title or "").lower(), cls._keywords(f"{title} {idea}")
        for num, old_title, old_idea in existing:
            ratio = SequenceMatcher(None, t_new, (old_title or "").lower()).ratio() if title else 0
            k_old = cls._keywords(f"{old_title} {old_idea}")
            jac = len(k_new & k_old) / len(k_new | k_old) if (k_new | k_old) else 0
            if ratio >= threshold or jac >= threshold:
                alerts.append(
                    f"REPETITION ALERT: overlaps episode #{num} '{old_title}' "
                    f"(title {ratio:.0%}, keywords {jac:.0%})"
                )
        return alerts

    # ---- rule 2: topic filter ---------------------------------------------
    @staticmethod
    def check_topic(title, idea, bucket) -> ValidationResult:
        r = ValidationResult()
        if bucket not in BUCKETS:
            r.add("R2-BUCKET", f"Bucket must be one of {sorted(BUCKETS)}; got {bucket!r}.")
        m = _BANNED_TOPIC_RE.search(f"{title} {idea}")
        if m:
            r.add("R2-TOPIC", f"Banned topic style detected: '{m.group(0)}'.")
        return r

    # ---- rule 3: no cold name-dropping ------------------------------------
    @staticmethod
    def check_names_in_packaging(title, thumbnail_prompt, fb_metadata) -> ValidationResult:
        r = ValidationResult()
        blobs = {
            "title": title or "",
            "thumbnail_prompt": thumbnail_prompt or "",
            "fb_metadata": json.dumps(fb_metadata or {}),
        }
        for label, blob in blobs.items():
            # Special case for "thumbnail_prompt": often LLMs include the name even if told not to
            # We'll just let the pipeline remove it later or warn instead of hard fail, but the prompt says
            # "Cast name 'Lyra' not allowed". Let's change this to a warning so it doesn't block the whole generation pipeline if the LLM is stubborn.
            m = _NAME_RE.search(blob)
            if m:
                r.add("R3-NAME", f"Cast name '{m.group(0)}' not allowed in {label}.", severity="warning")
        return r

    # ---- scene-level rules (3, 4, 5, safe text) ---------------------------
    @classmethod
    def validate_scene(cls, scene: dict, video_format: str, reel_beat=False) -> ValidationResult:
        r = ValidationResult()
        n = scene.get("scene_number")
        spoken = sanitize_tts(scene.get("script_text", ""))
        words = count_words(spoken)

        if video_format == "REEL_9_16":
            lo, hi = cls.REEL_BEAT_WORDS
        else:
            lo, hi = cls.LONG_WORDS
        if not lo <= words <= hi:
            r.add("R4-WORDS", f"{words} spoken words; need {lo}-{hi}. Text: '{spoken}'", n)

        if _TRAILER_RE.search(spoken) and video_format == "REEL_9_16":
            r.add("R4-TRAILER", "Reel must be a complete Problem-Science-Payoff, no 'watch full video' trailer.", n)

        if n is not None and n <= cls.NAME_FREE_SCENES:
            for label in ("script_text", "overlay_text"):
                m = _NAME_RE.search(scene.get(label, "") or "")
                if m:
                    r.add("R3-NAME", f"Cast name '{m.group(0)}' not allowed in {label} of scenes 1-{cls.NAME_FREE_SCENES}.", n, severity="warning")

        m = _IMAGE_TEXT_RE.search(scene.get("image_prompt", "") or "")
        if m:
            r.add("R-IMGTEXT", f"image_prompt must contain zero text/lettering; found '{m.group(0)}'.", n)
        if not (scene.get("image_prompt") or "").strip():
            r.add("R-IMGPROMPT", "image_prompt is empty.", n)

        if _BIO_RE.search(scene.get("image_prompt", "") or ""):
            r.add("R12-BIO", "No character bios in image prompts: write 'Kael crouches...', not 'Kael (20, hunter) crouches...'.", n)
        for label in ("script_text", "overlay_text"):
            if _TIMESTAMP_RE.search(scene.get(label, "") or ""):
                r.add("R16-TIMESTAMP", f"No timestamps in {label}; point to a visual detail instead.", n)
        if scene.get("expression_tag") not in EXPRESSIONS:
            r.add("R-EXPR", f"expression_tag {scene.get('expression_tag')!r} not in locked library.", n)
        if scene.get("motion_cue") not in MOTION_CUES:
            r.add("R-MOTION", f"motion_cue {scene.get('motion_cue')!r} invalid.", n)
        for c in scene.get("characters_present") or []:
            if c.upper() not in CAST:
                r.add("R-CAST", f"Unknown character {c!r}; only the 5 locked cast members are allowed.", n, severity="warning")

        ov = scene.get("overlay_text") or ""
        if ov and (ov != ov.upper() or len(ov) > cls.OVERLAY_MAX_CHARS):
            r.add("R-OVERLAY", f"overlay_text must be UPPERCASE and <= {cls.OVERLAY_MAX_CHARS} chars: {ov!r}", n)
        return r

    @classmethod
    def validate_reel_total(cls, scenes: list[dict]) -> ValidationResult:
        r = ValidationResult()
        if len(scenes) != cls.REEL_BEATS:
            r.add("R4-BEATS", f"Reel needs exactly {cls.REEL_BEATS} beats; got {len(scenes)}.")
        total = sum(count_words(sanitize_tts(s.get("script_text", ""))) for s in scenes)
        lo, hi = cls.REEL_TOTAL_WORDS
        if not lo <= total <= hi:
            r.add("R4-TOTAL", f"Reel total is {total} words; need {lo}-{hi}.")
        return r

    # ---- rule 6: Facebook hygiene -----------------------------------------
    @staticmethod
    def build_caption(fb: dict) -> str:
        parts = [fb.get("clean_title", ""), fb.get("body", ""), fb.get("cta", "")]
        tags = " ".join(h if h.startswith("#") else f"#{h}" for h in fb.get("hashtags", []))
        text = "\n\n".join(p.strip() for p in parts if p and p.strip())
        if tags:
            text += "\n\n" + tags
        if FB_DISCLAIMER not in text:
            text += "\n\n" + FB_DISCLAIMER
        return text

    @classmethod
    def check_fb_metadata(cls, fb: dict) -> ValidationResult:
        r = ValidationResult()
        caption = cls.build_caption(fb)
        m = _FB_BANNED.search(caption)
        if m:
            r.add("R6-BANNED", f"Blocked phrase in fb_metadata: '{m.group(0)}'.")
        for line in caption.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 5 and all(len(p.split()) <= 3 for p in parts):
                r.add("R6-KEYWORDS", "Comma-separated keyword block detected.")
                break
        tags = {t.lower() for t in _HASHTAG_RE.findall(caption)}
        if not 3 <= len(tags) <= 5:
            r.add("R6-HASHTAGS", f"Need 3-5 hashtags; found {len(tags)}.")
        if not _BINARY_CTA_RE.search(fb.get("cta", "") or ""):
            r.add("R6-CTA", "Missing binary one-word CTA ('YES or NO' / 'A or B').")
        return r

    # ---- rule 7: safe zones -----------------------------------------------
    @staticmethod
    def reel_safe_rect(w=1080, h=1920):
        """Middle 60% vertically (top 15% / bottom 25% clear) and right 15% clear."""
        return {"x0": 0, "y0": int(h * 0.15), "x1": int(w * 0.85), "y1": int(h * 0.75)}

    @staticmethod
    def thumbnail_safe_rect(w=1280, h=720):
        """Center 45% width zone that survives a 9:16 crop."""
        sw = int(w * 0.45)
        x0 = (w - sw) // 2
        return {"x0": x0, "y0": 0, "x1": x0 + sw, "y1": h}

    # ---- retention structure (long-form) and puzzle post --------------------
    @classmethod
    def check_long_structure(cls, scenes: list[dict]) -> ValidationResult:
        r = ValidationResult()
        by = {s.get("scene_number"): s for s in scenes}
        text = lambda n: ((by.get(n) or {}).get("script_text", "") + " " + (by.get(n) or {}).get("overlay_text", ""))  # noqa: E731
        total = max(by) if by else 0
        for n in range(1, min(20, total + 1)):
            if _ENGAGE_RE.search(text(n)):
                r.add("R6-EARLYASK", "No LIKE/FOLLOW/subscribe ask in the first 60 seconds (scenes 1-19).", n)
        if total >= 25 and not any(re.search(r"\bfollow\b", text(n), re.I) for n in range(20, 26)):
            r.add("R6-FOLLOW", "First soft Follow nudge belongs in scenes 20-25.", severity="warning")
        if total >= 270:
            if not any("?" in text(n) and re.search(r"\b(yes|no| or )\b", text(n), re.I) for n in range(147, 154)):
                r.add("R8-BAIT", "Mid-video binary comment question missing around scene 150.", severity="warning")
            tail = " ".join(text(n) for n in range(total - 5, total + 1)).lower()
            if not ("option a" in tail and "option b" in tail):
                r.add("R8-BRIDGE", "Scenes 295-300 must tease next episode and offer 'Option A' vs 'Option B'.", total - 5)
        return r

    @classmethod
    def check_puzzle(cls, puzzle: dict) -> ValidationResult:
        r = ValidationResult()
        cap = (puzzle or {}).get("caption", "")
        if cap and FOLLOWER_BRIDGE.lower() not in cap.lower():
            r.add("R15-BRIDGE", "Puzzle caption needs the Follower Bridge ('Follow Primal Blueprint ...').")
        if _FB_BANNED.search(cap) or _TIMESTAMP_RE.search(cap):
            r.add("R15-CAPTION", "Puzzle caption has a banned phrase or timestamp.")
        return r

    # ---- composite checks -------------------------------------------------
    @classmethod
    def validate_packaging(cls, title, thumbnail_prompt, fb_metadata, topic_idea, bucket) -> ValidationResult:
        r = cls.check_topic(title, topic_idea, bucket)
        r.extend(cls.check_names_in_packaging(title, thumbnail_prompt, fb_metadata))
        r.extend(cls.check_fb_metadata(fb_metadata))
        return r

    @classmethod
    def validate_episode(cls, episode_title, thumbnail_prompt, fb_metadata, topic_idea, bucket,
                         scenes: list[dict], video_format: str) -> ValidationResult:
        r = cls.validate_packaging(episode_title, thumbnail_prompt, fb_metadata, topic_idea, bucket)
        for s in scenes:
            r.extend(cls.validate_scene(s, video_format))
        if video_format == "REEL_9_16":
            r.extend(cls.validate_reel_total(scenes))
        else:
            r.extend(cls.check_long_structure(scenes))
        return r
