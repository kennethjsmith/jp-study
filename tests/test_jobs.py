"""The processing queue (kikitori/jobs.py), with the pipeline subprocess replaced by a script of log lines."""
import json

import pytest

from kikitori import jobs


@pytest.fixture
def queue(monkeypatch):
    monkeypatch.setattr(jobs.Queue, "_worker", lambda self: None)   # run jobs by hand in these tests
    return jobs.Queue()


class FakeProc:
    """Stands in for the `python -m kikitori.pipeline` subprocess."""

    def __init__(self, lines, rc=0):
        self.stdout = iter(line + "\n" for line in lines)
        self.rc = rc

    def wait(self):
        return self.rc

    def terminate(self):
        pass


def fake_pipeline(monkeypatch, lines, rc=0):
    seen = {}

    def popen(cmd, **kw):
        seen["cmd"] = cmd
        return FakeProc(lines, rc)
    monkeypatch.setattr(jobs.subprocess, "Popen", popen)
    return seen


def test_add_is_saved_and_deduplicated(queue, isolated):
    a = queue.add("/media/ep1.mkv", "Ep 1", "cc01", "Show")
    again = queue.add("/media/ep1.mkv", "Ep 1")
    assert again["id"] == a["id"]
    assert [j["path"] for j in json.loads((isolated / "queue.json").read_text())] == ["/media/ep1.mkv"]


def test_remove_clear_and_status(queue):
    a, b = queue.add("/a.mkv", "A"), queue.add("/b.mkv", "B")
    assert queue.status_for("/b.mkv")["id"] == b["id"]
    assert queue.remove(a["id"]) and not queue.remove("nope")
    queue.jobs[0]["status"] = "done"
    queue.clear_finished()
    assert queue.snapshot() == []


def test_a_job_that_was_running_restarts_after_a_server_restart(isolated, monkeypatch):
    (isolated / "queue.json").write_text(json.dumps([{"id": "1", "path": "/a.mkv", "status": "running"},
                                                     {"id": "2", "path": "/b.mkv", "status": "done"}]))
    monkeypatch.setattr(jobs.Queue, "_worker", lambda self: None)
    assert [j["status"] for j in jobs.Queue().snapshot()] == ["queued", "done"]


def test_run_reports_stages_and_finishes(queue, monkeypatch, isolated):
    seen = fake_pipeline(monkeypatch, ["10:00:00 == show-s01e01", "10:00:01 extracting Japanese audio",
                                       "10:00:09 transcribing (whisper large-v3)", "10:01:00 done"])
    job = queue.add("/a.mkv", "A", item_id="cc01")
    queue._run(job)
    assert seen["cmd"][-4:] == ["kikitori.pipeline", "/a.mkv", "--jellyfin-id", "cc01"]
    assert (job["status"], job["stage"], job["progress"]) == ("done", "Ready", 100)
    log = (isolated / "logs" / "queue.log").read_text()   # logs/ didn't exist yet: it's created
    assert "transcribing" in log


def test_stage_labels_follow_the_pipeline_log(queue, monkeypatch):
    progress = []
    job = queue.add("/a.mkv", "A")
    lines = ["extracting Japanese audio", "separating voices from music (demucs)", "transcribing (whisper large-v3)",
             "fixing mishearings (local LLM)", "building lines and dictionary entries",
             "timing words against the audio (forced alignment)", "identifying speakers",
             "remuxing video for the browser (no re-encode)"]

    class Watching(FakeProc):
        def __init__(self):
            super().__init__(lines)
            src = self.stdout

            def watch():
                for line in src:
                    yield line
                    progress.append(job["progress"])
            self.stdout = watch()
    monkeypatch.setattr(jobs.subprocess, "Popen", lambda cmd, **kw: Watching())
    queue._run(job)
    assert progress == sorted(progress)              # the bar only moves forward
    assert progress[0] == 3 and progress[-1] == 96


def test_a_failed_run_keeps_the_error(queue, monkeypatch):
    fake_pipeline(monkeypatch, ["extracting Japanese audio", "Traceback (most recent call last):",
                                "FileNotFoundError: no such file", "something after"], rc=1)
    job = queue.add("/missing.mkv", "Missing")
    queue._run(job)
    assert job["status"] == "failed" and job["error"] == "FileNotFoundError: no such file"
