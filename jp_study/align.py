"""Word timing by forced alignment (torchaudio MMS_FA) on the romanized reading of each line.

Whisper's own word timestamps are decent but drift at word ends; forced alignment matches the
known text against the vocal track sound-by-sound. Falls back to Whisper's times when unsure.
"""
from __future__ import annotations

import re

import numpy as np

_bundle = None
# MMS emissions trail the sound slightly; measured with tools/check_timing.py (best at 0.08 s on Romance Dawn 02)
LAG = 0.08


def _load():
    global _bundle
    if _bundle is None:
        import torch
        from torchaudio.pipelines import MMS_FA
        model = MMS_FA.get_model(with_star=False)
        model.eval()
        _bundle = (MMS_FA, model, MMS_FA.get_tokenizer(), MMS_FA.get_aligner(), torch)
    return _bundle


def _letters(s: str) -> str:
    return re.sub(r"[^a-z']", "", (s or "").lower())


def align_lines(lines: list[dict], vocals_path, log=print, pad: float = 0.35) -> dict:
    """Refine word start/end in place. Returns stats."""
    import soundfile as sf
    MMS, model, tokenizer, aligner, torch = _load()
    audio, sr = sf.read(str(vocals_path), dtype="float32")
    assert sr == MMS.sample_rate
    stats = {"aligned": 0, "fallback": 0}
    for li, l in enumerate(lines):
        if l.get("song"):
            stats["fallback"] += 1
            continue
        ws = [w for w in l["words"] if not w.get("punct") and _letters(w.get("rom"))]
        if not ws:
            continue
        prev_end = lines[li - 1]["end"] if li else 0
        nxt = lines[li + 1]["start"] if li + 1 < len(lines) else l["end"] + 1
        t0 = max(0.0, l["start"] - pad, prev_end - 0.05)
        t1 = min(l["end"] + pad, nxt + 0.05) if nxt > l["end"] else l["end"] + pad
        clip = audio[int(t0 * sr):int(t1 * sr)]
        words = [_letters(w["rom"]) for w in ws]
        n_tokens = sum(len(x) for x in words)
        if len(clip) < sr * 0.2:
            stats["fallback"] += 1
            continue
        with torch.inference_mode():
            emission, _ = model(torch.from_numpy(clip).unsqueeze(0))
        frames = emission.size(1)
        if frames < n_tokens + 2:
            stats["fallback"] += 1
            continue
        try:
            spans = aligner(emission[0], tokenizer(words))
        except Exception:
            stats["fallback"] += 1
            continue
        sec = (len(clip) / sr) / frames
        scores = [float(np.mean([s.score for s in sp])) for sp in spans]
        # low average confidence = the text probably doesn't match the audio (mishearing): keep whisper times
        if np.mean(scores) < 0.25:
            stats["fallback"] += 1
            l["align"] = round(float(np.mean(scores)), 2)
            continue
        for w, sp, sc in zip(ws, spans, scores):
            a, b = t0 + sp[0].start * sec - LAG, t0 + sp[-1].end * sec - LAG
            w["ws"], w["we"] = w["start"], w["end"]  # keep whisper's guess for comparison
            w["start"], w["end"] = round(a, 3), round(max(b, a + 0.06), 3)
            w["as"] = round(sc, 2)
        # punctuation inherits neighbours so the line stays ordered
        last = None
        for w in l["words"]:
            if w.get("punct") or not _letters(w.get("rom")):
                if last is not None:
                    w["start"] = w["end"] = last
            else:
                last = w["end"]
        l["align"] = round(float(np.mean(scores)), 2)
        real = [w for w in l["words"] if not w.get("punct")]
        if real:
            l["start"] = round(real[0]["start"], 3)
            l["end"] = round(max(w["end"] for w in real), 3)
        stats["aligned"] += 1
    return stats


def text_score(audio, sr, t0: float, t1: float, text: str) -> float:
    """How well `text` matches the audio in [t0, t1]: mean per-sound alignment confidence (0..1)."""
    from .nlp import enrich, tokenize
    MMS, model, tokenizer, aligner, torch = _load()
    words = [_letters(enrich(w).get("rom")) for w in tokenize(text) if not w["punct"]]
    words = [w for w in words if w]
    clip = audio[int(max(0, t0) * sr):int(t1 * sr)]
    if not words or len(clip) < sr * 0.2:
        return 0.0
    with torch.inference_mode():
        emission, _ = model(torch.from_numpy(clip).unsqueeze(0))
    if emission.size(1) < sum(map(len, words)) + 2:
        return 0.0
    try:
        spans = aligner(emission[0], tokenizer(words))
    except Exception:
        return 0.0
    return float(np.mean([s.score for sp in spans for s in sp]))


def ctc_nll(audio, sr, t0: float, t1: float, text: str) -> float:
    """-log P(text sounds | audio clip) under the MMS acoustic model. Lower = text fits the audio better.

    Same clip for two candidate texts -> directly comparable. Missing or invented sounds cost a lot;
    one-sound differences are within the model's noise.
    """
    from .nlp import enrich, tokenize
    MMS, model, tokenizer, aligner, torch = _load()
    words = [_letters(enrich(w).get("rom")) for w in tokenize(text) if not w["punct"]]
    ids = [i for w in tokenizer([w for w in words if w]) for i in w] if any(words) else []
    clip = audio[int(max(0, t0) * sr):int(t1 * sr)]
    if not ids or len(clip) < sr * 0.2:
        return float("inf")
    with torch.inference_mode():
        em, _ = model(torch.from_numpy(clip).unsqueeze(0))
        lp = torch.log_softmax(em, dim=-1)[0]
        loss = torch.nn.functional.ctc_loss(lp.unsqueeze(1), torch.tensor([ids]), torch.tensor([lp.size(0)]),
                                            torch.tensor([len(ids)]), blank=0, reduction="sum", zero_infinity=True)
    v = float(loss)
    return v if v > 0 else float("inf")
