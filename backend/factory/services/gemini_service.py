"""Gemini batch scripting service (Phase 1).

Flow:  A) story bible + packaging  ->  B) scenes in chunks of 25-50  ->  C) validate + per-scene retry.
Every call uses a strict JSON response schema (pydantic) so output is machine-checkable.
"""
from __future__ import annotations

import logging
import os
import time

import requests

from django.db import transaction
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from ..constants import BUCKETS, CAST, EXPRESSIONS, MOTION_CUES, STYLE_LOCK
from ..models import Episode, Scene
from .validators import RuleValidator, sanitize_tts

log = logging.getLogger(__name__)

PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()  # "gemini" (free API) or "ollama" (fully local)
MAX_SCENE_RETRIES = 3
MAX_PACKAGING_RETRIES = 3


# ----------------------------------------------------------------------------- schemas


class Bible(BaseModel):
    protagonist: str
    personal_stakes: str
    survival_hacks: list[str] = Field(description="4-6 concrete survival hacks, in story order")
    climax_twist: str
    next_episode_votes: list[str] = Field(description="2-3 options for the audience to vote on next")


class FBMeta(BaseModel):
    clean_title: str
    body: str = Field(description="2-3 tension-building sentences. No keyword lists.")
    cta: str = Field(description="One-word binary CTA, e.g. 'Comment YES or NO: ...'")
    hashtags: list[str] = Field(description="3-5 hashtags, each starting with #")


class YTMeta(BaseModel):
    description: str
    tags: list[str]


class PuzzlePost(BaseModel):
    image_prompt: str = Field(description="4:5 '92% miss this' visual puzzle prompt, no text inside the image")
    caption: str = Field(description="Follower-bridge caption pointing to the next Reel/episode")


class Packaging(BaseModel):
    title: str
    thumbnail_prompt: str
    story_bible: Bible
    fb_metadata: FBMeta
    yt_metadata: YTMeta
    puzzle_post_data: PuzzlePost


class SceneOut(BaseModel):
    scene_number: int
    script_text: str
    image_prompt: str
    characters_present: list[str]
    expression_tag: str = Field(description="One of the locked expression tags")
    overlay_text: str = Field(description="UPPERCASE callout up to 24 chars, or empty string")
    motion_cue: str = Field(description="ZOOM_IN, ZOOM_OUT, PAN_LEFT, PAN_RIGHT or STATIC")
    sfx_tag: str
    bgm_mood: str


class SceneBatch(BaseModel):
    scenes: list[SceneOut]


class PitchIdea(BaseModel):
    title: str
    hook: str
    bucket: str


class Pitch(BaseModel):
    ideas: list[PitchIdea]


class ReelIdea(BaseModel):
    topic_idea: str = Field(description="One shocking concrete hack, framed as a self-contained problem to payoff")


class ReelPlan(BaseModel):
    reels: list[ReelIdea]


# ----------------------------------------------------------------------------- prompts

SYSTEM_RULES = f"""You write scripts for the Facebook brand "Primal Blueprint": 2D prehistoric survival
explainers. Visual style (locked): {STYLE_LOCK}.

Locked cast (use ONLY these, by name, in characters_present): {", ".join(CAST)}.
Allowed expression_tag values: {", ".join(EXPRESSIONS)}.
Allowed motion_cue values: {", ".join(MOTION_CUES)}.
Allowed topic buckets: {"; ".join(f"{k}={v}" for k, v in BUCKETS.items())}.

Hard rules:
- Topics are visceral, relatable daily-life problems (body, hygiene, dating, privacy, logistics, predators,
  DNA glitches). NEVER abstract diplomacy, preachy morals, archaeology news, or textbook paradoxes.
- CRITICAL: Do NOT use the cast names in the title, thumbnail prompt, Facebook metadata, or yt_metadata. In scenes 1-5, do NOT use cast names in `script_text`, `overlay_text`, or `image_prompt` (use generic descriptions like "he" or "she" instead). However, the `characters_present` list MUST ONLY contain exact names from the Locked cast list (KAEL, LYRA, TOR, OREN, KAYA), do NOT invent generic characters like "A CAVEMAN" for this field!
- script_text is spoken aloud: plain words only, no em-dashes, no brackets/parentheses/braces, write numbers as words.
- image_prompt describes ONE clean square-composition scene. It must contain ZERO text, letters, signs, captions or labels.
  Describe characters by action and expression only; the cast looks are injected by the pipeline.
- overlay_text is a short UPPERCASE callout (max 30 chars) or an empty string.
- Audience: US/Canada men aged 25-54 scrolling on mute. Hook with a universal, gross or dangerous human problem in
  the first 3 seconds. Personal stakes beat textbook lists. 90% of settings are ancient nature and caves.
- Puzzle post caption must include the Follower Bridge: "Follow Primal Blueprint for tomorrow's survival test!".
- Never put timestamps like 04:15 anywhere; point to a visual detail instead.
- Facebook metadata: no 'adult', 'not for kids', 'SEO Keywords', or comma keyword lists; 3-5 hashtags; a one-word
  binary CTA such as 'Comment YES or NO'. Do not add any disclaimer line; the pipeline adds it.
"""


