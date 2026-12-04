"""Choosing and loading the LM Studio model (kikitori/llm.py), with LM Studio replaced by fakes.

What matters most: a model that isn't downloaded is never loaded (`lms load -y` could pick another one, or
fetch it), a model someone loaded themselves is used as it is and never loaded twice or unloaded, and
"llm_model": false keeps LM Studio out of it entirely.
"""
import json
import subprocess

import pytest

from kikitori import llm

BIG = llm.DEFAULT_MODEL


@pytest.fixture
def lms(tmp_path, monkeypatch):
    """A fake `lms`: records every command; `downloaded` and `loaded` say what LM Studio has."""
    class Fake:
        calls: list[list[str]] = []
        downloaded: dict[str, int] = {}
        loaded: dict[str, str] = {}  # model key -> API name of its loaded copy
        load_fails = False

        def run(self, cmd, **kw):
            self.calls.append(cmd[1:])
            if cmd[1] == "load" and not self.load_fails:
                self.loaded[cmd[2]] = cmd[cmd.index("--identifier") + 1]
            return subprocess.CompletedProcess(cmd, 1 if cmd[1] == "load" and self.load_fails else 0,
                                               "", "Error: not enough memory\n")

        def commands(self):
            return [c[0] for c in self.calls]

    fake = Fake()
    exe = tmp_path / "lms"
    exe.write_text("")
    monkeypatch.setattr(llm, "LMS", str(exe))
    monkeypatch.setattr(llm.subprocess, "run", fake.run)
    monkeypatch.setattr(llm, "_downloaded", lambda: dict(fake.downloaded))
    monkeypatch.setattr(llm, "_models", lambda: [{"key": k, "loaded_instances": [{"id": i}]}
                                                 for k, i in fake.loaded.items()])
    return fake


def configure(value):
    llm.CONFIG.parent.mkdir(parents=True, exist_ok=True)
    llm.CONFIG.write_text(json.dumps({"video_cache": "/somewhere", "llm_model": value}))


# ------------------------------------------------------------------ the setting

def test_without_a_setting_the_default_model_is_used():
    assert llm.model_key() == BIG
    llm.CONFIG.parent.mkdir(parents=True)
    llm.CONFIG.write_text(json.dumps({"video_cache": "/somewhere"}))
    assert llm.model_key() == BIG
    llm.CONFIG.write_text("not json")
    assert llm.model_key() == BIG


def test_the_setting_picks_the_model_or_turns_it_off():
    configure("small-model")
    assert llm.model_key() == "small-model"
    for off in (False, None, "", "  "):
        configure(off)
        assert llm.model_key() is None


# ------------------------------------------------------------------ loading

def test_a_model_that_isnt_downloaded_is_never_loaded(lms):
    logged = []
    assert llm.load(logged.append) is False
    assert "load" not in lms.commands() and "get" not in lms.commands()
    assert "isn't downloaded" in logged[0] and "llm_model" in logged[0]


def test_a_downloaded_model_is_loaded_under_kikitoris_name_and_unloaded_after(lms):
    configure("small-model")
    lms.downloaded = {"small-model": 5_000_000_000, BIG: 38_000_000_000}
    assert llm.load(lambda m: None) is True
    load = next(c for c in lms.calls if c[0] == "load")
    assert load[1] == "small-model" and load[load.index("--identifier") + 1] == llm.IDENTIFIER
    assert llm.model_id() == llm.IDENTIFIER
    llm.unload()
    assert lms.calls[-1] == ["unload", llm.IDENTIFIER]


def test_a_model_you_loaded_yourself_is_used_as_it_is(lms):
    lms.downloaded = {BIG: 38_000_000_000}
    lms.loaded = {BIG: BIG, "something-else": "other"}  # loaded in the LM Studio app, under its own name
    assert llm.load(lambda m: None) is False            # False: not ours, so nobody unloads it
    assert lms.calls == []
    assert llm.model_id() == BIG


def test_another_loaded_model_doesnt_count(lms):
    lms.loaded = {"something-else": "something-else"}
    assert llm.model_id() is None and not llm.ready()


def test_turned_off_means_lm_studio_is_left_alone(lms):
    configure(False)
    lms.downloaded = {BIG: 38_000_000_000}
    lms.loaded = {BIG: BIG}
    logged = []
    assert llm.load(logged.append) is False
    assert lms.calls == [] and llm.model_id() is None
    assert "turned off" in logged[0]


def test_a_model_that_wont_load_is_skipped_with_the_reason(lms):
    lms.downloaded = {BIG: 38_000_000_000}
    lms.load_fails = True
    logged = []
    assert llm.load(logged.append) is False
    assert "couldn't load" in logged[-1] and "not enough memory" in logged[-1]


def test_without_lm_studio_installed_nothing_runs(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(llm, "LMS", str(tmp_path / "missing"))
    monkeypatch.setattr(llm.subprocess, "run", lambda *a, **k: calls.append(a))
    logged = []
    assert llm.load(logged.append) is False
    assert calls == [] and "isn't installed" in logged[0]


def test_status_says_what_kikitori_sees(lms):
    lms.downloaded = {BIG: 38_000_000_000}
    assert "Downloaded: yes, 38 GB" in llm.status() and "Loaded: no" in llm.status()
    lms.loaded = {BIG: BIG}
    assert f'Loaded: yes, as "{BIG}"' in llm.status()
