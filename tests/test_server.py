"""The local web server (kikitori/server.py), over real HTTP on a free port."""
import http.client
import json

import pytest

from kikitori import jobs, server
from tests.conftest import LiveServer, write_study


@pytest.fixture
def queue(monkeypatch):
    monkeypatch.setattr(jobs.Queue, "_worker", lambda self: None)   # nothing gets processed
    q = jobs.Queue()
    monkeypatch.setattr(server, "QUEUE", q)
    return q


@pytest.fixture
def srv(queue):
    s = LiveServer(server.Handler)
    yield s
    s.close()


def call(srv, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    h = {"Host": f"localhost:{srv.port}"} | (headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    is_json = (r.headers.get("Content-Type") or "").startswith("application/json")
    return r.status, r.headers, json.loads(raw) if is_json else raw


# ------------------------------------------------------------------ only this app's own pages

def test_ping(srv):
    assert call(srv, "GET", "/api/ping")[::2] == (200, {"ok": True})


@pytest.mark.parametrize("headers, status", [
    ({}, 200),
    ({"Origin": "http://localhost:{port}"}, 200),
    ({"Host": "127.0.0.1:{port}"}, 200),
    ({"Host": "evil.example:{port}"}, 403),                 # DNS rebinding
    ({"Host": "localhost:1"}, 403),
    ({"Origin": "https://evil.example"}, 403),              # another website's request
])
def test_requests_from_other_sites_are_refused(srv, headers, status):
    headers = {k: v.format(port=srv.port) for k, v in headers.items()}
    assert call(srv, "GET", "/api/ping", headers=headers)[0] == status


def test_settings_cant_be_changed_from_another_site(srv, fake_jellyfin):
    st, _, _ = call(srv, "POST", "/api/settings", {"url": fake_jellyfin.url, "api_key": fake_jellyfin.KEY},
                    headers={"Origin": "https://evil.example"})
    assert st == 403
    assert not server.jellyfin.CONFIG.exists()


# ------------------------------------------------------------------ study tracks, video, progress

def test_episodes_lists_study_tracks(srv, isolated):
    video = isolated / "videos" / "ep.mp4"
    video.parent.mkdir()
    video.write_bytes(b"0123456789")
    write_study(isolated / "library", "test-show-s01e01", video)
    write_study(isolated / "library", "test-show-s01e02", episode=2)     # video drive not connected
    st, _, eps = call(srv, "GET", "/api/episodes")
    assert st == 200
    assert [(e["id"], e["available"], e["lines"]) for e in eps] == [
        ("test-show-s01e01", True, 1), ("test-show-s01e02", False, 1)]


def test_episode_json(srv, isolated):
    write_study(isolated / "library", "test-show-s01e01")
    st, _, doc = call(srv, "GET", "/api/episode/test-show-s01e01")
    assert st == 200 and doc["lines"][0]["text"] == "テスト"
    assert call(srv, "GET", "/api/episode/nope")[0] == 404


def test_video_supports_range_requests(srv, isolated):
    video = isolated / "ep.mp4"
    video.write_bytes(b"0123456789")
    write_study(isolated / "library", "ep", video)
    st, h, body = call(srv, "GET", "/video/ep")
    assert (st, body) == (200, b"0123456789")
    st, h, body = call(srv, "GET", "/video/ep", headers={"Range": "bytes=2-5"})
    assert (st, body, h["Content-Range"]) == (206, b"2345", "bytes 2-5/10")
    st, h, body = call(srv, "GET", "/video/ep", headers={"Range": "bytes=-3"})
    assert (st, body) == (206, b"789")
    video.unlink()
    assert call(srv, "GET", "/video/ep")[0] == 404


def test_progress_round_trip(srv):
    assert call(srv, "POST", "/api/progress/ep", {"t": 12.34, "d": 100})[0] == 200
    st, _, prog = call(srv, "GET", "/api/progress")
    assert prog["ep"]["t"] == 12.3 and prog["ep"]["d"] == 100.0


def test_app_routes_serve_the_page(srv):
    st, h, body = call(srv, "GET", "/shows")
    assert st == 200 and h["Content-Type"].startswith("text/html") and b"<title>Kikitori</title>" in body
    assert call(srv, "GET", "/api/nothing-here")[0] == 404


# ------------------------------------------------------------------ without Jellyfin

def test_library_without_jellyfin(srv):
    st, _, body = call(srv, "GET", "/api/library")
    assert (st, body) == (409, {"error": "jellyfin-not-configured"})


def test_settings_without_jellyfin(srv):
    assert call(srv, "GET", "/api/settings")[2] == {"url": "http://localhost:8096", "user": "", "has_key": False}
    st, _, body = call(srv, "POST", "/api/settings", {"url": "http://localhost:8096"})
    assert (st, body) == (400, {"error": "Paste an API key"})


def test_unreachable_jellyfin_is_reported(srv):
    st, _, body = call(srv, "POST", "/api/settings", {"url": "http://127.0.0.1:9", "api_key": "k"})
    assert st == 400 and body["error"].startswith("Couldn't connect")


# ------------------------------------------------------------------ with (fake) Jellyfin

def test_connecting_saves_the_settings(srv, fake_jellyfin):
    st, _, body = call(srv, "POST", "/api/settings", {"url": fake_jellyfin.url + "/", "api_key": " " + fake_jellyfin.KEY + " "})
    assert st == 200 and body["server"] == "Test Server"
    saved = server.jellyfin.load_config()
    assert saved["url"] == fake_jellyfin.url and saved["api_key"] == fake_jellyfin.KEY
    assert call(srv, "GET", "/api/settings")[2]["has_key"] is True


def test_library_lists_japanese_titles_and_links_study_tracks(srv, fake_jellyfin, isolated):
    fake_jellyfin.connect()
    write_study(isolated / "library", "test-show-s01e01", source="/media/Test Show/Test Show - S01E01 - Pilot.mkv")
    st, _, lib = call(srv, "GET", "/api/library")
    assert st == 200
    assert [(i["name"], i["type"], i["ready"]) for i in lib["items"]] == [
        ("Test Show", "Series", 1), ("A Movie", "Movie", 0)]          # dubbed titles are left out
    assert lib["items"][0]["poster"].startswith("/img/aa01/Primary")
    linked = json.loads((isolated / "library" / "test-show-s01e01.json").read_text())
    assert linked["jellyfin_id"] == "cc01"                            # artwork + watched sync from now on


def test_show_page(srv, fake_jellyfin, isolated):
    fake_jellyfin.connect()
    video = isolated / "ep.mp4"
    video.write_bytes(b"x")
    write_study(isolated / "library", "test-show-s01e01", video, jellyfin_id="cc01")
    st, _, show = call(srv, "GET", "/api/show/aa01")
    eps = show["seasons"][0]["episodes"]
    assert [(e["name"], e["study"], e["played"], e["jp"]) for e in eps] == [
        ("Pilot", "test-show-s01e01", True, True), ("Second", None, False, True)]


def test_queue_an_episode(srv, fake_jellyfin, queue):
    fake_jellyfin.connect()
    st, _, body = call(srv, "POST", "/api/queue", {"item_ids": ["cc02"]})
    assert st == 200
    job = body["added"][0]
    assert job["title"] == "Test Show · S01E02 Second" and job["status"] == "queued"
    assert job["path"].endswith("Test Show - S01E02 - Second.mkv")
    assert [j["id"] for j in call(srv, "GET", "/api/queue")[2]] == [job["id"]]
    assert call(srv, "DELETE", f"/api/queue/{job['id']}")[2] == {"ok": True}
    assert call(srv, "GET", "/api/queue")[2] == []


def test_finishing_an_episode_marks_it_played(srv, fake_jellyfin, isolated):
    fake_jellyfin.connect()
    write_study(isolated / "library", "linked", jellyfin_id="cc02")
    write_study(isolated / "library", "unlinked")
    assert call(srv, "POST", "/api/played/linked")[2] == {"ok": True}
    assert call(srv, "POST", "/api/played/unlinked")[2] == {"ok": False}
    assert fake_jellyfin.played == ["cc02"]


def test_artwork_is_proxied_and_cached(srv, fake_jellyfin, isolated):
    fake_jellyfin.connect()
    st, h, body = call(srv, "GET", "/img/aa01/Primary?w=300")
    assert (st, body) == (200, b"\xff\xd8fake-jpeg")
    assert len(list((isolated / "cache" / "images").iterdir())) == 1


def test_show_key_matches_jellyfin_and_file_names():
    assert server.show_key("Show: The Subtitle (2019)") == server.show_key("Show - The Subtitle")
