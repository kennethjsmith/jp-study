"""Shared test setup.

Every test runs against throwaway folders: the settings in ~/.config/kikitori, the queue, progress,
study tracks, voice bank, songs, speaker colors and logs are all pointed at tmp_path, so the suite never
reads or changes your real data (tests/test_sandbox.py checks that nothing was missed). The dictionary is a tiny hand-written stand-in (tests/fixtures/jmdict-mini.json),
so the 110 MB JMdict download isn't needed, and nothing ever talks to LM Studio.

Markers (see pyproject.toml) keep the slow tests out of the default run:
  models    downloads/runs speech models (Whisper, demucs, MMS, ECAPA)
  gpu       needs an Apple Silicon GPU
  jellyfin  talks to the Jellyfin server you set up in the app
  ffmpeg    needs ffmpeg on PATH (skipped automatically when it isn't there)
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
JELLYFIN_CONFIG = Path.home() / ".config" / "kikitori" / "jellyfin.json"  # the real one, for -m jellyfin


def pytest_collection_modifyitems(config, items):
    apple_gpu = sys.platform == "darwin" and platform.machine() == "arm64"
    for item in items:
        if item.get_closest_marker("ffmpeg") and not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            item.add_marker(pytest.mark.skip(reason="ffmpeg isn't installed"))
        if item.get_closest_marker("gpu") and not apple_gpu:
            item.add_marker(pytest.mark.skip(reason="needs an Apple Silicon Mac"))
        if item.get_closest_marker("jellyfin") and not JELLYFIN_CONFIG.exists():
            item.add_marker(pytest.mark.skip(reason="Jellyfin isn't set up (Settings page in the app)"))


@pytest.fixture(scope="session", autouse=True)
def mini_dictionary(tmp_path_factory):
    """Point kikitori.nlp at the small test dictionary instead of the downloaded JMdict."""
    from kikitori import nlp
    d = tmp_path_factory.mktemp("jmdict")
    src = d / "jmdict-eng-test.json"
    shutil.copy(FIXTURES / "jmdict-mini.json", src)
    mp = pytest.MonkeyPatch()
    mp.setattr(nlp, "JMDICT_JSON", src)
    mp.setattr(nlp, "JMDICT_PKL", d / "jmdict_index.pkl")
    nlp.jmdict.cache_clear()
    yield
    mp.undo()
    nlp.jmdict.cache_clear()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Redirect every file the app writes into tmp_path, and keep LM Studio out of it."""
    from kikitori import correct, jellyfin, jobs, llm, pipeline, server, songs, speakers
    cfg = tmp_path / "home" / ".config" / "kikitori"
    monkeypatch.setattr(jellyfin, "CONFIG", cfg / "jellyfin.json")
    monkeypatch.setattr(jellyfin, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(pipeline, "CONFIG", cfg / "config.json")
    monkeypatch.setattr(llm, "CONFIG", cfg / "config.json")
    monkeypatch.setattr(pipeline, "WORK", tmp_path / "work")
    monkeypatch.setattr(pipeline, "LIBRARY", tmp_path / "library")
    monkeypatch.setattr(pipeline, "MEDIA", tmp_path / "videos")
    monkeypatch.setattr(server, "LIBRARY", tmp_path / "library")
    monkeypatch.setattr(server, "PROGRESS", tmp_path / "progress.json")
    monkeypatch.setattr(server, "IMG_CACHE", tmp_path / "cache" / "images")
    monkeypatch.setattr(server, "EVENT_LOG", tmp_path / "logs" / "server.log")
    monkeypatch.setattr(jobs, "QUEUE", tmp_path / "queue.json")
    monkeypatch.setattr(jobs, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(speakers, "VOICES", tmp_path / "voices")
    monkeypatch.setattr(speakers, "CHARS", tmp_path / "characters.json")
    monkeypatch.setattr(speakers, "MY_CHARS", tmp_path / "characters.local.json")
    monkeypatch.setattr(songs, "SONGS", tmp_path / "songs")
    monkeypatch.setattr(songs, "WORK", tmp_path / "work")
    monkeypatch.setattr(songs, "LIBRARY", tmp_path / "library")
    # never load, unload or ask a real local LLM from a test
    monkeypatch.setattr(llm, "LMS", str(tmp_path / "no-lms"))  # as if LM Studio weren't installed...
    monkeypatch.setattr(llm, "_models", lambda: [])             # ...and its server weren't running
    monkeypatch.setattr(jobs.Queue, "_load_llm", lambda self, log: None)
    monkeypatch.setattr(jobs.Queue, "_unload_llm", lambda self: None)

    def no_llm(*a, **k):
        raise AssertionError("a test tried to call LM Studio; stub correct._ask or songs._chat instead")
    monkeypatch.setattr(correct, "_ask", no_llm)
    monkeypatch.setattr(songs, "_chat", no_llm)
    jellyfin._client.cache_clear()
    server._study.update(stamp=None, items=[])
    yield tmp_path
    jellyfin._client.cache_clear()


# ------------------------------------------------------------------ helpers shared by several test files

def chars(text: str, start: float = 0.0, step: float = 0.1, p: float = 0.9) -> list[dict]:
    """Per-character timings like whisper_chars() produces: one character every `step` seconds."""
    return [{"ch": ch, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3), "p": p}
            for i, ch in enumerate(text)]


def write_study(library: Path, sid: str, video: Path | None = None, **extra) -> Path:
    """A minimal study track JSON like pipeline.process() writes."""
    library.mkdir(parents=True, exist_ok=True)
    doc = {"id": sid, "show": "Test Show", "title": "Pilot", "season": 1, "episode": 1, "jellyfin_id": None,
           "video": str(video or library / "missing.mp4"), "source": f"/media/{sid}.mkv", "generated": "2026-01-01 00:00",
           "lines": [{"start": 1.0, "end": 2.0, "text": "テスト", "words": []}], "english": [], "speakers": {}} | extra
    p = library / f"{sid}.json"
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return p


class LiveServer:
    """A real Kikitori HTTP server on a free port, for tests that go through HTTP."""

    def __init__(self, handler):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://localhost:{self.port}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def make_mkv(tmp_path):
    """Build a tiny MKV with ffmpeg: test-pattern video, sine-wave audio, optional subtitle tracks.

    subs: [(srt_text, language, title)]. dub: language of an extra audio track placed *before* the
    main one (so "the Japanese track" isn't simply the first). Returns the path.
    """
    def build(name="Test Show - S01E02 - Pilot.mkv", subs=(), audio_lang="jpn", seconds=3, dub=None):
        dst = tmp_path / "media" / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        inputs = ["-f", "lavfi", "-i", f"testsrc2=s=320x240:d={seconds}:r=10",
                  "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                  "-f", "lavfi", "-i", f"sine=frequency=220:duration={seconds}"]
        maps = ["-map", "0:v"] + (["-map", "2:a"] if dub else []) + ["-map", "1:a"]
        meta = []
        langs = ([dub] if dub else []) + [audio_lang]
        for i, lang in enumerate(langs):
            meta += [f"-metadata:s:a:{i}", f"language={lang}"]
        for i, (text, lang, title) in enumerate(subs):
            f = tmp_path / f"sub{i}.srt"
            f.write_text(text, encoding="utf-8")
            inputs += ["-i", str(f)]
            maps += ["-map", str(3 + i)]
            meta += [f"-metadata:s:s:{i}", f"language={lang}", f"-metadata:s:s:{i}", f"title={title}"]
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, *maps,
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "ass", *meta, str(dst)],
                       check=True)
        return dst
    return build


