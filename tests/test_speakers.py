"""Who's speaking (kikitori/speakers.py): CC anchors, the voice bank, voice matching, colors.

Voice embeddings are made-up unit vectors here, so no speaker model is needed.
"""
import json

import numpy as np
import pytest

from kikitori import speakers


def line(start, end, **kw):
    return {"start": start, "end": end, **kw}


def unit(*v):
    a = np.array(v, dtype=float)
    return a / np.linalg.norm(a)


def test_overlap():
    assert speakers.overlap(0, 2, 1, 3) == 1
    assert speakers.overlap(0, 1, 2, 3) == 0


def test_anchors_from_cc_tags_subtitle_tags_and_narrator_style():
    lines = [line(0, 2), line(3, 5), line(6, 8, ref_spk="ハナ"), line(9, 10)]
    cc = [{"start": 0, "end": 2, "name": "RIKU", "speech": True, "generic": False},
          {"start": 9, "end": 10, "name": "CROWD", "speech": True, "generic": True}]
    english = [{"start": 3, "end": 5, "text": "Long ago...", "style": "Narrator"}]
    assert speakers.anchors(lines, cc, english) == {0: "Riku", 1: "Narrator", 2: "ハナ"}


def test_classify_needs_a_bank():
    assert speakers.classify(unit(1, 0), {}) == (None, 0, 0)


def test_classify_picks_the_closest_voice_with_a_margin():
    bank = {"Hana": np.array([unit(1, 0.1), unit(1, 0), unit(1, -0.1)]),
            "Riku": np.array([unit(0, 1), unit(0.1, 1), unit(-0.1, 1)])}
    name, sim, margin = speakers.classify(unit(1, 0.05), bank)
    assert name == "Hana" and sim > 0.9 and margin > 0.5


def test_colors_are_assigned_once_and_kept(isolated):
    speakers._ensure_colors("Test Show", {"Hana", "Narrator"})
    first = speakers.palette("Test Show")
    assert first["Narrator"] == speakers.FIXED["Narrator"]
    assert first["Hana"] == speakers.PALETTE[0]
    speakers._ensure_colors("Test Show", {"Riku", "Hana"})
    again = speakers.palette("Test Show")
    assert again["Hana"] == first["Hana"] and again["Riku"] not in (first["Hana"], first["Narrator"])
    assert speakers.palette("Other Show") == {}


def test_new_colors_go_to_your_own_file_not_the_tracked_examples(isolated):
    examples = {"Test Show": {"Hana": "#ff6b6b", "Narrator": "#d8dee9"}, "Other Show": {"Kai": "#7fd4ff"}}
    speakers.CHARS.write_text(json.dumps(examples))
    before = speakers.CHARS.read_text()
    speakers._ensure_colors("Test Show", {"Hana", "Riku"})
    assert speakers.CHARS.read_text() == before                      # the file in git never changes
    mine = json.loads(speakers.MY_CHARS.read_text())
    assert mine == {"Test Show": {"Riku": mine["Test Show"]["Riku"]}}  # only the new speaker
    assert mine["Test Show"]["Riku"] not in examples["Test Show"].values()
    assert speakers.palette("Test Show") == {**examples["Test Show"], **mine["Test Show"]}
    assert speakers.palette("Other Show") == examples["Other Show"]


def test_your_colors_win_over_the_examples(isolated):
    speakers.CHARS.write_text(json.dumps({"Test Show": {"Hana": "#ff6b6b"}}))
    speakers.MY_CHARS.write_text(json.dumps({"Test Show": {"Hana": "#123456"}}))
    assert speakers.palette("Test Show") == {"Hana": "#123456"}


def test_nothing_is_written_when_every_speaker_has_a_color(isolated):
    speakers.CHARS.write_text(json.dumps({"Test Show": {"Hana": "#ff6b6b"}}))
    speakers._ensure_colors("Test Show", {"Hana"})
    assert not speakers.MY_CHARS.exists()


def test_assign_learns_voices_from_tags_and_matches_the_rest(isolated, monkeypatch, tmp_path):
    hana, riku = unit(1, 0, 0), unit(0, 1, 0)
    lines = [line(i, i + 1) for i in range(9)]
    embs = np.array([hana, hana, hana, riku, riku, riku,
                     unit(1, 0.05, 0),      # sounds like Hana
                     unit(0.05, 1, 0),      # sounds like Riku
                     unit(0, 0, 1)])        # nobody we know: stays uncolored
    monkeypatch.setattr(speakers, "embed_lines", lambda lines, vocals, wd: embs)
    cc = [{"start": i, "end": i + 1, "name": n, "speech": True, "generic": False}
          for i, n in enumerate(["HANA"] * 3 + ["RIKU"] * 3)]
    speakers.assign(lines, cc, tmp_path / "vocals.wav", tmp_path, "Test Show", [], "test-show-s01e01")
    assert [ln.get("spk") for ln in lines] == ["Hana"] * 3 + ["Riku"] * 3 + ["Hana", "Riku", None]
    assert [ln.get("spk_src") for ln in lines[5:8]] == ["cc", "voice", "voice"]
    bank = json.loads((isolated / "voices" / "Test Show.json").read_text())
    assert {k: len(v) for k, v in bank.items()} == {"Hana": 3, "Riku": 3}

    # processing the same episode again replaces its samples instead of adding duplicates
    speakers.assign([dict(ln) for ln in lines], cc, tmp_path / "vocals.wav", tmp_path, "Test Show", [], "test-show-s01e01")
    bank = json.loads((isolated / "voices" / "Test Show.json").read_text())
    assert {k: len(v) for k, v in bank.items()} == {"Hana": 3, "Riku": 3}


@pytest.mark.parametrize("bank_size, colored", [(2, False), (3, True)])
def test_voice_matching_needs_three_samples(isolated, monkeypatch, tmp_path, bank_size, colored):
    v = unit(1, 0)
    lines = [line(i, i + 1) for i in range(bank_size + 1)]
    monkeypatch.setattr(speakers, "embed_lines", lambda lines, vocals, wd: np.array([v] * len(lines)))
    cc = [{"start": i, "end": i + 1, "name": "HANA", "speech": True, "generic": False} for i in range(bank_size)]
    speakers.assign(lines, cc, tmp_path / "v.wav", tmp_path, "Test Show", [], "ep")
    assert (lines[-1].get("spk") == "Hana") is colored
