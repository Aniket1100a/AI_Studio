# Primal Blueprint Content Factory (Streamlit edition)

Django is used only as the ORM + migrations. The UI is Streamlit; there is no React, DRF, Celery or Redis.
Long jobs (script, media, render, upload) run in background threads inside the Streamlit process.

## Run (Windows, from `backend/`)
```
pip install -r requirements.txt
copy ..\.env.example ..\.env     # then fill GEMINI_API_KEY etc.
streamlit run app.py
```
The first launch creates `db.sqlite3` and seeds the 5 locked characters. Keep the terminal open while jobs run.

## Pages
Dashboard (env checks) -> New Episode (auto-pitch, script job) -> Script Review (edit, live QC, approve)
-> Storyboard QA (grid, per-scene regenerate image/voice) -> Render (h264_nvenc) -> Publish (safe-zone preview, caption validator, schedule).

## Assets (optional)
`assets/logo.png` watermark, `assets/sfx/<sfx_tag>.mp3`, `assets/bgm/<bgm_mood>.mp3` (or `default.mp3`).

## Tests
`python -m pytest factory/tests` (validators) and `python scripts/e2e_smoke.py` (no GPU/network: placeholder images,
tone voice, CPU render of a 10-beat Reel).

## Verified vs not
Verified in a sandbox: validators (12 tests), DB migrations, all Streamlit pages load, script orchestration with a mocked Gemini,
10-beat Reel and short 16:9 renders (logo, SFX, BGM ducking, captions).
NOT verified (need your machine/accounts): live Gemini calls, ComfyUI (workflow node titles must stay
CHECKPOINT/LORA/POSITIVE/NEGATIVE/LATENT/SAMPLER), NVENC, edge-tts voice, Gemini image fallback, every Facebook Graph call.
