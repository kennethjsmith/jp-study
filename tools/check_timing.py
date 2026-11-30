"""Cross-check karaoke timing against the audio.

For sampled words, transcribe two clips of the vocal track:
  upto  = [line start, word end]   -> the word SHOULD be heard by its highlighted end
  before= [line start, word start] -> the word should NOT be heard before its highlight begins
Comparison is done on kana readings so kanji/kana spelling differences don't matter.

usage: uv run python tools/check_timing.py <episode-id> [--n 60] [--seed 1]
"""
import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jp_study.nlp import _tagger, hira  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("ep")
ap.add_argument("--n", type=int, default=60)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--json", type=Path, default=None, help="alternate episode json to test")
a = ap.parse_args()

import mlx_whisper  # noqa: E402

doc = json.load(open(a.json or ROOT / "library" / f"{a.ep}.json", encoding="utf-8"))
audio, sr = sf.read(str(ROOT / "work" / a.ep / "vocals.wav"), dtype="float32")


def kana(text):
    return "".join(hira(m.feature.kana if m.feature.kana and m.feature.kana != "*" else m.surface)
                   for m in _tagger(text) if m.feature.pos1 not in ("補助記号",))


def transcribe(t0, t1):
    clip = audio[int(max(0, t0) * sr):int(t1 * sr)]
    if len(clip) < sr * 0.3:
        clip = np.concatenate([clip, np.zeros(int(sr * 0.3) - len(clip), dtype=np.float32)])
    clip = np.concatenate([np.zeros(int(sr * 0.3), np.float32), clip, np.zeros(int(sr * 0.5), np.float32)])
    r = mlx_whisper.transcribe(clip, path_or_hf_repo="mlx-community/whisper-large-v3-mlx", language="ja",
                               condition_on_previous_text=False, temperature=0.0)
    return r["text"].strip()


random.seed(a.seed)
cands = []
for li, l in enumerate(doc["lines"]):
    if l.get("song"):
        continue
    ws = [w for w in l["words"] if not w.get("punct")]
    for wi, w in enumerate(ws):
        if wi == 0:
            continue  # first word: "before" clip is empty
        r = hira(w.get("r") or w["t"])
        if len(r) >= 2:
            cands.append((li, w))
sample = random.sample(cands, min(a.n, len(cands)))
sample.sort(key=lambda x: x[1]["start"])

ok_upto = ok_before = 0
late = []
early = []
for li, w in sample:
    l = doc["lines"][li]
    target = kana(w["t"])
    upto = transcribe(l["start"] - 0.15, w["end"] + 0.06)
    before = transcribe(l["start"] - 0.15, w["start"] - 0.02)
    ku, kb = kana(upto), kana(before)
    # tolerate a 1-mora tail mismatch on the target (whisper may drop a trailing sound)
    core = target[:-1] if len(target) >= 3 else target
    hit_upto = core in ku
    hit_before = target in kb
    ok_upto += hit_upto
    ok_before += not hit_before
    flag = ("" if hit_upto else " LATE?(not heard by end)") + (" EARLY?(heard before start)" if hit_before else "")
    if not hit_upto:
        late.append(w["t"])
    if hit_before:
        early.append(w["t"])
    print(f"{w['start']:7.2f}-{w['end']:6.2f} {w['t']:<8} | upto: {upto[-18:]:<20} | before: {before[-14:]:<16}{flag}")

n = len(sample)
print(f"\nword heard by end of highlight: {ok_upto}/{n} ({ok_upto / n:.0%})")
print(f"word NOT heard before highlight: {ok_before}/{n} ({ok_before / n:.0%})")
