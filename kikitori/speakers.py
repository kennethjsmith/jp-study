"""Who's speaking: CC name tags as labeled voice samples + voice matching for the rest.

The CC track only names a speaker when it isn't obvious, so tagged lines are used as
anchors ("this is Luffy's voice"), and the rest are matched by voice embedding against a
voice bank that grows with every processed episode. Unsure lines stay uncolored.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
VOICES = ROOT / "data" / "voices"
CHARS = ROOT / "data" / "characters.json"           # example colors, in git: read, never written
MY_CHARS = ROOT / "data" / "characters.local.json"  # colors for your own shows' speakers (git-ignored), over CHARS

# Readable on video, distinct from each other; assigned in order to new characters.
PALETTE = ["#ff6b6b", "#ffb347", "#ff8fc8", "#7fd4ff", "#a6e36b", "#c9a0ff", "#ffe066", "#5ce1c6",
           "#ff9e7a", "#9fb4ff", "#e0c08a", "#8de0ff"]
FIXED = {"Narrator": "#d8dee9"}
MIN_SIM = 0.32     # cosine similarity to the best voice (calibrated by leave-one-out on CC-tagged lines)
MIN_MARGIN = 0.05  # ...and this much better than the second-best voice

_model = None


def _encoder():
    global _model
    if _model is None:
        from speechbrain.inference.speaker import EncoderClassifier
        _model = EncoderClassifier.from_hparams(source="speechbrain/spkrec-ecapa-voxceleb",
                                                savedir=str(ROOT / "data" / "models" / "ecapa"),
                                                run_opts={"device": "cpu"})
    return _model


def embed_lines(lines, vocals: Path, wd: Path) -> np.ndarray:
    cache = wd / "embeddings.npz"
    key = np.array([[l["start"], l["end"]] for l in lines])
    if cache.exists():
        z = np.load(cache)
        if z["key"].shape == key.shape and np.allclose(z["key"], key):
            return z["emb"]
    import soundfile as sf
    import torch
    audio, sr = sf.read(str(vocals), dtype="float32")
    enc = _encoder()
    embs = []
    for l in lines:
        a, b = int(l["start"] * sr), int(l["end"] * sr)
        if b - a < sr * 0.8:  # pad short lines with surrounding audio
            mid = (a + b) // 2
            a, b = max(0, mid - int(sr * 0.4)), mid + int(sr * 0.4)
        clip = torch.from_numpy(audio[a:b]).unsqueeze(0)
        with torch.no_grad():
            e = enc.encode_batch(clip).squeeze().numpy()
        embs.append(e / (np.linalg.norm(e) + 1e-9))
    embs = np.array(embs)
    np.savez(cache, key=key, emb=embs)
    return embs


def overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def _jp_name(label: str, show: str) -> str:
    """Japanese subtitle speaker tag -> the name used for colors (English name if we know it)."""
    names = json.load(open(ROOT / "data" / "names.json", encoding="utf-8")).get(show, {})
    rev = {v: k for k, v in names.items()}
    return rev.get(label, label)


def anchors(lines, cc, english, show=""):
    """Line index -> name, from CC tags, Japanese subtitle speaker tags, and Narrator-styled English lines."""
    out = {}
    for i, l in enumerate(lines):
        if l.get("ref_spk"):
            out[i] = _jp_name(l["ref_spk"], show)
            continue
        dur = max(l["end"] - l["start"], 0.05)
        for e in english:
            if e.get("style", "").startswith("Narrator") and overlap(l["start"], l["end"], e["start"], e["end"]) / dur > 0.5:
                out[i] = "Narrator"
        for e in cc:
            if e["speech"] and not e["generic"] and overlap(l["start"], l["end"], e["start"], e["end"]) / dur > 0.5:
                out[i] = e["name"].title()
    return out


def _bank_path(show):
    return VOICES / f"{show}.json"


def load_bank(show):
    p = _bank_path(show)
    return json.load(open(p)) if p.exists() else {}


def save_bank(show, bank):
    VOICES.mkdir(parents=True, exist_ok=True)
    json.dump(bank, open(_bank_path(show), "w"))


def classify(emb, bank_embs: dict[str, np.ndarray]):
    if not bank_embs:
        return None, 0, 0
    names = list(bank_embs)
    # similarity to each character = mean of the top-5 most similar samples (robust to odd samples)
    sims = []
    for n in names:
        s = bank_embs[n] @ emb
        sims.append(float(np.mean(np.sort(s)[-5:])))
    order = np.argsort(sims)[::-1]
    best, second = sims[order[0]], (sims[order[1]] if len(sims) > 1 else -1)
    return names[order[0]], best, best - second


def assign(lines, cc, vocals: Path, wd: Path, show: str, english=None, episode=""):
    english = english or []
    if not lines:
        return
    embs = embed_lines(lines, vocals, wd)
    anch = anchors(lines, cc, english, show)
    bank = load_bank(show)
    # replace this episode's samples in the bank, then build per-character matrices
    for name in list(bank):
        bank[name] = [s for s in bank[name] if s["ep"] != episode]
    for i, name in anch.items():
        if name == "Narrator":
            continue
        bank.setdefault(name, []).append({"ep": episode, "t": lines[i]["start"], "e": embs[i].round(5).tolist()})
    bank = {k: v for k, v in bank.items() if v}
    save_bank(show, bank)
    mats = {n: np.array([s["e"] for s in v]) for n, v in bank.items() if len(v) >= 3}
    for i, l in enumerate(lines):
        if i in anch:
            l["spk"] = anch[i]
            l["spk_src"] = "cc"
            continue
        if l.get("song"):
            continue
        name, sim, margin = classify(embs[i], mats)
        if name and sim >= MIN_SIM and margin >= MIN_MARGIN:
            l["spk"] = name
            l["spk_src"] = "voice"
            l["spk_conf"] = round(sim, 2)
    _ensure_colors(show, {l["spk"] for l in lines if l.get("spk")})


def _read(path) -> dict:
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ensure_colors(show, names):
    """Give speakers without a color one, saved in MY_CHARS so the tracked example file never changes."""
    colors = palette(show)
    mine = _read(MY_CHARS)
    added = False
    for n in sorted(names):
        if n not in colors:
            used = set(colors.values())
            colors[n] = FIXED.get(n) or next((c for c in PALETTE if c not in used), PALETTE[len(colors) % len(PALETTE)])
            mine.setdefault(show, {})[n] = colors[n]
            added = True
    if added:
        MY_CHARS.parent.mkdir(parents=True, exist_ok=True)
        json.dump(mine, open(MY_CHARS, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def palette(show):
    """A show's speaker colors: the examples in CHARS, with yours from MY_CHARS on top."""
    return {**_read(CHARS).get(show, {}), **_read(MY_CHARS).get(show, {})}


def evaluate(lines, cc, vocals, wd, show, english):
    """Leave-one-out check: how often does voice matching agree with the CC label?"""
    embs = embed_lines(lines, vocals, wd)
    anch = {i: n for i, n in anchors(lines, cc, english).items() if n != "Narrator"}
    idx = list(anch)
    res = []
    for i in idx:
        mats = {}
        for j in idx:
            if j != i:
                mats.setdefault(anch[j], []).append(embs[j])
        mats = {n: np.array(v) for n, v in mats.items() if len(v) >= 3}
        name, sim, margin = classify(embs[i], mats)
        res.append((anch[i], name, sim, margin))
    return res
