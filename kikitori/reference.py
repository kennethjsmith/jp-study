"""Japanese subtitle files as a reference for the speech recognition.

Subtitles have the right kanji and names, but they can be condensed and their timing is only
line-level. Whisper hears what's actually said and gives good timing, but mishears.
So each stretch of speech is compared both ways against the audio (MMS CTC likelihood) and the
subtitle text wins unless it clearly doesn't match the sounds (condensed / paraphrased lines).
Lines Whisper missed entirely are added from the subtitles.
"""
from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from pathlib import Path

from . import subs

TEXT_CODECS = ("ass", "ssa", "subrip", "mov_text", "webvtt")
SIDECAR_SUFFIXES = (".ja", ".jp", ".jpn", ".japanese")


# ------------------------------------------------------------------ finding + reading the subtitles

def find_reference(mkv: Path) -> dict | None:
    """Embedded Japanese text subtitles (CC/SDH preferred: they name speakers), or a sidecar file."""
    tracks = [t for t in subs.subtitle_tracks(str(mkv)) if t["lang"] in ("jpn", "ja") and t["codec"] in TEXT_CODECS
              and not re.search(r"forced|sign|song", t["title"], re.I)]
    if tracks:
        cc = [t for t in tracks if re.search(r"\bcc|sdh|聴覚", t["title"], re.I)]
        pick = cc[0] if cc else max(tracks, key=lambda t: len(subs.read_ass(str(mkv), t["index"])))
        return {"kind": "embedded", "index": pick["index"], "title": pick["title"] or "Japanese"}
    for f in sorted(mkv.parent.glob(mkv.stem + ".*")):
        stem_rest = f.name[len(mkv.stem):].lower()
        if f.suffix.lower() in (".srt", ".ass", ".ssa", ".vtt") and any(stem_rest.startswith(s + ".") for s in SIDECAR_SUFFIXES):
            return {"kind": "sidecar", "path": str(f), "title": f.name}
    return None


def _read_file(path: str) -> list[dict]:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "ass", "-"], capture_output=True, text=True,
                         check=True).stdout
    out = []
    for line in raw.splitlines():
        if line.startswith("Dialogue:"):
            p = line.split(",", 9)
            out.append({"start": subs.ass_time(p[1]), "end": subs.ass_time(p[2]), "style": p[3], "text": p[9]})
    return out


PAREN = re.compile(r"[（(]([^）)]{1,30})[）)]")
INVISIBLE = re.compile(r"[​-‏‪-‮⁦-⁩﻿]")


def _clean(s: str) -> str:
    s = INVISIBLE.sub("", s)
    s = unicodedata.normalize("NFKC", s)
    s = PAREN.sub("", s)                       # sound descriptions / leftover speaker tags
    s = re.sub(r"^[^（(]*?[）)]", "", s)          # tail of a tag that started on another line
    s = re.sub(r"[♪♫～〜~⸺―—➡→≪≫<>《》〝〞]", "", s)
    s = re.sub(r"\.{2,}|…+", "…", s)
    s = re.sub(r"[“”\"]", "", s)
    s = s.replace("!", "！").replace("?", "？")
    s = re.sub(r"\s+", " ", s).strip(" 　-‐")
    return s


