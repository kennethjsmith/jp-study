"""The Jellyfin client (kikitori/jellyfin.py) against a fake server, plus one read-only check of your real one."""
import json
import stat

import pytest

from kikitori import jellyfin


def test_not_configured_without_a_key():
    with pytest.raises(jellyfin.NotConfigured):
        jellyfin.client()
    with pytest.raises(jellyfin.NotConfigured):
        jellyfin.Client({"url": "http://localhost:8096"})


def test_settings_are_saved_private(isolated):
    jellyfin.save_config({"url": "http://localhost:8096", "api_key": "secret"})
    assert jellyfin.load_config()["api_key"] == "secret"
    assert stat.S_IMODE(jellyfin.CONFIG.stat().st_mode) == 0o600   # the API key is readable only by you


@pytest.mark.parametrize("streams, jp", [
    ([{"Type": "Audio", "Language": "jpn"}], True),
    ([{"Type": "Audio", "Language": "JA"}], True),
    ([{"Type": "Audio", "Language": "eng"}, {"Type": "Subtitle", "Language": "jpn"}], False),
    ([{"Type": "Audio"}], False),
])
def test_japanese_audio(streams, jp):
    assert jellyfin._japanese_audio(streams) is jp


def test_check_picks_the_admin_user(fake_jellyfin):
    c = jellyfin.Client({"url": fake_jellyfin.url, "api_key": fake_jellyfin.KEY})
    assert c.check() == {"server": "Test Server", "version": "10.11.0", "user_id": "u1"}


def test_check_uses_the_named_user(fake_jellyfin):
    c = jellyfin.Client({"url": fake_jellyfin.url, "api_key": fake_jellyfin.KEY, "user": "Viewer"})
    assert c.check()["user_id"] == "u2"


def test_wrong_key_is_an_http_error(fake_jellyfin):
    import urllib.error
    c = jellyfin.Client({"url": fake_jellyfin.url, "api_key": "wrong"})
    with pytest.raises(urllib.error.HTTPError):
        c.check()


def test_shows_and_movies_come_from_tv_and_movie_libraries(fake_jellyfin):
    fake_jellyfin.connect()
    items = jellyfin.client().shows_and_movies()
    assert [(i["Name"], i["_library"]) for i in items] == [
        ("Test Show", "Anime"), ("Dubbed Show", "Anime"), ("A Movie", "Films"), ("English Movie", "Films")]


def test_has_japanese_checks_episodes_and_caches_the_answer(fake_jellyfin, isolated):
    fake_jellyfin.connect()
    c = jellyfin.client()
    show, dubbed = fake_jellyfin.items["aa01"], fake_jellyfin.items["aa02"]
    assert c.has_japanese(show) and not c.has_japanese(dubbed)
    cache = json.loads((isolated / "cache" / "japanese_series.json").read_text())
    assert cache["aa01"]["jp"] is True
    c.forget()
    asked = len(fake_jellyfin.requests)
    assert c.has_japanese(show)
    assert len(fake_jellyfin.requests) == asked          # answered from the disk cache


def test_get_caches_for_a_while(fake_jellyfin):
    fake_jellyfin.connect()
    c = jellyfin.client()
    c.item("cc01")
    n = len(fake_jellyfin.requests)
    c.item("cc01")
    assert len(fake_jellyfin.requests) == n


def test_mark_played(fake_jellyfin):
    fake_jellyfin.connect()
    jellyfin.client().mark_played("cc02")
    assert fake_jellyfin.played == ["cc02"]


@pytest.mark.jellyfin
def test_your_jellyfin_server_answers(monkeypatch):
    """Read-only: can Kikitori reach the server in your real settings? (uv run pytest -m jellyfin)"""
    from tests.conftest import JELLYFIN_CONFIG
    cfg = json.loads(JELLYFIN_CONFIG.read_text())
    info = jellyfin.Client(cfg).check()
    assert info["server"] and info["user_id"]
