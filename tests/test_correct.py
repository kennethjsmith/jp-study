"""LLM transcription fixes (kikitori/correct.py), with LM Studio replaced by a stub."""
import pytest

from kikitori import correct
from tests.conftest import chars

REAL_ASK = correct._ask  # conftest stubs it out for every test; this one checks the real reply parsing


def text(cs):
    return "".join(c["ch"] for c in cs)


# ------------------------------------------------------------------ retime: carry timings onto new text

def test_retime_same_text_keeps_timings():
    cs = chars("いくよ", 1.0)
    assert correct.retime(cs, "いくよ") == cs


def test_retime_replacement_spreads_over_the_old_span():
    cs = chars("身がなる", 0.0)            # 身 spans 0.0-0.1
    out = correct.retime(cs, "実がなる")
    assert text(out) == "実がなる"
    assert (out[0]["start"], out[0]["end"]) == (0.0, 0.1)
    assert out[1:] == [dict(c) for c in cs[1:]]


def test_retime_insertion_squeezes_between_neighbours():
    cs = chars("あいう", 0.0)
    out = correct.retime(cs, "あXいう")
    assert text(out) == "あXいう"
    x = out[1]
    assert out[0]["end"] <= x["start"] <= x["end"] <= out[2]["start"] + 0.05


def test_retime_deletion_drops_characters():
    out = correct.retime(chars("あいう", 0.0), "あう")
    assert text(out) == "あう"
    assert out[1]["start"] == pytest.approx(0.2)


# ------------------------------------------------------------------ correct_lines with a stub LLM

LINES = [chars("今日はいい天気", 0), chars("後悔に出るぞ", 2), chars("はい", 4)]
CC = [{"start": 0, "end": 5, "text": "[HANA] Let's set sail!"}]


def test_small_fixes_are_kept_and_rewrites_rejected(monkeypatch):
    replies = {"1": "航海に出るぞ",                       # same length, kanji fix: kept
               "2": "はい、わかりました。それでは行きましょう"}  # rewrites the line: rejected
    monkeypatch.setattr(correct, "_ask", lambda prompt: replies)
    out, changes, failed = correct.correct_lines(LINES, CC, ["ハナ"])
    assert [text(cs) for cs in out] == ["今日はいい天気", "航海に出るぞ", "はい"]
    assert [(c["i"], c["kept"]) for c in changes] == [(1, True), (2, False)]
    assert failed == []


def test_prompt_contains_names_captions_and_numbered_lines(monkeypatch):
    seen = []
    monkeypatch.setattr(correct, "_ask", lambda prompt: seen.append(prompt) or {})
    correct.correct_lines(LINES, CC, ["ハナ", "リク"])
    assert "ハナ、リク" in seen[0]
    assert "Let's set sail!" in seen[0]
    assert "1. [2.0s] 後悔に出るぞ" in seen[0]


def test_answers_for_lines_outside_the_batch_are_ignored(monkeypatch):
    monkeypatch.setattr(correct, "_ask", lambda prompt: {"7": "ちがう", "x": "?", "0": "今日はいい天気"})
    out, changes, _ = correct.correct_lines(LINES, CC, [])
    assert changes == []


def test_a_failed_batch_is_retried_in_halves_then_reported(monkeypatch):
    lines = [chars(f"行{i}", i) for i in range(10)]
    calls = []

    def flaky(prompt):
        calls.append(prompt)
        raise TimeoutError("model went away")
    monkeypatch.setattr(correct, "_ask", flaky)
    out, changes, failed = correct.correct_lines(lines, [], [], log=lambda *a: None)
    assert len(calls) == 3                 # 0-9, then 0-4 and 5-9
    assert failed == [[0, 5], [5, 10]]
    assert [text(cs) for cs in out] == [text(cs) for cs in lines]


def test_think_tags_and_prose_around_the_json_are_tolerated(monkeypatch):
    import json
    sent = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            content = '<think>hmm</think>Sure! {"fixes": {"1": "航海"}} hope that helps'
            return json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    monkeypatch.setattr(correct.llm, "model_id", lambda: "my-model")
    monkeypatch.setattr(correct.urllib.request, "urlopen", lambda req, timeout: sent.append(req) or Reply())
    assert REAL_ASK("prompt") == {"1": "航海"}
    assert json.loads(sent[0].data)["model"] == "my-model"  # asks the copy that's loaded, whatever its name


def test_asking_without_a_loaded_model_fails_like_a_network_error(monkeypatch):
    monkeypatch.setattr(correct.llm, "model_id", lambda: None)  # unloaded mid-run: the batch is retried later
    with pytest.raises(OSError):
        REAL_ASK("prompt")
