"""The real speech models on Japanese speech made by the Mac's text-to-speech (`say`).

Not part of the default run or CI: they download several GB of models the first time.
    uv run pytest -m models          # MMS alignment + speaker embeddings (CPU)
    uv run pytest -m "models or gpu" # also Whisper and the whole pipeline on the demo episode
"""
import importlib.util
import json
import shutil
import sys

import numpy as np
import pytest

from tests.conftest import ROOT

pytestmark = [pytest.mark.models,
              pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("say"), reason="needs macOS `say`")]

SENTENCE = "図書館で日本語を勉強するつもりだよ"


def make_demo():
    spec = importlib.util.spec_from_file_location("make_demo", ROOT / "tools" / "make_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def speech(tmp_path_factory):
    """(audio at 16 kHz with 0.5 s of silence around it, voices) for SENTENCE."""
    demo = make_demo()
    voices = demo.pick_voices()
    clip = demo.voice(SENTENCE, voices["RIKU"], tmp_path_factory.mktemp("tts"), sr=16000)
    pad = np.zeros(8000, dtype="float32")
    return np.concatenate([pad, clip, pad]), voices


def test_ctc_score_prefers_the_right_text(speech):
    from kikitori.align import ctc_nll
    audio, _ = speech
    end = len(audio) / 16000
    right = ctc_nll(audio, 16000, 0, end, SENTENCE)
    close = ctc_nll(audio, 16000, 0, end, "図書館で日本語を勉強するつもりだ")       # one sound missing
    wrong = ctc_nll(audio, 16000, 0, end, "明日は雨が降るらしいですね")
    assert right < wrong and right < close


def test_forced_alignment_times_words_in_order(speech, tmp_path):
    import soundfile as sf

    from kikitori.align import align_lines
    from kikitori.pipeline import build_line
    from tests.conftest import chars
    audio, _ = speech
    sf.write(str(tmp_path / "vocals.wav"), audio, 16000)
    end = len(audio) / 16000
    line = build_line(chars(SENTENCE, start=0.5, step=(end - 1.0) / len(SENTENCE)))
    stats = align_lines([line], tmp_path / "vocals.wav", log=lambda *a: None)
    assert stats == {"aligned": 1, "fallback": 0}
    starts = [w["start"] for w in line["words"]]
    assert starts == sorted(starts)
    assert 0.2 < line["start"] < 1.0 and line["end"] < end


def test_voice_embeddings_tell_two_voices_apart(speech, tmp_path):
    from kikitori import speakers
    demo = make_demo()
    _, voices = speech
    clips = {who: [demo.voice(t, voices[who], tmp_path, i, sr=16000) for i, t in enumerate(["おはよう", "もちろん"])]
             for who in ("HANA", "RIKU")}
    audio = np.concatenate([c for who in ("HANA", "RIKU") for c in clips[who]])
    import soundfile as sf
    sf.write(str(tmp_path / "vocals.wav"), audio, 16000)
    t, lines = 0.0, []
    for who in ("HANA", "RIKU"):
        for c in clips[who]:
            lines.append({"start": t, "end": t + len(c) / 16000})
            t += len(c) / 16000
    e = speakers.embed_lines(lines, tmp_path / "vocals.wav", tmp_path)
    same, different = e[0] @ e[1], e[0] @ e[2]
    assert same > different


@pytest.mark.gpu
def test_whisper_hears_the_sentence(speech, tmp_path):
    import soundfile as sf

    from kikitori.pipeline import stage_whisper
    audio, _ = speech
    sf.write(str(tmp_path / "vocals.wav"), audio, 16000)
    r = stage_whisper(tmp_path / "vocals.wav", tmp_path, prompt="")
    assert "図書館" in r["text"] and "勉強" in r["text"]


@pytest.mark.gpu
@pytest.mark.ffmpeg
def test_demo_episode_end_to_end(isolated):
    """The whole pipeline on tools/make_demo.py's episode, without LM Studio (the fix step is skipped)."""
    from kikitori import pipeline
    mkv = make_demo().make(isolated / "demo")
    doc = json.loads(pipeline.process(mkv, set()).read_text())
    assert doc["id"] == "kikitori-demo-s01e01" and doc["show"] == "Kikitori Demo"
    text = "".join(ln["text"] for ln in doc["lines"])
    for phrase in ("図書館", "勉強", "喫茶店"):
        assert phrase in text
    assert {ln.get("spk") for ln in doc["lines"]} == {"Hana", "Riku"}        # from the CC [NAME] tags
    assert set(doc["speakers"]) == {"Hana", "Riku"}
    assert len(doc["english"]) == 7
    for ln in doc["lines"]:
        assert ln["start"] <= ln["end"]
        assert all(ln["start"] - 0.5 <= w["start"] <= ln["end"] + 0.5 for w in ln["words"])
    assert (isolated / "videos" / "Kikitori Demo" / "kikitori-demo-s01e01.mp4").exists()