def read_reference(mkv: Path, ref: dict) -> list[dict]:
    """[{start, end, text, spk}] utterances; two-speaker '-A / -B' events are split in two."""
    events = subs.read_ass(str(mkv), ref["index"]) if ref["kind"] == "embedded" else _read_file(ref["path"])
    out = []
    for e in events:
        raw = re.sub(r"\{[^}]*\}", "", e["text"])
        flat = INVISIBLE.sub("", raw.replace("\\N", "")).strip()
        if subs.is_drawing(e["text"]) or re.fullmatch(r"[“〝\[［].*[”〞\]］]", flat):
            continue  # vector drawings, and fully quoted lines = on-screen text (signs), not speech
        lines = [INVISIBLE.sub("", l).strip() for l in raw.split("\\N") if l.strip()]
        # a speaker tag wrapped across lines: （ポコロコの母 / さん）… -> rejoin before parsing
        while len(lines) > 1 and lines[0].count("（") + lines[0].count("(") > lines[0].count("）") + lines[0].count(")"):
            lines[0:2] = [lines[0] + lines[1]]
        dashed = len(lines) > 1 and all(re.match(r"^[-‐－]", l) for l in lines)
        parts = lines if dashed else [" ".join(lines)]
        texts = []
        for part in parts:
            part = re.sub(r"^[-‐－]\s*", "", part)
            m = re.match(r"^[（(]([^）)]{1,20})[）)]\s*", part)
            spk = m.group(1) if m else None
            body = _clean(part[m.end():] if m else part)
            if body and re.search(r"[぀-ヿ一-鿿]", body):
                texts.append((spk, body))
        if not texts:
            continue
        total = sum(len(t) for _, t in texts)
        t0 = e["start"]
        for spk, body in texts:  # split two-speaker events by text length
            dur = (e["end"] - e["start"]) * len(body) / total
            out.append({"start": round(t0, 3), "end": round(t0 + dur, 3), "text": body, "spk": spk})
            t0 += dur
    out.sort(key=lambda x: x["start"])
    # the same line listed twice (e.g. once per position on screen) -> keep one
    dedup = []
    for u in out:
        if dedup and u["text"] == dedup[-1]["text"] and u["start"] < dedup[-1]["end"] + 0.5:
            dedup[-1]["end"] = max(dedup[-1]["end"], u["end"])
            continue
        dedup.append(u)
    return dedup


# ------------------------------------------------------------------ merging with the recognition

def fits(nll_heard: float, nll_subs: float) -> bool:
    """Is the subtitle text a plausible transcript of this audio?

    Subtitles are trusted more than recognition (right kanji, names, interjections Whisper drops),
    so they get a generous margin; condensed or misplaced lines leave real speech unexplained and
    score several times worse.
    """
    return nll_subs <= 1.6 * nll_heard + 6.0


def _text(chars):
    return "".join(c["ch"] for c in chars)


def merge(line_chars: list[list[dict]], ref: list[dict], vocals: Path, log=print) -> tuple[list[dict], dict]:
    """Returns ([{chars, src, spk}], stats). src: 'subs' (subtitle text, verified), 'speech', 'subs-only'."""
    import soundfile as sf

    from .align import ctc_nll
    from .correct import retime
    from .pipeline import homophone_fix

    audio, sr = sf.read(str(vocals), dtype="float32")
    # union overlapping whisper lines (w) and subtitle utterances (r) into blocks
    items = [("w", i, cs[0]["start"], cs[-1]["end"]) for i, cs in enumerate(line_chars)] + \
            [("r", i, u["start"], u["end"]) for i, u in enumerate(ref)]
    items.sort(key=lambda x: x[2])
    blocks, cur, cur_end = [], [], -1.0
    for it in items:
        if cur and it[2] > cur_end - 0.15:  # no overlap (allowing 150 ms of slop) -> new block
            blocks.append(cur)
            cur = []
        cur.append(it)
        cur_end = max(cur_end, it[3]) if len(cur) > 1 else it[3]
    if cur:
        blocks.append(cur)

    out, stats = [], {"subs": 0, "speech": 0, "subs_only": 0, "kept_speech_over_subs": 0, "chars_changed": 0,
                      "chars_total": 0, "rejected": []}
    for b in blocks:
        ws = [line_chars[i] for k, i, *_ in b if k == "w"]
        rs = [ref[i] for k, i, *_ in b if k == "r"]
        if ws and not rs:
            out += [{"chars": cs, "src": "speech", "spk": None} for cs in ws]
            stats["speech"] += len(ws)
            continue
        if rs and not ws:
            for u in rs:
                n = len(u["text"])
                d = max(u["end"] - u["start"], 0.2)
                chars = [{"ch": ch, "start": u["start"] + d * k / n, "end": u["start"] + d * (k + 1) / n, "p": 0.5}
                         for k, ch in enumerate(u["text"])]
                out.append({"chars": chars, "src": "subs-only", "spk": u["spk"]})
                stats.setdefault("added", []).append({"t": u["start"], "subs": u["text"]})
            stats["subs_only"] += len(rs)
            continue
        wchars = [c for cs in ws for c in cs]
        W, S = _text(wchars), "".join(u["text"] for u in rs)
        t0 = min(wchars[0]["start"], rs[0]["start"]) - 0.3
        t1 = max(wchars[-1]["end"], rs[-1]["end"]) + 0.3
        nw, ns = ctc_nll(audio, sr, t0, t1, W), ctc_nll(audio, sr, t0, t1, S)
        same = re.sub(r"[\s、。！？…・]", "", W) == re.sub(r"[\s、。！？…・]", "", S)
        trust = same or homophone_fix(W, S) or fits(nw, ns)
        if not trust and len(rs) > 1:
            # one condensed line can sink the whole group: judge each subtitle line on its own,
            # against the recognized characters that fall in its time span
            wpos = _map_positions(W, S)
            a = 0
            for k, u in enumerate(rs):
                b = a + len(u["text"])
                part = wchars[wpos[a]:wpos[b]] if k + 1 < len(rs) else wchars[wpos[a]:]
                out += _decide(part, [u], audio, sr, stats, ctc_nll, retime, homophone_fix)
                a = b
            continue
        if not trust:
            out += [{"chars": cs, "src": "speech", "spk": None} for cs in ws]
            stats["kept_speech_over_subs"] += 1
            stats["rejected"].append({"t": round(t0 + 0.3, 2), "speech": W, "subs": S, "nll_speech": round(nw, 1),
                                      "nll_subs": round(ns, 1)})
            continue
        # subtitle text, with Whisper's timing carried over character by character
        timed = retime(wchars, S)
        import difflib
        sm = difflib.SequenceMatcher(None, W, S, autojunk=False)
        diff = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")
        stats["chars_changed"] += diff
        if diff and not same:
            stats.setdefault("fixed", []).append({"t": round(t0 + 0.3, 2), "heard": W, "subs": S})
        stats["chars_total"] += len(S)
        pos = 0
        for u in rs:
            seg = timed[pos:pos + len(u["text"])]
            pos += len(u["text"])
            if seg:
                out.append({"chars": seg, "src": "subs", "spk": u["spk"]})
        stats["subs"] += len(rs)
    out.sort(key=lambda x: x["chars"][0]["start"])
    return out, stats