# ------------------------------------------------------------------ a fake Jellyfin server

JP = [{"Type": "Audio", "Language": "jpn"}]
EN = [{"Type": "Audio", "Language": "eng"}]


class FakeJellyfin:
    """Just enough of Jellyfin's API for Kikitori: users, libraries, items, episodes, images, played."""

    KEY = "test-api-key"

    def __init__(self):
        from http.server import BaseHTTPRequestHandler
        self.requests: list[tuple[str, str, dict]] = []
        self.played: list[str] = []
        ep = lambda i, n, played=False: {  # noqa: E731
            "Id": f"cc0{i}", "Type": "Episode", "Name": n, "IndexNumber": i, "ParentIndexNumber": 1,
            "SeasonId": "dd01", "SeasonName": "Season 1", "SeriesName": "Test Show", "MediaStreams": JP,
            "Path": f"/media/Test Show/Test Show - S01E0{i} - {n}.mkv", "UserData": {"Played": played}}
        self.items = {
            "aa01": {"Id": "aa01", "Type": "Series", "Name": "Test Show", "ProductionYear": 2020, "ChildCount": 2,
                     "DateCreated": "2026-01-01T00:00:00Z", "ImageTags": {"Primary": "0123456789"},
                     "UserData": {"Played": False}},
            "aa02": {"Id": "aa02", "Type": "Series", "Name": "Dubbed Show", "ChildCount": 1,
                     "DateCreated": "2026-01-01T00:00:00Z", "UserData": {}},
            "bb01": {"Id": "bb01", "Type": "Movie", "Name": "A Movie", "ProductionYear": 2004,
                     "Path": "/media/A Movie (2004).mkv", "MediaStreams": JP, "UserData": {}},
            "bb02": {"Id": "bb02", "Type": "Movie", "Name": "English Movie", "MediaStreams": EN, "UserData": {}},
            "cc01": ep(1, "Pilot", played=True), "cc02": ep(2, "Second"),
            "ee01": {"Id": "ee01", "Type": "Episode", "Name": "Dubbed", "MediaStreams": EN, "Path": "/media/d.mkv"},
        }
        self.episodes = {"aa01": ["cc01", "cc02"], "aa02": ["ee01"]}
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, obj, ctype="application/json", code=200):
                body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _route(self, method):
                import urllib.parse
                u = urllib.parse.urlparse(self.path)
                q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
                fake.requests.append((method, u.path, q))
                if f'Token="{fake.KEY}"' not in (self.headers.get("Authorization") or ""):
                    return self._send({"error": "unauthorized"}, code=401)
                p = u.path
                if p == "/System/Info":
                    return self._send({"ServerName": "Test Server", "Version": "10.11.0"})
                if p == "/Users":
                    return self._send([{"Name": "viewer", "Id": "u2", "Policy": {"IsAdministrator": False}},
                                       {"Name": "admin", "Id": "u1", "Policy": {"IsAdministrator": True}}])
                if p == "/UserViews":
                    return self._send({"Items": [{"Id": "v1", "Name": "Anime", "CollectionType": "tvshows"},
                                                 {"Id": "v2", "Name": "Films", "CollectionType": "movies"},
                                                 {"Id": "v3", "Name": "Music", "CollectionType": "music"}]})
                if p == "/Items":
                    if "Ids" in q:
                        ids = q["Ids"].split(",")
                    else:
                        kind = {"v1": "Series", "v2": "Movie"}.get(q.get("ParentId"))
                        ids = [i for i, it in fake.items.items() if it["Type"] == kind]
                    return self._send({"Items": [fake.items[i] for i in ids if i in fake.items]})
                if p.startswith("/Shows/") and p.endswith("/Episodes"):
                    eps = [fake.items[i] for i in fake.episodes.get(p.split("/")[2], [])]
                    return self._send({"Items": eps[:int(q.get("Limit", 99))]})
                if p.startswith("/Items/") and "/Images/" in p:
                    return self._send(b"\xff\xd8fake-jpeg", "image/jpeg")
                if p.startswith("/UserPlayedItems/") and method == "POST":
                    fake.played.append(p.rsplit("/", 1)[1])
                    return self._send({})
                return self._send({"error": "not found"}, code=404)

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True).start()

    def connect(self):
        """Save Kikitori settings pointing at this server, as the Settings page would."""
        from kikitori import jellyfin
        jellyfin.save_config({"url": self.url, "api_key": self.KEY, "user": ""})

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_jellyfin():
    fj = FakeJellyfin()
    yield fj
    fj.close()