def _format_rules(ep: Episode) -> str:
    if ep.is_reel:
        return (
            "FORMAT: standalone 9:16 Reel, exactly 10 beats of 5 seconds. Each beat script_text is 8-16 words; the whole "
            "reel totals 90-140 words. Structure: beats 1-3 PROBLEM, 4-7 SCIENCE, 8-10 PAYOFF. It must be complete on "
            "its own, never tease 'watch the full video' or 'link in comments'."
        )
    return (
        f"FORMAT: long-form 16:9 episode of {ep.target_scene_count} scenes. Each scene script_text is 5-15 spoken words "
        "(about 3 seconds). Retention laws: scene 1 is an instant visual shock with a 2-4 word overlay; scenes 2-4 escalate the "
        "stakes; scenes 5-10 tease the 4-6 hacks; NO like/follow ask before scene 20, first soft Follow nudge in scenes 20-25; "
        "a visual/angle shift about every 30 scenes; a twist reminder about every 40 scenes; a calm breathing scene after every "
        "3-4 tense ones; a spoken binary YES or NO question near scene 150; the biggest twist in the final 3 minutes; "
        "scenes 295-300 (the last six) tease next week's episode and offer 'Option A' versus 'Option B' to vote on."
    )


# ----------------------------------------------------------------------------- service


class GeminiError(RuntimeError):
    pass


