"""Fix Whisper mishearings with a local LLM (LM Studio), using the English CC as context.

Only conservative edits are kept: a correction that rewrites too much of a line is rejected,
and character timings are carried over from the original text (difflib alignment).
"""
from __future__ import annotations

import difflib
import json
import re
import urllib.request

LMSTUDIO = "http://localhost:1234/v1/chat/completions"
MODEL = "qwen"

SYSTEM = """You fix speech-recognition errors in Japanese anime subtitles.
You get numbered Japanese lines (automatic transcription of the Japanese audio), the English closed captions for the same moments, and a character name list.
Fix only clear mishearings: wrong kanji for the same sound (後悔→航海 when they talk about sailing), misheard names (マキナ→マキノ), garbled words that the English shows the meaning of (嘘すけ→嘘つけ, 何がたま→なあお頭).
Rules:
- Keep it exactly as spoken: casual speech, contractions, rough endings (ねえ, じゃねえか, てめえ) stay as they are.
- Never translate or paraphrase, never add words that weren't said, never "improve" grammar.
- Write character names as in the name list.
- If a line is fine, leave it out.
Reply with JSON only: {"fixes": {"<line number>": "<corrected line>"}}"""


def _ask(prompt: str) -> dict:
    body = json.dumps({"model": MODEL, "temperature": 0.1, "max_tokens": 12000,
                       "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(LMSTUDIO, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        content = json.load(r)["choices"][0]["message"]["content"]
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
    m = re.search(r"\{.*\}", content, re.S)
    return json.loads(m.group(0)).get("fixes", {}) if m else {}


def available() -> bool:
    try:
        with urllib.request.urlopen("http://localhost:1234/v1/models", timeout=3) as r:
            return any(m["id"] == MODEL for m in json.load(r)["data"])
    except Exception:
        return False


def retime(chars: list[dict], new_text: str) -> list[dict]:
    """Move per-character timings from the old text onto the corrected text."""
    old = "".join(c["ch"] for c in chars)
    out = []
    sm = difflib.SequenceMatcher(None, old, new_text, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                out.append({**chars[i1 + k], "ch": new_text[j1 + k]})
        elif op in ("replace", "insert"):
            if i2 > i1:
                t0, t1 = chars[i1]["start"], chars[i2 - 1]["end"]
            else:  # pure insertion: squeeze between neighbours
                t0 = chars[i1 - 1]["end"] if i1 > 0 else chars[0]["start"]
                t1 = chars[i1]["start"] if i1 < len(chars) else chars[-1]["end"]
                if t1 <= t0:
                    t1 = t0 + 0.05
            n = j2 - j1
            for k in range(n):
                out.append({"ch": new_text[j1 + k], "start": t0 + (t1 - t0) * k / n,
                            "end": t0 + (t1 - t0) * (k + 1) / n, "p": 0.5})
        # delete: drop chars
    return out


def correct_lines(line_chars: list[list[dict]], english_cc: list[dict], names: list[str], log=print,
                  ranges: list | None = None) -> tuple[list, list, list]:
    """Returns (new line_chars, change log, line ranges that still failed). `ranges` limits which lines are sent."""
    from concurrent.futures import ThreadPoolExecutor
    changes = []
    out = [list(cs) for cs in line_chars]
    texts = ["".join(c["ch"] for c in cs) for cs in line_chars]
    CH = 24

    def ask_range(lo, hi):
        """Fixes for lines lo..hi-1; a failed batch is retried as two halves. Returns (fixes, failed ranges)."""
        idx = range(lo, hi)
        t0 = line_chars[lo][0]["start"] - 2
        t1 = line_chars[hi - 1][-1]["end"] + 2
        en = [f"[{e['start']:.1f}s] {e['text']}" for e in english_cc if e["end"] >= t0 and e["start"] <= t1]
        jp = [f"{i}. [{line_chars[i][0]['start']:.1f}s] {texts[i]}" for i in idx]
        prompt = (f"Character names: {'、'.join(names)}\n\nEnglish captions:\n" + "\n".join(en) +
                  "\n\nJapanese lines:\n" + "\n".join(jp))
        try:
            return _ask(prompt), []
        except Exception as e:
            if hi - lo > 6:
                log(f"  lines {lo}-{hi - 1}: {e}; retrying in two halves")
                mid = (lo + hi) // 2
                f1, bad1 = ask_range(lo, mid)
                f2, bad2 = ask_range(mid, hi)
                return {**f1, **f2}, bad1 + bad2
            log(f"  lines {lo}-{hi - 1} failed: {e} (kept as transcribed)")
            return {}, [[lo, hi]]

    if ranges is None:
        ranges = [[s, min(s + CH, len(texts))] for s in range(0, len(texts), CH)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda r: (range(*r), *ask_range(*r)), ranges))
    failed = [bad for _, _, bads in results for bad in bads]
    for idx, fixes, _ in results:
        for k, new in fixes.items():
            try:
                i = int(str(k).strip(". "))
            except ValueError:
                continue
            if i not in idx or not isinstance(new, str):
                continue
            new = re.sub(r"^\[\d+(\.\d+)?s\]\s*", "", new.strip())
            old = texts[i]
            if not new or new == old:
                continue
            ratio = difflib.SequenceMatcher(None, old, new).ratio()
            if ratio < 0.5 or abs(len(new) - len(old)) > max(4, len(old) * 0.5):
                changes.append({"i": i, "old": old, "new": new, "kept": False})
                continue
            out[i] = retime(line_chars[i], new)
            changes.append({"i": i, "old": old, "new": new, "kept": True})
    return out, changes, failed
