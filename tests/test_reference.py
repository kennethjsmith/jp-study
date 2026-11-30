"""Japanese subtitles as a reference for speech recognition (kikitori/reference.py).

The acoustic model is replaced by a lookup table of scores, so these tests check the decisions,
not the model: which text wins, what gets added, and what's reported.
"""
import numpy as np
import pytest
import soundfile as sf

from kikitori import reference
from tests.conftest import chars


def ev(start, end, text):
    return {"start": start, "end": end, "style": "Default", "text": text}


@pytest.mark.parametrize("raw, clean", [
    ("（ハナ）おはよう！", "おはよう！"),           # speaker tag removed
    ("♪～ 歌です ～♪", "歌です"),                  # music marks removed
    ("“看板”", "看板"),
    ("待って...", "待って…"),
    ("ｈｅｌｌｏ?", "hello？"),                      # full-width letters folded, ? made full-width
])
def test_clean(raw, clean):
    assert reference._clean(raw) == clean


def test_fits_gives_subtitles_a_generous_margin():
    assert reference.fits(nll_heard=20, nll_subs=35)      # a bit worse than what was heard: still trusted
    assert not reference.fits(nll_heard=20, nll_subs=60)  # far worse: the subtitle was condensed


def test_map_positions():
    assert reference._map_positions("abc", "abc") == [0, 1, 2, 3]
    pos = reference._map_positions("abXc", "abc")
    assert pos[0] == 0 and pos[-1] == 4


def test_read_reference(monkeypatch):
    events = [
        ev(1.0, 3.0, r"-（ハナ）行こう\N-（リク）うん"),   # two speakers in one event: split by text length
        ev(4.0, 5.0, "“駅前”"),                            # fully quoted: on-screen sign, not speech
        ev(6.0, 7.0, r"{\an8}待って"),
        ev(6.2, 7.4, "待って"),                             # the same line twice: kept once
        ev(8.0, 9.0, "(拍手)"),                             # sound description only
    ]
    monkeypatch.setattr(reference.subs, "read_ass", lambda mkv, index: events)
    out = reference.read_reference("x.mkv", {"kind": "embedded", "index": 3})
    assert [(u["text"], u["spk"]) for u in out] == [("行こう", "ハナ"), ("うん", "リク"), ("待って", None)]
    assert out[0]["start"] == 1.0 and out[1]["end"] == pytest.approx(3.0)
    assert out[2]["end"] == 7.4


def test_find_reference_prefers_embedded_cc(monkeypatch, tmp_path):
    tracks = [{"index": 2, "codec": "ass", "lang": "jpn", "title": "Japanese"},
              {"index": 3, "codec": "ass", "lang": "jpn", "title": "Japanese CC"},
              {"index": 4, "codec": "ass", "lang": "jpn", "title": "Signs"}]
    monkeypatch.setattr(reference.subs, "subtitle_tracks", lambda mkv: tracks)
    assert reference.find_reference(tmp_path / "ep.mkv") == {"kind": "embedded", "index": 3, "title": "Japanese CC"}


def test_find_reference_sidecar_file(monkeypatch, tmp_path):
    monkeypatch.setattr(reference.subs, "subtitle_tracks", lambda mkv: [])
    mkv = tmp_path / "Show - S01E01.mkv"
    mkv.touch()
    assert reference.find_reference(mkv) is None
    (tmp_path / "Show - S01E01.en.srt").touch()
    assert reference.find_reference(mkv) is None
    (tmp_path / "Show - S01E01.ja.srt").touch()
    assert reference.find_reference(mkv)["path"].endswith("Show - S01E01.ja.srt")


# ------------------------------------------------------------------ merge

@pytest.fixture
def silent_vocals(tmp_path):
    p = tmp_path / "vocals.wav"
    sf.write(str(p), np.zeros(16000 * 20, dtype="float32"), 16000)
    return p


def scores(monkeypatch, table):
    monkeypatch.setattr("kikitori.align.ctc_nll", lambda audio, sr, t0, t1, text: table[text])


def test_merge_takes_subtitle_text_with_recognition_timing(monkeypatch, silent_vocals):
    heard = [chars("後悔に出る", 1.0)]
    ref = [{"start": 0.9, "end": 1.6, "text": "航海に出る", "spk": "ハナ"}]
    scores(monkeypatch, {"後悔に出る": 20.0, "航海に出る": 21.0})
    out, st = reference.merge(heard, ref, silent_vocals, log=lambda *a: None)
    assert ["".join(c["ch"] for c in e["chars"]) for e in out] == ["航海に出る"]
    assert out[0]["src"] == "subs" and out[0]["spk"] == "ハナ"
    assert out[0]["chars"][0]["start"] == 1.0                  # timing from recognition, not the subtitle
    assert st["subs"] == 1 and st["fixed"][0]["heard"] == "後悔に出る"


def test_merge_keeps_what_was_heard_when_the_subtitle_doesnt_fit(monkeypatch, silent_vocals):
    heard = [chars("ちょっと待ってくれよ", 1.0)]
    ref = [{"start": 1.0, "end": 2.0, "text": "待て", "spk": None}]   # condensed
    scores(monkeypatch, {"ちょっと待ってくれよ": 20.0, "待て": 80.0})
    out, st = reference.merge(heard, ref, silent_vocals, log=lambda *a: None)
    assert out[0]["src"] == "speech"
    assert st["kept_speech_over_subs"] == 1 and st["rejected"][0]["subs"] == "待て"


def test_merge_adds_lines_recognition_missed(monkeypatch, silent_vocals):
    heard = [chars("はい", 1.0)]
    ref = [{"start": 1.0, "end": 1.2, "text": "はい", "spk": None},
           {"start": 10.0, "end": 11.0, "text": "えっ", "spk": "リク"}]
    scores(monkeypatch, {"はい": 5.0})
    out, st = reference.merge(heard, ref, silent_vocals, log=lambda *a: None)
    assert [e["src"] for e in out] == ["subs", "subs-only"]
    added = out[1]["chars"]
    assert "".join(c["ch"] for c in added) == "えっ" and added[0]["start"] == 10.0
    assert st["subs_only"] == 1


def test_merge_without_overlap_keeps_speech(monkeypatch, silent_vocals):
    heard = [chars("こんにちは", 1.0)]
    scores(monkeypatch, {})
    out, st = reference.merge(heard, [], silent_vocals, log=lambda *a: None)
    assert out[0]["src"] == "speech" and st["speech"] == 1
