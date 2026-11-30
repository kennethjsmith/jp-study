"""Read the episode's embedded ASS tracks: English dialogue and CC speaker tags."""
from __future__ import annotations

import json
import re
import subprocess

DIALOGUE_STYLES = re.compile(r"^(Main|Narrator|Flashbacks|Secondary|FlashbacksSecondary)", re.I)
SONG_STYLES = re.compile(r"(Lyrics|Karaoke)", re.I)


def ass_time(t: str) -> float:
    h, m, s = t.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def subtitle_tracks(mkv: str) -> list[dict]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
         "stream=index,codec_name:stream_tags=language,title", "-of", "json", mkv],
        capture_output=True, text=True, check=True).stdout
    return [{"index": s["index"], "codec": s.get("codec_name"), "lang": s.get("tags", {}).get("language", ""),
             "title": s.get("tags", {}).get("title", "")} for s in json.loads(out)["streams"]]


def read_ass(mkv: str, index: int) -> list[dict]:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", mkv, "-map", f"0:{index}", "-f", "ass", "-"],
                         capture_output=True, text=True, check=True).stdout
    events = []
    for line in raw.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        events.append({"start": ass_time(parts[1]), "end": ass_time(parts[2]), "style": parts[3],
                       "text": parts[9]})
    return events


DRAWING = re.compile(r"\\p[1-9]")


def is_drawing(raw: str) -> bool:
    """ASS vector drawings (sign typesetting) are stored as text like 'm 0 142 b 8 141.8 …'."""
    return bool(DRAWING.search(raw)) or bool(re.match(r"^(\{[^}]*\})*\s*m\s+-?\d", raw))


def clean(text: str) -> str:
    text = re.sub(r"\{[^}]*\}", "", text)
    return re.sub(r"\s+", " ", text.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")).strip()


def pick_track(tracks, lang, title_pat):
    for t in tracks:
        if t["lang"] == lang and t["codec"] in ("ass", "ssa", "subrip") and re.search(title_pat, t["title"], re.I):
            return t["index"]
    return None


def english_track(mkv: str):
    """The main English dialogue track: not signs/songs/forced/CC, and the one with the most lines."""
    tracks = [t for t in subtitle_tracks(mkv) if t["lang"] == "eng" and t["codec"] in ("ass", "ssa", "subrip", "mov_text")]
    if not tracks:
        return None
    exact = [t for t in tracks if t["title"].strip().lower() == "english"]
    if exact:
        return exact[0]["index"]
    clean_ = [t for t in tracks if not re.search(r"sign|song|forced|\bcc\b|sdh", t["title"], re.I)] or tracks
    if len(clean_) == 1:
        return clean_[0]["index"]
    return max(clean_, key=lambda t: len(read_ass(mkv, t["index"])))["index"]


def english_lines(mkv: str) -> list[dict]:
    idx = english_track(mkv)
    if idx is None:
        return []
    out = []
    events = read_ass(mkv, idx)
    styled = any(DIALOGUE_STYLES.match(e["style"]) for e in events)  # fansub styles vs plain SRT ("Default")
    for e in events:
        if styled and not DIALOGUE_STYLES.match(e["style"]):
            continue
        if not styled and (SONG_STYLES.search(e["style"]) or re.search(r"sign", e["style"], re.I)):
            continue
        # drop zero-size "your player doesn't support this" warnings and hidden lines
        if "\\fscx0" in e["text"] or "\\alpha&HFF&}" in e["text"][:20] or is_drawing(e["text"]):
            continue
        t = clean(e["text"])
        if t:
            out.append({"start": round(e["start"], 2), "end": round(e["end"], 2), "text": t,
                        "style": e["style"].split("-")[0]})
    out.sort(key=lambda x: x["start"])
    return out


def song_spans(mkv: str) -> list[tuple[float, float]]:
    tracks = subtitle_tracks(mkv)
    idx = pick_track(tracks, "eng", r"^english$")
    if idx is None:
        return []
    ev = [e for e in read_ass(mkv, idx) if SONG_STYLES.search(e["style"])]
    spans = []
    for e in sorted(ev, key=lambda e: e["start"]):
        if spans and e["start"] <= spans[-1][1] + 3:
            spans[-1][1] = max(spans[-1][1], e["end"])
        else:
            spans.append([e["start"], e["end"]])
    return [tuple(s) for s in spans]


NAME_TAG = re.compile(r"^\[([A-Z][A-Z0-9 .'\-]*?)(?:'S\b|'s\b)?(?:\s+[a-z].*)?\]$")
GENERIC = re.compile(r"\b(PIRATES?|BANDITS?|MEN|CREW|VILLAGERS?|CROWD|ALL|BOTH|EVERYONE|MARINES?|KIDS?|"
                     r"PEOPLE|MAN|WOMAN|BOY|GIRL|VOICE|SOLDIERS?)\b")


def cc_speaker_events(mkv: str) -> list[dict]:
    """CC events that name exactly one speaker: [{start, end, name, speech}]

    speech=False for tags like "[LUFFY laughs]" with no dialogue after them.
    """
    tracks = subtitle_tracks(mkv)
    idx = pick_track(tracks, "eng", r"\bcc\b|sdh|closed")
    if idx is None:
        return []
    out = []
    for e in read_ass(mkv, idx):
        if "\\fscx0" in e["text"]:
            continue
        body = re.sub(r"\{[^}]*\}", "", e["text"])
        lines = [l.strip() for l in re.split(r"\\N", body) if l.strip()]
        if not lines:
            continue
        m = NAME_TAG.match(lines[0])
        if not m or "," in lines[0] or " AND " in lines[0]:
            continue
        name = m.group(1).strip()
        speech = len(lines) > 1 and not lines[1].startswith("[")
        out.append({"start": e["start"], "end": e["end"], "name": name, "speech": speech,
                    "generic": bool(GENERIC.search(name)), "text": " ".join(lines[1:])})
    return out


def cc_lines(mkv: str) -> list[dict]:
    """Every CC event as plain text, keeping [NAME] / [sound] tags (context for transcription fixes)."""
    tracks = subtitle_tracks(mkv)
    idx = pick_track(tracks, "eng", r"\bcc\b|sdh|closed") or pick_track(tracks, "eng", r"^english$")
    if idx is None:
        return []
    out = []
    for e in read_ass(mkv, idx):
        if "\\fscx0" in e["text"] or SONG_STYLES.search(e["style"]) or is_drawing(e["text"]):
            continue
        t = clean(e["text"])
        if t:
            out.append({"start": e["start"], "end": e["end"], "text": t})
    return sorted(out, key=lambda x: x["start"])
