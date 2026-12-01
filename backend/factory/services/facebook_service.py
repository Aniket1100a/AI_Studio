"""Phase 4: Meta Graph API uploaders (Page videos, Reels, photos).

NOT tested against live Facebook: needs a Page, a System User token with pages_manage_posts and
pages_read_engagement, and an app in the right mode. Test with a scheduled post to a test Page first.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import requests

GRAPH = os.getenv("FB_GRAPH_VERSION", "v21.0")
BASE = f"https://graph.facebook.com/{GRAPH}"
VIDEO_BASE = f"https://graph-video.facebook.com/{GRAPH}"


class FacebookError(RuntimeError):
    pass


def _check(r: requests.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {}
    if not r.ok or "error" in data:
        raise FacebookError(f"Graph API {r.status_code}: {data.get('error', r.text[:400])}")
    return data


class FacebookPublisher:
    def __init__(self, page_id=None, token=None):
        self.page_id = page_id or os.getenv("FB_PAGE_ID")
        self.token = token or os.getenv("FB_SYSTEM_USER_ACCESS_TOKEN")
        if not self.page_id or not self.token:
            raise FacebookError("Set FB_PAGE_ID and FB_SYSTEM_USER_ACCESS_TOKEN in .env.")

    @staticmethod
    def _ts(when: datetime | None):
        return int(when.timestamp()) if when else None

    # -- long-form 16:9: resumable chunked upload ----------------------------
    def publish_long(self, video_path, title, description, thumbnail=None, schedule: datetime | None = None, progress=None):
        path = Path(video_path)
        size = path.stat().st_size
        url = f"{VIDEO_BASE}/{self.page_id}/videos"
        start = _check(requests.post(url, data={"upload_phase": "start", "file_size": size, "access_token": self.token}, timeout=60))
        session, video_id = start["upload_session_id"], start["video_id"]
        s, e = int(start["start_offset"]), int(start["end_offset"])
        with open(path, "rb") as f:
            while s < e:
                f.seek(s)
                chunk = f.read(e - s)
                res = _check(requests.post(
                    url, data={"upload_phase": "transfer", "upload_session_id": session, "start_offset": s, "access_token": self.token},
                    files={"video_file_chunk": ("chunk", chunk, "application/octet-stream")}, timeout=600))
                s, e = int(res["start_offset"]), int(res["end_offset"])
                if progress:
                    progress(min(s, size), size, "Uploading")
        data = {"upload_phase": "finish", "upload_session_id": session, "title": title, "description": description,
                "access_token": self.token}
        if schedule:
            data.update(published="false", scheduled_publish_time=self._ts(schedule))
        files = {"thumb": (Path(thumbnail).name, open(thumbnail, "rb"), "image/jpeg")} if thumbnail else None
        try:
            fin = _check(requests.post(url, data=data, files=files, timeout=300))
        finally:
            if files:
                files["thumb"][1].close()
        if not fin.get("success", True):
            raise FacebookError(f"Finish phase reported failure: {fin}")
        return video_id

    # -- Reels 9:16: start -> upload -> finish -------------------------------
    def publish_reel(self, video_path, description, title="", schedule: datetime | None = None):
        path = Path(video_path)
        size = path.stat().st_size
        url = f"{BASE}/{self.page_id}/video_reels"
        start = _check(requests.post(url, data={"upload_phase": "start", "access_token": self.token}, timeout=60))
        video_id, upload_url = start["video_id"], start["upload_url"]
        with open(path, "rb") as f:
            _check(requests.post(upload_url, data=f, timeout=900, headers={
                "Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)}))
        data = {"upload_phase": "finish", "video_id": video_id, "description": description, "title": title,
                "video_state": "SCHEDULED" if schedule else "PUBLISHED", "access_token": self.token}
        if schedule:
            data["scheduled_publish_time"] = self._ts(schedule)
        _check(requests.post(url, data=data, timeout=120))
        return video_id

    # -- 4:5 puzzle post ------------------------------------------------------
    def publish_photo(self, image_path, caption, schedule: datetime | None = None):
        data = {"caption": caption, "access_token": self.token}
        if schedule:
            data.update(published="false", scheduled_publish_time=self._ts(schedule))
        with open(image_path, "rb") as f:
            res = _check(requests.post(f"{BASE}/{self.page_id}/photos", data=data, files={"source": f}, timeout=120))
        return res.get("post_id") or res.get("id")