def _map_positions(W: str, S: str) -> list[int]:
    """For each position in S (0..len(S)), the matching position in W (text alignment)."""
    import difflib
    pos = [0] * (len(S) + 1)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, W, S, autojunk=False).get_opcodes():
        for j in range(j1, j2 + 1):
            pos[j] = i1 + round((i2 - i1) * (j - j1) / max(1, j2 - j1))
    return pos


def _decide(wchars, rs, audio, sr, stats, ctc_nll, retime, homophone_fix):
    """Single subtitle line vs the recognized characters in its span."""
    u = rs[0]
    if not wchars:
        return [{"chars": [{"ch": ch, "start": u["start"] + (u["end"] - u["start"]) * k / len(u["text"]),
                            "end": u["start"] + (u["end"] - u["start"]) * (k + 1) / len(u["text"]), "p": 0.5}
                           for k, ch in enumerate(u["text"])], "src": "subs-only", "spk": u["spk"]}]
    W, S = _text(wchars), u["text"]
    t0 = min(wchars[0]["start"], u["start"]) - 0.3
    t1 = max(wchars[-1]["end"], u["end"]) + 0.3
    nw, ns = ctc_nll(audio, sr, t0, t1, W), ctc_nll(audio, sr, t0, t1, S)
    if homophone_fix(W, S) or fits(nw, ns):
        import difflib
        stats["subs"] += 1
        stats["chars_total"] += len(S)
        diff = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in
                   difflib.SequenceMatcher(None, W, S, autojunk=False).get_opcodes() if op != "equal")
        stats["chars_changed"] += diff
        if diff:
            stats.setdefault("fixed", []).append({"t": round(t0 + 0.3, 2), "heard": W, "subs": S})
        return [{"chars": retime(wchars, S), "src": "subs", "spk": u["spk"]}]
    stats["kept_speech_over_subs"] += 1
    stats["rejected"].append({"t": round(t0 + 0.3, 2), "speech": W, "subs": S, "nll_speech": round(nw, 1),
                              "nll_subs": round(ns, 1)})
    return [{"chars": wchars, "src": "speech", "spk": None}]


def save_report(wd: Path, stats: dict, ref: dict):
    json.dump({"reference": ref, **stats}, open(wd / "reference.json", "w", encoding="utf-8"), ensure_ascii=False,
              indent=1)
