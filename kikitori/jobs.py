"""Background queue: make study tracks one episode at a time, with progress for the UI.

The queue is saved in data/queue.json so it survives a server restart (a job that was
running restarts from its cached stages).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "data" / "queue.json"
LOGS = ROOT / "logs"
LMS = shutil.which("lms") or str(Path.home() / ".lmstudio" / "bin" / "lms")

# pipeline log line -> (stage label, progress when it starts)
STAGES = [
    ("extracting Japanese audio", "Preparing audio", 3),
    ("separating voices", "Separating voices", 6),
    ("transcribing", "Transcribing", 14),
    ("fixing mishearings", "Fixing mishearings", 30),
    ("retrying transcription fixes", "Fixing mishearings", 30),
    ("re-checking cached corrections", "Checking fixes", 70),
    ("building lines", "Looking up words", 78),
    ("finding opening/ending songs", "Finding songs", 80),
    ("timing words", "Timing words", 82),
    ("identifying speakers", "Finding speakers", 92),
    ("remuxing video", "Preparing video", 96),
]


class Queue:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs: list[dict] = []
        self.proc: subprocess.Popen | None = None
        self.loaded_llm = False
        if QUEUE.exists():
            try:
                self.jobs = json.load(open(QUEUE))
            except Exception:
                self.jobs = []
        for j in self.jobs:
            if j["status"] == "running":
                j["status"] = "queued"
        self.wake = threading.Event()
        threading.Thread(target=self._worker, daemon=True).start()
        self.wake.set()

    # ---------------------------------------------------------------- api
    def snapshot(self):
        with self.lock:
            return [dict(j) for j in self.jobs]

    def add(self, path: str, title: str, item_id: str | None = None, show: str | None = None):
        with self.lock:
            for j in self.jobs:
                if j["path"] == path and j["status"] in ("queued", "running"):
                    return j
            j = {"id": uuid.uuid4().hex[:10], "path": path, "title": title, "show": show, "item_id": item_id,
                 "status": "queued", "stage": "Waiting", "progress": 0, "added": time.time(), "error": None}
            self.jobs.append(j)
            self._save()
        self.wake.set()
        return j

    def remove(self, job_id: str):
        with self.lock:
            j = next((j for j in self.jobs if j["id"] == job_id), None)
            if not j:
                return False
            if j["status"] == "running" and self.proc:
                self.proc.terminate()
                j["status"] = "cancelled"
            self.jobs = [x for x in self.jobs if x["id"] != job_id]
            self._save()
        return True

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["status"] in ("queued", "running")]
            self._save()

    def status_for(self, path: str):
        with self.lock:
            for j in reversed(self.jobs):
                if j["path"] == path:
                    return dict(j)
        return None

    # ---------------------------------------------------------------- worker
    def _save(self):
        QUEUE.parent.mkdir(parents=True, exist_ok=True)
        QUEUE.write_text(json.dumps(self.jobs, indent=1))

    def _next(self):
        with self.lock:
            return next((j for j in self.jobs if j["status"] == "queued"), None)

    def _worker(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            while (job := self._next()):
                self._run(job)
            self._unload_llm()

    def _run(self, job):
        with self.lock:
            job.update(status="running", stage="Starting", progress=1, started=time.time())
            self._save()
        self._load_llm()
        cmd = [sys.executable, "-u", "-m", "kikitori.pipeline", job["path"]]
        if job.get("item_id"):
            cmd += ["--jellyfin-id", job["item_id"]]
        LOGS.mkdir(parents=True, exist_ok=True)  # not in git: a fresh clone doesn't have it yet
        log = open(LOGS / "queue.log", "a")
        log.write(f"\n=== {time.ctime()} {job['path']}\n")
        try:
            self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            tail = []
            for line in self.proc.stdout:
                log.write(line)
                tail = (tail + [line.strip()])[-15:]
                low = line.lower()
                for key, label, pct in STAGES:
                    if key.lower() in low:
                        with self.lock:
                            job.update(stage=label, progress=pct)
            rc = self.proc.wait()
            with self.lock:
                if job["status"] == "cancelled":
                    return
                if rc == 0:
                    job.update(status="done", stage="Ready", progress=100, finished=time.time())
                else:
                    err = next((t for t in reversed(tail) if "Error" in t or "error" in t), tail[-1] if tail else "")
                    job.update(status="failed", stage="Failed", error=err[:300])
                self._save()
        except Exception as e:
            with self.lock:
                job.update(status="failed", stage="Failed", error=str(e)[:300])
                self._save()
        finally:
            self.proc = None
            log.close()

    # ---------------------------------------------------------------- local LLM (fix step)
    def _llm_ready(self):
        try:
            with urllib.request.urlopen("http://localhost:1234/v1/models", timeout=2) as r:
                return any(m["id"] == "qwen" for m in json.load(r)["data"])
        except Exception:
            return False

    def _load_llm(self):
        if self._llm_ready() or not Path(LMS).exists():
            return
        subprocess.run([LMS, "server", "start"], capture_output=True)
        r = subprocess.run([LMS, "load", "qwen3.6-35b-a3b-mlx", "--identifier", "qwen", "--context-length", "32768",
                            "--parallel", "4", "-y"], capture_output=True)
        self.loaded_llm = r.returncode == 0

    def _unload_llm(self):
        if self.loaded_llm:
            subprocess.run([LMS, "unload", "qwen"], capture_output=True)
            self.loaded_llm = False