class GeminiScriptService:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.provider = os.getenv("LLM_PROVIDER", "gemini").lower()
        if self.provider == "ollama":
            self.client, self.model = None, os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
            log.info(f"Initialized GeminiScriptService with Ollama backend, model: {self.model}")
        else:
            key = api_key or os.getenv("GEMINI_API_KEY")
            if not key:
                raise GeminiError("GEMINI_API_KEY is not set (or set LLM_PROVIDER=ollama).")
            self.client = genai.Client(api_key=key)
            self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
            log.info(f"Initialized GeminiScriptService with Gemini API, model: {self.model}")
        self._last_call = 0.0

    # -- low level ----------------------------------------------------------
    def _throttle(self):
        wait = float(os.getenv("GEMINI_MIN_INTERVAL", "0" if self.provider == "ollama" else "6.5")) - (time.monotonic() - self._last_call)
        if wait > 0:
            log.debug(f"Throttling for {wait:.2f}s")
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _call(self, prompt: str, schema: type[BaseModel], temperature=0.9, retries=4):
        last_err = None
        for attempt in range(retries):
            self._throttle()
            try:
                log.info(f"Making LLM request. Provider: {self.provider}, Attempt: {attempt+1}/{retries}")
                start_time = time.time()
                if self.provider == "ollama":
                    ollama_url = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
                    log.debug(f"Calling Ollama at {ollama_url}")
                    r = requests.post(f"{ollama_url}/api/chat", timeout=900, json={
                        "model": self.model, "stream": False, "keep_alive": 0,  # free the 6GB GPU for ComfyUI afterwards
                        "format": schema.model_json_schema(),
                        "options": {"temperature": temperature, "num_ctx": 8192},
                        "messages": [{"role": "system", "content": SYSTEM_RULES}, {"role": "user", "content": prompt}]})
                    r.raise_for_status()
                    elapsed = time.time() - start_time
                    log.info(f"Ollama call successful ({elapsed:.2f}s)")
                    return schema.model_validate_json(r.json()["message"]["content"])

                log.debug("Calling Gemini API")
                resp = self.client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_RULES,
                        response_mime_type="application/json",
                        response_schema=schema,
                        temperature=temperature,
                    ),
                )
                elapsed = time.time() - start_time
                log.info(f"Gemini API call successful ({elapsed:.2f}s)")
                return schema.model_validate_json(resp.text)
            except Exception as e:  # rate limit, 5xx, malformed JSON
                elapsed = time.time() - start_time
                last_err = e
                backoff = min(60, 3 * 2**attempt)
                log.warning(f"LLM call failed after {elapsed:.2f}s ({e}); retry in {backoff}s")
                time.sleep(backoff)
        raise GeminiError(f"Gemini failed after {retries} attempts: {last_err}")

    @staticmethod
    def _existing(ep=None):
        """Episodes to check repetition against. A Reel never counts its own parent or sibling Reels as repeats."""
        qs = Episode.objects.exclude(title="")
        if ep is not None:
            qs = qs.exclude(pk=ep.pk)
            if ep.parent_id:
                qs = qs.exclude(pk=ep.parent_id).exclude(parent_id=ep.parent_id)
        return [(e.topic_number, e.title, e.topic_idea) for e in qs]

    # -- auto-pitch ---------------------------------------------------------
    def pitch_ideas(self, bucket: str, n=3) -> list[PitchIdea]:
        existing = self._existing()
        titles = "\n".join(f"#{num} {t}" for num, t, _ in existing) or "(none yet)"
        prompt = (
            f"Pitch {n} NEW episode ideas for bucket {bucket} ({BUCKETS[bucket]}). Each needs a curiosity-driven title and a "
            f"one-sentence hook. They must not overlap any of these existing episodes:\n{titles}"
        )
        for _ in range(3):
            ideas = self._call(prompt, Pitch).ideas
            good = [
                i for i in ideas
                if RuleValidator.check_topic(i.title, i.hook, bucket).ok
                and not RuleValidator.find_repetitions(i.title, i.hook, existing)
            ]
            if good:
                return good[:n]
        raise GeminiError("Could not produce non-repeating, rule-compliant pitches.")

    # -- step A: bible + packaging -----------------------------------------
    def build_packaging(self, ep: Episode) -> Packaging:
        existing = self._existing(ep)
        titles = "\n".join(f"#{num} {t}: {idea[:80]}" for num, t, idea in existing) or "(none yet)"
        feedback = ""
        for attempt in range(MAX_PACKAGING_RETRIES):
            prompt = (
                f"Episode #{ep.topic_number}. Bucket {ep.bucket} ({BUCKETS[ep.bucket]}). Topic idea: {ep.topic_idea}\n"
                f"{_format_rules(ep)}\n\n"
                f"Existing episodes (do NOT repeat or closely overlap):\n{titles}\n\n"
                "Produce: title, thumbnail_prompt (center-weighted composition, one clear emotional subject, no text), "
                "story_bible (protagonist, personal_stakes, 4-6 survival_hacks, climax_twist, 2-3 next_episode_votes), "
                "fb_metadata, yt_metadata and puzzle_post_data."
                + feedback
            )
            pkg = self._call(prompt, Packaging)
            res = RuleValidator.validate_packaging(
                pkg.title, pkg.thumbnail_prompt, pkg.fb_metadata.model_dump(), ep.topic_idea, ep.bucket
            )
            res.extend(RuleValidator.check_puzzle(pkg.puzzle_post_data.model_dump()))
            alerts = RuleValidator.find_repetitions(pkg.title, ep.topic_idea, existing)
            for a in alerts:
                res.add("R1-REPEAT", a)
            if res.ok:
                return pkg
            feedback = "\n\nYour previous attempt FAILED QC. Fix all of these:\n- " + "\n- ".join(res.messages())
            ep.qc_report = [v.as_dict() for v in res.violations]
            ep.save(update_fields=["qc_report"])
        raise GeminiError("Packaging failed QC after retries: " + "; ".join(res.messages()))

    # -- step B/C: scenes ---------------------------------------------------
    def _batch_prompt(self, ep: Episode, start: int, end: int, recent: list[dict], extra="") -> str:
        recent_txt = "\n".join(f"{s['scene_number']}: {s['script_text']}" for s in recent) or "(this is the opening)"
        return (
            f"{_format_rules(ep)}\n\nTitle: {ep.title}\nStory bible: {ep.story_bible}\n\n"
            f"Write scenes {start} to {end} of {ep.target_scene_count} (inclusive, scene_number must match). "
            f"Previous scenes for continuity:\n{recent_txt}\n{extra}"
        )

    @staticmethod
    def _clean(s: SceneOut) -> dict:
        d = s.model_dump()
        d["script_text"] = sanitize_tts(d["script_text"])
        d["characters_present"] = [c.upper() for c in d["characters_present"]]
        d["overlay_text"] = d["overlay_text"].strip().upper()
        d["expression_tag"] = d["expression_tag"].strip().upper()
        d["motion_cue"] = d["motion_cue"].strip().upper()
        return d

    def _retry_scene(self, ep: Episode, bad: dict, problems: list[str], neighbors: list[dict]) -> dict:
        n = bad["scene_number"]
        prompt = self._batch_prompt(
            ep, n, n, neighbors,
            extra=f"\nRewrite ONLY scene {n}. Return exactly one scene. The previous version failed QC:\n- "
            + "\n- ".join(problems) + f"\nPrevious text: {bad['script_text']}",
        )
        return self._clean(self._call(prompt, SceneBatch).scenes[0])

    def _generate_range(self, ep: Episode, start: int, end: int, recent: list[dict]) -> list[dict]:
        raw = self._call(self._batch_prompt(ep, start, end, recent), SceneBatch).scenes
        by_num = {s.scene_number: self._clean(s) for s in raw}
        out = []
        for n in range(start, end + 1):
            scene = by_num.get(n) or {"scene_number": n, "script_text": "", "image_prompt": "",
                                      "characters_present": [], "expression_tag": "", "overlay_text": "",
                                      "motion_cue": "", "sfx_tag": "", "bgm_mood": ""}
            for _ in range(MAX_SCENE_RETRIES):
                res = RuleValidator.validate_scene(scene, ep.video_format)
                if res.ok:
                    break
                scene = self._retry_scene(ep, scene, res.messages(), (recent + out)[-3:])
                scene["scene_number"] = n
            else:
                res = RuleValidator.validate_scene(scene, ep.video_format)
            scene["_qc"] = [v.as_dict() for v in res.violations]
            out.append(scene)
        return out

    def _fix_reel_total(self, ep: Episode, scenes: list[dict]) -> list[dict]:
        for _ in range(MAX_SCENE_RETRIES):
            res = RuleValidator.validate_reel_total(scenes)
            if res.ok:
                return scenes
            from .validators import count_words
            total = sum(count_words(s["script_text"]) for s in scenes)
            want_longer = total < RuleValidator.REEL_TOTAL_WORDS[0]
            target = 12 if want_longer else 11
            beats = [s for s in scenes if count_words(s["script_text"]) == (11 if want_longer else 12)]
            need = (RuleValidator.REEL_TOTAL_WORDS[0] - total) if want_longer else (total - RuleValidator.REEL_TOTAL_WORDS[1])
            for s in beats[:max(need, 1)]:
                s.update(self._retry_scene(
                    ep, s, [f"Rewrite this beat to be exactly {target} spoken words, same meaning."],
                    [x for x in scenes if abs(x["scene_number"] - s["scene_number"]) == 1],
                ))
        return scenes

    # -- batch 5: three self-contained Reels from one long episode ------------
    def spin_off_reels(self, parent: Episode, n=3, progress=None) -> list[Episode]:
        hacks = (parent.story_bible or {}).get("survival_hacks", [])
        prompt = (
            f"Long episode: {parent.title}. Survival hacks: {hacks}. Pick the {n} most shocking, concrete hacks. For each, write "
            "a topic_idea for a 50-second standalone Reel that delivers Problem, Science mechanism, Shocking payoff by itself. "
            "Never a trailer for the long video."
        )
        plan = self._call(prompt, ReelPlan).reels[:n]
        made = []
        for i, idea in enumerate(plan, 1):
            reel = Episode(topic_idea=idea.topic_idea, bucket=parent.bucket, video_format=Episode.VideoFormat.REEL,
                           target_scene_count=10, parent=parent)
            reel.save()
            self.run_full_script(reel)
            made.append(reel)
            if progress:
                progress(i, len(plan), f"Reel {i}/{len(plan)} scripted")
        return made

    # -- orchestration ------------------------------------------------------
    def run_full_script(self, ep: Episode, progress=None) -> Episode:
        """Idempotent: re-running replaces packaging and scenes. progress(done, total) is optional."""
        ep.status = Episode.Status.SCRIPTING
        ep.save(update_fields=["status"])
        try:
            log.info("Generating packaging and story bible")
            if progress:
                progress(0, total=ep.target_scene_count, label="Writing title, metadata, and story bible...")
            pkg = self.build_packaging(ep)
            ep.title = pkg.title
            ep.thumbnail_prompt = pkg.thumbnail_prompt
            ep.story_bible = pkg.story_bible.model_dump()
            ep.fb_metadata = pkg.fb_metadata.model_dump()
            ep.yt_metadata = pkg.yt_metadata.model_dump()
            ep.puzzle_post_data = pkg.puzzle_post_data.model_dump()
            ep.save()

            all_scenes: list[dict] = []
            total = ep.target_scene_count
            size = total if ep.is_reel else int(os.getenv("GEMINI_SCENE_CHUNK", "5" if self.provider == "ollama" else "40"))
            log.info(f"Generating {total} scenes in chunks of {size}")
            for start in range(1, total + 1, size):
                end = min(start + size - 1, total)
                if progress:
                    pct = int(100 * len(all_scenes) / total)
                    progress(len(all_scenes), total, label=f"Writing scenes {start} to {end} [{pct}%]...")
                log.info(f"Generating scenes {start} to {end}")
                all_scenes += self._generate_range(ep, start, end, all_scenes[-3:])
                if progress:
                    pct = int(100 * len(all_scenes) / total)
                    progress(len(all_scenes), total, label=f"Completed {len(all_scenes)} of {total} scenes [{pct}%]")

            if ep.is_reel:
                all_scenes = self._fix_reel_total(ep, all_scenes)

            report = RuleValidator.validate_episode(
                ep.title, ep.thumbnail_prompt, ep.fb_metadata, ep.topic_idea, ep.bucket,
                [{k: v for k, v in s.items() if k != "_qc"} for s in all_scenes], ep.video_format,
            )
            with transaction.atomic():
                ep.scenes.all().delete()
                Scene.objects.bulk_create([
                    Scene(
                        episode=ep, scene_number=s["scene_number"], script_text=s["script_text"],
                        image_prompt=s["image_prompt"], characters_present=s["characters_present"],
                        expression_tag=s["expression_tag"] if s["expression_tag"] in EXPRESSIONS else "CONFUSED",
                        overlay_text=s["overlay_text"][:40],
                        motion_cue=s["motion_cue"] if s["motion_cue"] in MOTION_CUES else "ZOOM_IN",
                        sfx_tag=s["sfx_tag"][:40], bgm_mood=s["bgm_mood"][:40],
                    )
                    for s in all_scenes
                ])
            ep.qc_report = [v.as_dict() for v in report.violations]
            # Anything still failing after retries goes to a human, not silently through.
            ep.status = Episode.Status.SCRIPT_READY if report.ok else Episode.Status.QC_FAILED
            ep.save(update_fields=["qc_report", "status"])
        except Exception:
            ep.status = Episode.Status.QC_FAILED
            ep.save(update_fields=["status"])
            raise
        return ep
