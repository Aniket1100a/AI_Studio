"""Minimal Django settings. Django is used only as ORM + migrations; the UI is Streamlit."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent
load_dotenv(ROOT_DIR / ".env")
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-not-secret")
DEBUG = True
ALLOWED_HOSTS = ["*"]
INSTALLED_APPS = ["django.contrib.contenttypes", "factory"]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        "OPTIONS": {"timeout": 30},  # worker threads write while Streamlit reads
    }
}
# Switch to PostgreSQL later by replacing DATABASES; nothing else changes.
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = os.getenv("TIME_ZONE", "Asia/Kolkata")
MEDIA_ROOT = Path(os.getenv("PB_MEDIA_ROOT", ROOT_DIR / "media"))
MEDIA_URL = "/media/"
ASSETS_DIR = BASE_DIR / "assets"
COMFY_WORKFLOW = BASE_DIR / "comfy_workflows" / "sdxl_lightning_pb.json"
