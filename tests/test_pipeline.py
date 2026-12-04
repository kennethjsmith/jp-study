"""The pure parts of the episode pipeline (kikitori/pipeline.py): naming, line splitting, line building, checks."""
import json

import pytest

from kikitori import pipeline
from tests.conftest import chars


# ------------------------------------------------------------------ file names -> episode ids

@pytest.mark.parametrize("name, slug, meta", [
    ("Show Name - S01E03 - The Title.mkv", "show-name-s01e03",
     {"show": "Show Name", "title": "The Title", "season": 1, "episode": 3}),
    ("Show Name - S2E10.mkv", "show-name-s02e10",
     {"show": "Show Name", "title": "Episode 10", "season": 2, "episode": 10}),
    ("Show Name (2019) - S01E01 - Pilot.mkv", "show-name-s01e01",          # year dropped from the show
     {"show": "Show Name", "title": "Pilot", "season": 1, "episode": 1}),
    ("A Movie (2004).mkv", "a-movie-2004",
     {"show": "A Movie", "title": "A Movie", "year": 2004, "season": 0, "episode": 0, "kind": "movie"}),
    ("A Movie (2004) [Director's Cut].mkv", "a-movie-2004",
     {"show": "A Movie", "title": "A Movie", "year": 2004, "season": 0, "episode": 0, "kind": "movie"}),
    ("random_file.mkv", "random-file",
     {"show": "random_file", "title": "random_file", "season": 0, "episode": 0}),
])
def test_episode_id(tmp_path, name, slug, meta):
    assert pipeline.episode_id(tmp_path / name) == (slug, meta)


def test_video_cache_default_and_config(isolated, monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline.Path, "home", staticmethod(lambda: tmp_path / "home"))
    assert pipeline.video_cache() == tmp_path / "home" / "Movies" / "Kikitori"
    pipeline.CONFIG.parent.mkdir(parents=True)
    pipeline.CONFIG.write_text(json.dumps({"video_cache": str(tmp_path / "elsewhere")}))
    assert pipeline.video_cache() == tmp_path / "elsewhere"
    pipeline.CONFIG.write_text("not json")
    assert pipeline.video_cache() == tmp_path / "home" / "Movies" / "Kikitori"


def test_name_prompt_uses_known_names_and_terms(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "names.json").write_text(json.dumps(
        {"Test Show": {"Hana": "ハナ", "Riku": "リク"}, "Test Show:terms": ["喫茶店"]}, ensure_ascii=False))
    monkeypatch.setattr(pipeline, "ROOT", tmp_path)
    cc = [{"name": "HANA"}, {"name": "RIKU"}, {"name": "HANA"}, {"name": "NOBODY"}]
    assert pipeline.name_prompt(cc, "Test Show") == "ハナ、リク、喫茶店。"
    assert pipeline.name_prompt(cc, "Unknown Show") == ""


# ------------------------------------------------------------------ whisper output -> lines

def whisper(*segments):
    return {"segments": [{"text": "".join(w[0] for w in ws), "words": [
        {"word": t, "start": a, "end": b, "probability": 0.9} for t, a, b in ws]} for ws in segments]}


def test_normalize():
    assert pipeline.normalize("ＡＢ!?...") == "AB！？…"


def test_whisper_chars_spreads_word_time_over_its_characters():
    segs = pipeline.whisper_chars(whisper([("今日は", 1.0, 1.6)]))
    assert [c["ch"] for c in segs[0]] == ["今", "日", "は"]
    assert [round(c["start"], 2) for c in segs[0]] == [1.0, 1.2, 1.4]
    assert segs[0][-1]["end"] == pytest.approx(1.6)


def test_whisper_chars_drops_hallucinated_segments():
    r = whisper([("ご視聴ありがとうございました", 0, 2)], [("はい", 3, 3.5)])
    assert ["".join(c["ch"] for c in s) for s in pipeline.whisper_chars(r)] == ["はい"]
    silent = {"segments": [{"text": "あ", "no_speech_prob": 0.9, "avg_logprob": -1.5,
                            "words": [{"word": "あ", "start": 0, "end": 1}]}]}
    assert pipeline.whisper_chars(silent) == []


