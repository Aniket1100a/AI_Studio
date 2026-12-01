"""In-process background jobs for the Streamlit app (replaces Celery/Redis for single-user local use).

Streamlit reruns the script on every click, but imported modules persist, so JOBS survives reruns.
Work runs in daemon threads; the UI polls JOBS.get(key). If you close the Streamlit process, running jobs stop;
re-click the button and only the missing work is redone.
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass, field

from django.db import close_old_connections


@dataclass
class Job:
    key: str
    done: int = 0
    total: int = 1
    message: str = "Starting"
    state: str = "running"  # running | done | error
    error: str = ""
    started: float = field(default_factory=time.time)

    @property
    def fraction(self):
        return min(1.0, self.done / max(1, self.total))


class JobManager:
    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Job | None:
        return self._jobs.get(key)

    def running(self, key: str) -> bool:
        j = self._jobs.get(key)
        return bool(j and j.state == "running")

    def submit(self, key: str, fn, *args, **kwargs) -> Job:
        """fn(*args, progress=cb, **kwargs); cb(done, total, message)."""
        with self._lock:
            if self.running(key):
                return self._jobs[key]
            job = Job(key)
            self._jobs[key] = job

        def progress(done, total=None, label=""):
            job.done = done
            if total is not None:
                job.total = total
            if label:
                job.message = label

        def target():
            try:
                fn(*args, progress=progress, **kwargs)
                job.state, job.message = "done", "Finished"
            except Exception as e:  # noqa: BLE001
                job.state, job.error = "error", f"{e}\n{traceback.format_exc(limit=3)}"
            finally:
                close_old_connections()

        threading.Thread(target=target, daemon=True, name=f"job-{key}").start()
        return job

    def clear(self, key: str):
        self._jobs.pop(key, None)


JOBS = JobManager()
