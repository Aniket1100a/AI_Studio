# Primal Blueprint Content Factory: build guide

## 1. What the app does now
Form (topic, bucket, format, scenes) -> script + packaging (Gemini or Ollama) -> automatic QC against your 20 rules
-> voice (edge-tts) + images (ComfyUI / Gemini / placeholder) -> FFmpeg render -> review -> Facebook publish.
Autopilot (checkbox on New Episode) chains everything up to READY and stops there. Publishing is one manual click.

## 2. Pipeline and where each of your rules lives
| Stage | Code | Your rules enforced |
|---|---|---|
| Topic + repetition | gemini_service.pitch_ideas, RuleValidator.find_repetitions/check_topic | 2, 3, 4 |
| Packaging + story bible | build_packaging, validate_packaging | 5, 7, 15, 17 |
| Scenes (chunks of 40 Gemini / 20 Ollama) | run_full_script, validate_scene, per-scene retry | 5, 8, 10, 12, 16 |
| Long-form structure | RuleValidator.check_long_structure | 6 (no ask before scene 20, nudge 20-25), 8 (bait ~150, Option A/B in 295-300) |
| Reel total + pacing | validate_reel_total, _fix_reel_total | 13 (110-118 words, no trailers) |
| 3 Reels per episode | spin_off_reels (button on Script Review) | 13, batch 5 |
| Puzzle post | puzzle_post_data + check_puzzle | 15 (Follower Bridge) |
| Voice | tts_service (edge-tts word timestamps) | 10 |
| Images | media_pipeline.build_prompt + comfy_service | 11, 12 (cast looks injected from the DB, never from the LLM) |
| Overlays/captions/safe zones | video_renderer | 6, 14 (text drawn by FFmpeg, so no AI typos) |
| Publish | facebook_service, Publish page | 16, 17 |

Not automated (by design): "visual/angle shift every ~30 scenes", twist reminders, and micro-pause pacing are
requested from the LLM in the prompt but not machine-verified. Review them on Script Review.

## 3. Locked characters
`assets/reference/character_sheet.jpeg` and `expression_sheet.jpeg` are your sheets. `seed_assets` crops each
character into `media/characters/<name>.png` and stores it as `reference_image`. The 11 expression prompts now
mirror your expression sheet (red face + steam for angry, blue tint for freezing, question mark for confused...).
Consistency options, best first:
1. **ComfyUI + a LoRA trained on your cast** (what the spec asks for). Needs ~25-40 varied images per character.
   Bootstrap the dataset by generating with Gemini image + the reference crops, keep the best, then train SDXL LoRA
   (kohya_ss or ai-toolkit). SDXL LoRA training on 6 GB VRAM is tight; use low-VRAM settings or train on free Colab/Kaggle.
2. **Gemini image backend with reference crops** (already wired: crops are sent with every scene). No training, but
   free-tier image quota is small, so 300 frames per episode will not fit in one day. Good for thumbnails and spot fixes.
3. **ComfyUI + IP-Adapter** using the crops, as a stopgap until the LoRA exists. Add the nodes to the workflow yourself.
Until a LoRA exists set `PB_LORA=` (empty) so the base model is used with the text descriptions.

## 4. Free-tier plan and hardware limits (RTX 4050, 6 GB)
* **Run Ollama and ComfyUI one after the other, never together.** The app sets `keep_alive: 0` so Ollama frees VRAM
  after each call. Script first, then images.
* Gemini free tier: a 300-scene episode needs roughly 15-25 calls, well inside daily limits; the 6.5 s spacing
  respects the per-minute cap. Check current limits in AI Studio; they change.
* Ollama (`LLM_PROVIDER=ollama`): start with `qwen2.5:7b-instruct` (4-bit fits 6 GB). Expect worse rule-following
  than Gemini, so more retries and more QC_FAILED episodes; chunk size drops to 20. Use Gemini for scripts and keep
  Ollama as the offline fallback.
* Rough throughput (my estimates, measure yours): SDXL Lightning 4-step at ~1344x768 on a 4050 is a few seconds
  per frame, so a 300-scene episode is tens of minutes; TTS is network-bound; NVENC clip renders are fast.
  Run it overnight; resume is built in (only missing media is redone).

## 5. Facebook (Phase 4) checklist
1. Create a Meta app, add the Page, create a System User, generate a token with `pages_manage_posts` and
   `pages_read_engagement` (Reels and video publishing may need app review/advanced access: check Meta's docs).
2. Put `FB_PAGE_ID` and `FB_SYSTEM_USER_ACCESS_TOKEN` in `.env`.
3. Test on a throwaway Page with a scheduled post first. Scheduling must be 10 minutes to 30 days ahead.
4. The Graph API version is `FB_GRAPH_VERSION` (default v21.0); bump it if Meta retires it.
Everything in `facebook_service.py` is unverified against the live API.

## 6. Suggested next steps
1. Run `scripts/e2e_smoke.py`, then one Reel with `placeholder` images to check your machine.
2. Add `assets/logo.png` (your flame logo from the sample video), a heavy display font via `PB_FONT`, and a few
   royalty-free SFX/BGM files named after the tags the script uses (`assets/sfx/<tag>.mp3`, `assets/bgm/<mood>.mp3`).
3. Generate a Reel with Gemini images + reference crops; judge character fidelity.
4. Build the LoRA dataset from the best outputs, train, set `PB_LORA`.
5. Verify Graph API on a test Page, then consider adding auto-publish to Autopilot.
6. Content QA: the sample Reel text is placeholder only. Fact-check claims before publishing.
