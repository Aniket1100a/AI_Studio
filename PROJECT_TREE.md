# Primal Blueprint Content Factory: project tree (Streamlit edition)

```
primal-blueprint/
├── .env.example
├── media/episodes/<id>/{images,audio,clips,work,final.mp4,thumbnail.png,puzzle.png}
└── backend/
    ├── app.py                         # streamlit run app.py
    ├── manage.py
    ├── requirements.txt
    ├── config/settings.py             # SQLite, MEDIA_ROOT, .env loading
    ├── comfy_workflows/sdxl_lightning_pb.json
    ├── assets/ (logo.png, fonts/, sfx/, bgm/)
    ├── streamlit_app/
    │   ├── ui.py                      # Django bootstrap, episode picker, job panel, env checks
    │   └── views/ dashboard, create, script_review, storyboard, render, publish
    ├── factory/
    │   ├── models.py  constants.py  serializers.py (optional, unused by Streamlit)
    │   ├── migrations/0001_initial.py
    │   ├── management/commands/seed_assets.py
    │   └── services/
    │       ├── validators.py          # RuleValidator
    │       ├── gemini_service.py      # story bible + chunked scenes + retries
    │       ├── tts_service.py         # edge-tts + word timestamps
    │       ├── comfy_service.py       # ComfyUI / Gemini image / placeholder backends
    │       ├── media_pipeline.py      # per-scene audio+image, regenerate, thumbnail, puzzle
    │       ├── video_renderer.py      # FFmpeg h264_nvenc, zoompan, ASS captions, ducking
    │       ├── facebook_service.py    # Graph API: long (resumable), Reels, photo
    │       └── jobs.py                # thread-based background jobs
    └── scripts/ reel_prototype.py, e2e_smoke.py
```