def test_split_lines_breaks_at_pauses_and_sentence_ends():
    first = chars("今日は", 0.0)
    after_pause = chars("いい天気", 2.0)                   # 1.7 s of silence before it
    lines = pipeline.split_lines([first + after_pause])
    assert ["".join(c["ch"] for c in ln) for ln in lines] == ["今日は", "いい天気"]

    sentence = chars("今日はいい天気だね。明日も晴れるかな", 0.0)  # no pause, but a 。 after 10 characters
    lines = pipeline.split_lines([sentence])
    assert ["".join(c["ch"] for c in ln) for ln in lines] == ["今日はいい天気だね。", "明日も晴れるかな"]


def test_split_lines_trims_spaces():
    lines = pipeline.split_lines([chars(" はい ", 0.0)])
    assert ["".join(c["ch"] for c in ln) for ln in lines] == ["はい"]


def test_build_line_times_each_word_from_its_characters():
    line = pipeline.build_line(chars("コーヒーを飲む", 10.0))
    assert line["text"] == "コーヒーを飲む"
    assert (line["start"], line["end"]) == (10.0, 10.7)
    coffee, wo, nomu = line["words"]
    assert (coffee["t"], coffee["start"], coffee["end"]) == ("コーヒー", 10.0, 10.4)
    assert (nomu["t"], nomu["start"], nomu["end"]) == ("飲む", 10.5, 10.7)
    assert nomu["dict"]["senses"][0]["gloss"] == ["to drink"]


def test_build_line_collapses_screams():
    line = pipeline.build_line(chars("ああああああ", 0.0))
    assert len(line["words"]) == 1
    assert line["words"][0]["t"].endswith("…")


# ------------------------------------------------------------------ LLM fix bookkeeping

def test_speech_ranges_skips_lines_confirmed_by_subtitles():
    assert pipeline.speech_ranges(10, {3, 4}, size=24) == [[0, 3], [5, 10]]
    assert pipeline.speech_ranges(5, set(), size=2) == [[0, 2], [2, 4], [4, 5]]
    assert pipeline.speech_ranges(3, {0, 1, 2}) == []


@pytest.mark.parametrize("old, new, ok", [
    ("木に身がなる", "木に実がなる", True),     # same sound (み), better kanji
    ("木に身がなる", "木に花がなる", False),    # different sound
    ("そうか。", "そうか！", True),            # punctuation only
    ("いくよ", "いこう", False),               # kana changed: not a kanji swap
])
def test_homophone_fix(old, new, ok):
    assert pipeline.homophone_fix(old, new) is ok


def test_stage_correct_without_lm_studio_keeps_the_transcription(tmp_path):
    lines = [chars("きょうはいい天気", 0.0)]
    out = pipeline.stage_correct(lines, [], [], "Test Show", tmp_path)
    assert out == lines
    assert not (tmp_path / "corrections.json").exists()   # nothing cached: next run tries again


def test_verify_corrections_drops_fixes_that_dont_match_the_audio(tmp_path, monkeypatch):
    import numpy as np
    import soundfile as sf
    sf.write(str(tmp_path / "vocals.wav"), np.zeros(16000 * 3, dtype="float32"), 16000)
    nll = {"元の文": 20.0, "言い換えた文章です": 60.0, "元の分": 20.5}
    monkeypatch.setattr("kikitori.align.ctc_nll", lambda audio, sr, t0, t1, text: nll[text])
    changes = [{"i": 0, "old": "元の文", "new": "言い換えた文章です", "kept": True},
               {"i": 0, "old": "元の文", "new": "元の分", "kept": True}]
    out = pipeline.verify_corrections(changes, [chars("元の文", 0.5)], tmp_path, set())
    assert [c["kept"] for c in out] == [False, True]
    assert out[0]["why"] == "doesn't match the audio better than the original"
