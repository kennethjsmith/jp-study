"""Opening and ending songs: the same recording in every episode, so their lyrics are worked out once per show.

Releases often leave the songs unsubtitled (Netflix does), so their lyrics would come only from speech
recognition on singing, which drops and mishears lines differently in every episode. Instead:
- each song is found by its audio, identical in every episode wherever the cold open puts it
  (a log-mel fingerprint, matched by cross-correlation);
- new songs are discovered as long stretches of audio two episodes of a show share, minus dialogue (recaps);
- a song is transcribed from the separated vocals of each episode it plays in (up to MAX_TAKES); the takes are
  lined up by time (so a line any take heard stays) and the local LLM settles each line's words, choruses alike;
- the lyrics are translated once, and every episode gets the same timed lyrics and English.

Songs live in data/songs/<show>/<id>.json with a <id>.npy fingerprint. To correct a line, edit its "text" and/or
"english" there and set "locked": true (so new episodes don't re-merge over the edits); then
`python -m kikitori.songs apply "<show>"` rebuilds the edited lines' readings and timing and updates every episode.

CLI: python -m kikitori.songs scan "<show>"    find songs in already processed episodes and apply them
                                                (--force: re-merge and re-translate the lyrics too)
     python -m kikitori.songs apply "<show>"   re-apply the stored songs (after editing a song file)
     python -m kikitori.songs list
"""
from __future__ import annotations

import copy
import difflib
import json
import re
import subprocess
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SONGS = ROOT / "data" / "songs"
WORK = ROOT / "work"
LIBRARY = ROOT / "library"
FPS = 50          # fingerprint frames per second
CHUNK = 3 * FPS   # stretch of fingerprint matched at a time
MIN_SONG = 40     # seconds of audio two episodes share before it counts as a song
MAX_TAKES = 4     # episodes transcribed per song


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# ------------------------------------------------------------------ fingerprints

def fingerprint(wd: Path) -> np.ndarray:
    """Log-mel frames (FPS per second, 32 bands), each centred and unit length: the shape of the sound,
    independent of loudness. Cached in work/<episode>/fingerprint.npy."""
    cache = wd / "fingerprint.npy"
    if cache.exists():
        return np.load(cache).astype(np.float32)
    import torch
    import torchaudio
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(wd / "audio_full.wav"), "-ac", "1", "-ar", "8000",
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    x = torch.from_numpy(np.frombuffer(raw, np.float32).copy())
    m = torchaudio.transforms.MelSpectrogram(8000, n_fft=512, hop_length=8000 // FPS, n_mels=32)(x).T.numpy()
    m = np.log(m + 1e-6)
    m -= m.mean(1, keepdims=True)
    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
    np.save(cache, m.astype(np.float16))
    return m.astype(np.float32)


class _Search:
    """Best match of a CHUNK of fingerprint inside a whole episode's (FFT cross-correlation, 1.0 = identical)."""

    def __init__(self, E: np.ndarray):
        self.m = len(E)
        self.n = 1 << int(np.ceil(np.log2(self.m + CHUNK)))
        self.Ef = np.fft.rfft(E, self.n, axis=0)

    def best(self, C: np.ndarray) -> tuple[int, float]:
        L = len(C)
        c = np.fft.irfft((self.Ef * np.fft.rfft(C[::-1], self.n, axis=0)).sum(1), self.n)[L - 1:self.m] / L
        i = int(c.argmax())
        return i, float(c[i])


def _extent(A: np.ndarray, B: np.ndarray, off: int, seed: int | None = None, thr: float = 0.6):
    """Frames a..b of A that match B shifted by `off` (A[i] ~ B[i + off]), as one run bridging gaps under 3 s
    (dialogue over the music). The run containing `seed`, else the longest. None if nothing matches."""
    i0, i1 = max(0, -off), min(len(A), len(B) - off)
    if i1 - i0 < FPS:
        return None
    s = np.zeros(len(A))
    s[i0:i1] = (A[i0:i1] * B[i0 + off:i1 + off]).sum(1)
    good = np.flatnonzero(np.convolve(s, np.ones(FPS) / FPS, "same") > thr)
    if not len(good):
        return None
    runs, start, prev = [], good[0], good[0]
    for i in good[1:]:
        if i - prev > 3 * FPS:
            runs.append((start, prev + 1))
            start = i
        prev = i
    runs.append((int(start), int(prev + 1)))
    if seed is not None:
        for a, b in runs:
            if a <= seed < b:
                return a, b
    return max(runs, key=lambda r: r[1] - r[0])


def locate(song_fp: np.ndarray, search: _Search, ep_fp: np.ndarray):
    """Where a song plays in an episode: (t, a, b) = song second 0 is at episode second t, and seconds a..b
    of the song are there. None if it isn't."""
    if len(song_fp) < 2 * CHUNK:
        return None
    votes = []
    for p in np.linspace(0, len(song_fp) - CHUNK, 8).astype(int):
        i, score = search.best(song_fp[p:p + CHUNK])
        if score > 0.85:
            votes.append(i - p)
    if len(votes) < 2:
        return None
    off = max(votes, key=lambda v: sum(abs(v - u) <= 2 for u in votes))
    if sum(abs(off - u) <= 2 for u in votes) < 2:
        return None
    ext = _extent(song_fp, ep_fp, off)
    if not ext or ext[1] - ext[0] < 10 * FPS:
        return None
    return round(off / FPS, 2), round(ext[0] / FPS, 2), round(ext[1] / FPS, 2)


def shared_stretches(A: np.ndarray, B: np.ndarray, skip=(), step: int = 2 * FPS):
    """Stretches of A (at least MIN_SONG long) whose audio also plays somewhere in B: [(a, b, off)] in frames."""
    search = _Search(B)
    hits = []
    for a in range(0, len(A) - CHUNK, step):
        if any(lo <= a < hi for lo, hi in skip):
            hits.append(None)
            continue
        i, score = search.best(A[a:a + CHUNK])
        hits.append((a, i - a) if score > 0.8 else None)
    out, run = [], []
    for h in hits + [None]:
        if h and run and abs(h[1] - run[-1][1]) <= 2:
            run.append(h)
            continue
        if len(run) * step >= MIN_SONG * FPS:
            off = run[len(run) // 2][1]
            ext = _extent(A, B, off, seed=run[len(run) // 2][0])
            if ext:
                out.append((ext[0], ext[1], off))
        run = [h] if h else []
    return out


# ------------------------------------------------------------------ the song store

def load_songs(show: str) -> list[dict]:
    d = SONGS / _slug(show)
    songs = []
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        s = json.load(open(f, encoding="utf-8"))
        s["fp"] = np.load(f.with_suffix(".npy")).astype(np.float32)
        songs.append(s)
    return songs


def save_song(song: dict):
    d = SONGS / _slug(song["show"])
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / f"{song['id']}.npy", song["fp"].astype(np.float16))
    body = {k: v for k, v in song.items() if k != "fp"}
    json.dump(body, open(d / f"{song['id']}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def _episodes(show: str) -> list[dict]:
    """Processed episodes of a show that still have their audio in work/: [{id, season, episode}]."""
    out = []
    for f in LIBRARY.glob("*.json"):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except ValueError:
            continue
        if d.get("show") == show and (WORK / d["id"] / "audio_full.wav").exists():
            out.append({"id": d["id"], "season": d.get("season", 0), "episode": d.get("episode", 0)})
    return sorted(out, key=lambda e: (e["season"], e["episode"]))


DIALOGUE = ("subs", "subs-only")


def _dialogue(lines: list[dict]) -> list[tuple[float, float]]:
    """When lines came from dialogue subtitles: speech, never lyrics (and it stays, even over a song)."""
    return [(l["start"], l["end"]) for l in lines if l.get("src") in DIALOGUE]


def _episode_dialogue(slug: str, current: dict | None = None) -> list[tuple[float, float]]:
    lines = (current or {}).get(slug)
    if lines is None:
        doc = _library_doc(slug)
        lines = doc["lines"] if doc else []
    return _dialogue(lines)


def _clear_stretch(talk, lo: float, hi: float, pad: float = 0.3) -> tuple[float, float]:
    """The longest part of lo..hi without dialogue. Audio two episodes share can start with a recap of the
    last episode, and a song's intro can start under the cold open's last lines."""
    cur, best = lo, (lo, lo)
    for s, e in sorted((max(lo, s - pad), min(hi, e + pad)) for s, e in talk if e > lo and s < hi):
        if s - cur > best[1] - best[0]:
            best = (cur, s)
        cur = max(cur, e)
    return (cur, hi) if hi - cur > best[1] - best[0] else best


def _overlaps(a: float, b: float, spans, min_s: float = 0.2) -> bool:
    return any(min(b, e) - max(a, s) > min_s for s, e in spans)


def register(slug: str, show: str, lines: list[dict], log=print) -> dict:
    """Find the show's known songs in this episode and discover new ones (shared with a neighbouring episode).
    Records where each plays in song["seen"]. Returns {song id: (t, a, b)} for this episode."""
    fp = fingerprint(WORK / slug)
    songs = load_songs(show)
    search = _Search(fp)
    found = {}
    for s in songs:
        occ = locate(s["fp"], search, fp)
        if occ:
            found[s["id"]] = occ
            if s["seen"].get(slug) != list(occ):
                s["seen"][slug] = list(occ)
                save_song(s)
    # long stretches without subtitles or song lines yet: maybe a song we haven't met
    covered = [(occ[0] + occ[1], occ[0] + occ[2]) for occ in found.values()]
    if not _unexplained_stretch(lines, covered):
        return found
    m = re.search(r"-s(\d+)e(\d+)$", slug)  # this episode may not be in the library yet
    this = {"season": int(m[1]), "episode": int(m[2])} if m else {"season": 0, "episode": 0}
    others = sorted((e for e in _episodes(show) if e["id"] != slug),
                    key=lambda e: (e["season"] != this["season"], abs(e["episode"] - this["episode"])))
    skip = [(int(a * FPS), int(b * FPS)) for a, b in covered]
    for other in others[:2]:
        ofp = fingerprint(WORK / other["id"])
        for a0, b0, off in shared_stretches(fp, ofp, skip):
            skip.append((a0, b0))
            lo, hi = _clear_stretch(_dialogue(lines), a0 / FPS, b0 / FPS)
            if hi - lo < MIN_SONG:
                continue  # mostly dialogue both episodes have: a recap
            a, b = int(round(lo * FPS)), int(round(hi * FPS))
            kind = "opening" if (lo + hi) / 2 < 0.4 * len(fp) / FPS else "ending"
            n = 1 + sum(s["kind"] == kind for s in songs)
            song = {"id": f"{kind}-{n}", "show": show, "kind": kind, "duration": round(hi - lo, 2),
                    "locked": False, "seen": {}, "takes": [], "merged": None, "lines": [], "fp": fp[a:b].copy()}
            song["seen"][slug] = [round(lo, 2), 0.0, song["duration"]]
            song["seen"][other["id"]] = [round((a + off) / FPS, 2), 0.0, song["duration"]]
            songs.append(song)
            save_song(song)
            found[song["id"]] = tuple(song["seen"][slug])
            log(f"  new song: {song['id']} ({hi - lo:.0f}s at {int(lo) // 60}:{lo % 60:04.1f}, also in {other['id']})")
        if len(found) > len(covered):
            break
    return found


def _unexplained_stretch(lines: list[dict], covered) -> bool:
    """Six or more lines in a row, over 30 s, that only speech recognition heard (no subtitles), outside known songs."""
    run = []
    for l in lines + [{"src": "end", "start": 1e9, "end": 1e9}]:
        mid = (l["start"] + l["end"]) / 2
        if l.get("src") == "speech" and not any(lo <= mid <= hi for lo, hi in covered):
            run.append(l)
            continue
        if len(run) >= 6 and run[-1]["end"] - run[0]["start"] > 30:
            return True
        run = []
    return False


# ------------------------------------------------------------------ lyrics

def _take(song: dict, slug: str, talk=(), log=print) -> list[list[dict]]:
    """Whisper on one episode's separated vocals during the song: lines of {ch, start, end, p}, in song time,
    leaving out moments the episode has dialogue subtitles for (`talk`, episode times)."""
    t = song["seen"][slug][0]
    return [cs for cs in _whisper_take(song, slug, log) if not _overlaps(cs[0]["start"] + t, cs[-1]["end"] + t, talk, 0.0)]


def _whisper_take(song: dict, slug: str, log=print) -> list[list[dict]]:
    t, a, b = song["seen"][slug]
    wd = WORK / slug
    cache = wd / "songs" / f"{song['id']}.json"
    key = [t, a, b]
    if cache.exists():
        c = json.load(open(cache, encoding="utf-8"))
        if c.get("key") == key:
            return c["lines"]
    import tempfile

    import mlx_whisper
    import soundfile as sf

    from .pipeline import WHISPER_MODEL, split_lines, whisper_chars
    log(f"  transcribing {song['id']} in {slug}")
    audio, sr = sf.read(str(wd / "vocals.wav"), dtype="float32")
    t0, t1 = max(0.0, t + a - 0.3), t + b + 0.3
    with tempfile.NamedTemporaryFile(suffix=".wav") as f:
        sf.write(f.name, audio[int(t0 * sr):int(t1 * sr)], sr)
        r = mlx_whisper.transcribe(f.name, path_or_hf_repo=WHISPER_MODEL, language="ja", word_timestamps=True,
                                   condition_on_previous_text=False, hallucination_silence_threshold=2.0)
    shift = t0 - t
    lines = [[{**c, "start": round(c["start"] + shift, 3), "end": round(c["end"] + shift, 3)} for c in cs]
             for cs in split_lines(whisper_chars(r))]
    cache.parent.mkdir(exist_ok=True)
    json.dump({"key": key, "lines": lines}, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
    return lines


PICK = """You get the lyrics of an anime theme song as speech recognition heard them in several episodes (the same recording each time), grouped into numbered lines by when they're sung, with each episode's reading of the line. Recognition on singing mishears words, and some episodes missed some lines.
For every numbered line, write what is most likely actually sung:
- take the reading most episodes support, or the one that makes the most sense as a lyric; turn obvious mishearings into real words;
- a line only one episode heard is still a lyric: keep it;
- a repeated section (chorus) sung the same way should read the same each time;
- keep the lyrics as sung: Japanese as Japanese, English words in English. Don't translate, don't merge or split lines;
- write "" only for something that isn't singing (laughter, a scream, spoken dialogue).
Reply with JSON only, with every line number: {"1": "...", "2": "..."}"""

TRANSLATE = """Translate the lyrics of an anime theme song from Japanese to English, line by line, for a learner reading along with the Japanese. Faithful and natural; keep each line's meaning in that line, and keep proper names as names. Lines already in English stay as they are.
Reply with JSON only, with every line number: {"1": "...", "2": "..."}"""


def _chat(system: str, prompt: str, tries: int = 2) -> dict:
    """Ask the local LLM; returns its JSON reply (asked again once if the reply has none)."""
    from .correct import LMSTUDIO, MODEL
    err = None
    for _ in range(tries):
        body = json.dumps({"model": MODEL, "temperature": 0.2, "max_tokens": 12000,
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(LMSTUDIO, body, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                content = json.load(r)["choices"][0]["message"]["content"] or ""
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
            m = re.search(r"\{.*\}", content, re.S)
            if m:
                return json.loads(m.group(0))
            err = ValueError("no JSON in the reply")
        except (OSError, ValueError, KeyError) as e:
            err = e
    raise err


def _timed_chars(text: str, s: float, e: float, takes: list[list[list[dict]]]) -> list[dict]:
    """Characters of a lyric line with sung timing: carried over from the take whose characters around
    s..e read most like it, else spread evenly."""
    from .correct import retime
    best, score = None, 0.0
    for take in takes:
        cs = [c for line in take for c in line if s - 0.4 <= (c["start"] + c["end"]) / 2 <= e + 0.4]
        if cs:
            r = difflib.SequenceMatcher(None, "".join(c["ch"] for c in cs), text, autojunk=False).ratio()
            if r > score:
                best, score = cs, r
    if best and score >= 0.3:
        return retime(best, text)
    n = max(len(text), 1)
    return [{"ch": ch, "start": s + (e - s) * i / n, "end": s + (e - s) * (i + 1) / n, "p": 0.5}
            for i, ch in enumerate(text)]


NOT_SUNG = re.compile(r"^(.{1,2})\1{3,}.?$")  # はっはっはっはっ, ああああ: laughter, screams


def _join_short(take: list[list[dict]]) -> list[list[dict]]:
    """Whisper splits a short sung phrase at a breath ("スティール ボール" / "ラン"): rejoin those.
    Laughter and screams over the music are dropped."""
    out = []
    for cs in take:
        if NOT_SUNG.match(re.sub(r"[\s、。！？…ー〜~]", "", "".join(c["ch"] for c in cs))):
            continue
        if out and cs[0]["start"] - out[-1][-1]["end"] < 0.5 and len(out[-1]) + len(cs) <= 12:
            out[-1] = out[-1] + list(cs)
        else:
            out.append(list(cs))
    return out


def _slots(takes: list[list[list[dict]]]) -> list[dict]:
    """The song's lines, decided by timing alone: the take with the most lines sets them, other takes' lines join
    the one they overlap most, and a line nothing overlaps becomes a line of its own (a line only some takes
    caught). [{start, end, cands: {take index: chars}}] in time order."""
    order = sorted(range(len(takes)), key=lambda k: -len(takes[k]))
    if not order:
        return []
    slots = [{"start": cs[0]["start"], "end": cs[-1]["end"], "cands": {order[0]: list(cs)}} for cs in takes[order[0]]]
    for k in order[1:]:
        for cs in takes[k]:
            s, e = cs[0]["start"], cs[-1]["end"]
            ov, sl = max(((min(e, x["end"]) - max(s, x["start"]), x) for x in slots), key=lambda p: p[0],
                         default=(0, None))
            if sl and ov > 0.25 * min(e - s, sl["end"] - sl["start"]):
                sl["cands"][k] = sl["cands"].get(k, []) + list(cs)  # the slot keeps its own timing
            else:
                slots.append({"start": s, "end": e, "cands": {k: list(cs)}})
        slots.sort(key=lambda x: x["start"])
    return slots


def _consensus(texts: list[str]) -> str:
    """The reading most takes share (ignoring spaces), else the longest."""
    from collections import Counter
    key = lambda t: re.sub(r"\s+", "", t)
    common = Counter(key(t) for t in texts).most_common()
    if len(common) > 1 and common[0][1] > common[1][1]:
        return next(t for t in texts if key(t) == common[0][0])
    return max(texts, key=len)


def _dedupe(rows: list[tuple]) -> list[tuple]:
    """Neighbouring lines where one is part of the other (takes split a sung line differently): keep the longer,
    over both their times. Identical neighbours are a repeated refrain and both stay."""
    key = lambda t: re.sub(r"\s+", "", t)
    out = []
    for text, s, e in rows:
        if out:
            pt, ps, pe = out[-1]
            if s < pe + 0.3 and key(text) != key(pt) and (key(text) in key(pt) or key(pt) in key(text)):
                out[-1] = (max(pt, text, key=lambda t: len(key(t))), min(ps, s), max(pe, e))
                continue
        out.append((text, s, e))
    return out


def _clip(lines: list[dict]):
    """End each line where the next begins, so the player never has two lyric lines up at once."""
    for a, b in zip(lines, lines[1:]):
        if b["start"] < a["end"]:
            a["end"] = b["start"]
            for w in a["words"]:
                w["end"] = min(w["end"], b["start"])
                w["start"] = min(w["start"], w["end"])


def _translate(song: dict, lines: list[dict], log=print) -> dict[int, str] | None:
    try:
        en = _chat(TRANSLATE, f"Song: the {song['kind']} of {song['show']}\n\n" +
                   "\n".join(f"{i + 1}. {l['text']}" for i, l in enumerate(lines)))
    except Exception as e:
        log(f"  translation failed ({e})")
        return None
    got = {i: en[str(i + 1)].strip() for i in range(len(lines)) if isinstance(en.get(str(i + 1)), str)}
    if len(got) < 0.8 * len(lines):
        log(f"  translation incomplete ({len(got)}/{len(lines)} lines)")
        return None
    return got


def learn(song: dict, log=print, current: dict | None = None, force: bool = False) -> bool:
    """(Re)build a song's lyrics from every episode it's been seen in (up to MAX_TAKES) and translate them.
    Which lines exist is decided by timing (a line any take heard stays); the LLM only settles each line's words.
    Skipped when locked or when nothing new would go in. Returns True if the lyrics changed.
    `current`: {slug: lines} for an episode that isn't in the library yet."""
    from .correct import available
    from .pipeline import build_line, normalize
    if song.get("locked"):
        return False
    eps = [s for s in song["seen"] if (WORK / s / "vocals.wav").exists()][:MAX_TAKES]
    llm = available()
    if not force and song["lines"] and sorted(eps) == sorted(song["takes"]) and (song.get("with_llm") or not llm):
        return False
    takes = [_join_short(_take(song, slug, _episode_dialogue(slug, current), log)) for slug in eps]
    slots = _slots(takes)
    readings = [[normalize("".join(c["ch"] for c in cs)).strip() for cs in sl["cands"].values()] for sl in slots]
    picked, how = {}, "consensus"
    if llm and slots:
        log(f"  settling {len(slots)} lines of {song['id']} from {len(takes)} takes (local LLM)")
        prompt = "\n".join(f"{i + 1}. [{sl['start']:.1f}-{sl['end']:.1f}s]\n" +
                           "\n".join(f"   {'abcdefgh'[j]}) {t}" for j, t in enumerate(readings[i]))
                           for i, sl in enumerate(slots))
        try:
            picked, how = _chat(PICK, prompt), "llm"
        except Exception as e:
            log(f"  LLM failed ({e}); using the most common reading of each line")
    rows = []
    for i, sl in enumerate(slots):
        v = picked.get(str(i + 1))
        if isinstance(v, str) and v.strip():
            text = normalize(v).strip()
        elif v == "" and len(sl["cands"]) == 1:
            continue  # not singing, and only one take heard it
        else:
            text = _consensus(readings[i])
        rows.append((text, sl["start"], sl["end"]))
    lines = []
    for text, s, e in _dedupe(rows):
        if text and e > s:
            ln = build_line(_timed_chars(text, s, e, takes))
            ln.update(song=True, src="song")
            lines.append(ln)
    lines.sort(key=lambda l: l["start"])
    _clip(lines)
    en = _translate(song, lines, log) if llm and lines else None
    old = {l["text"]: l.get("english") for l in song["lines"]}
    for i, l in enumerate(lines):
        if en and en.get(i):
            l["english"] = en[i]
        elif old.get(l["text"]):
            l["english"] = old[l["text"]]  # keep an earlier translation rather than none
    same = {l["text"]: l["english"] for l in lines if l.get("english")}
    for l in lines:  # a repeated line the reply skipped: same words, same English
        if not l.get("english") and same.get(l["text"]):
            l["english"] = same[l["text"]]
    song.update(lines=lines, takes=eps, merged=how, with_llm=bool(llm and how == "llm" and en))
    save_song(song)
    log(f"  {song['id']}: {len(lines)} lines from {len(takes)} take(s), {how}, "
        f"{sum(1 for l in lines if l.get('english'))} translated")
    return True


def rebuild_edited(song: dict) -> int:
    """Lines whose "text" was edited by hand in the song file get their words (readings, dictionary entries,
    karaoke timing) rebuilt from it; the English stays as written. Returns how many lines changed."""
    from .correct import retime
    from .pipeline import build_line, normalize
    flat = lambda t: re.sub(r"[\s　]+", "", t)
    n = 0
    for i, l in enumerate(song["lines"]):
        if flat(l["text"]) == flat("".join(w["t"] for w in l["words"])):
            continue
        chars = [{"ch": ch, "start": w["start"] + (w["end"] - w["start"]) * k / len(w["t"]),
                  "end": w["start"] + (w["end"] - w["start"]) * (k + 1) / len(w["t"]), "p": 1.0}
                 for w in l["words"] for k, ch in enumerate(w["t"])]
        new = build_line(retime(chars, normalize(l["text"]).strip()) if chars else
                         _timed_chars(normalize(l["text"]).strip(), l["start"], l["end"], []))
        new.update({k: v for k, v in l.items() if k in ("english", "song", "src")})
        song["lines"][i] = new
        n += 1
    if n:
        save_song(song)
    return n


# ------------------------------------------------------------------ putting songs into episodes

def _shifted(line: dict, dt: float) -> dict:
    ln = copy.deepcopy(line)
    for d in [ln] + ln["words"]:
        for k in ("start", "end", "ws", "we"):
            if k in d:
                d[k] = round(d[k] + dt, 3)
    return ln


def apply_song(song: dict, occ, lines: list[dict], english: list[dict]):
    """Swap what speech recognition heard during the song for the song's lyrics, and add the song's English.
    The episode's subtitled dialogue always stays (lyric lines it would overlap are left out). In place."""
    t, a, b = occ
    lo, hi = t + a, t + b
    english[:] = [e for e in english if e.get("song") != song["id"]]
    lines[:] = [l for l in lines if l.get("song_id") != song["id"]]
    if not song["lines"]:
        return
    talk = _dialogue(lines)
    lines[:] = [l for l in lines if l.get("src") in DIALOGUE or not (lo <= (l["start"] + l["end"]) / 2 <= hi)]
    add = [_shifted(l, t) for l in song["lines"] if a <= (l["start"] + l["end"]) / 2 <= b]
    add = [l for l in add if not _overlaps(l["start"], l["end"], talk)]
    # a release that subtitles the song itself keeps its own English
    subtitled = sum(1 for e in english if e["end"] > lo and e["start"] < hi) >= 0.5 * len(add)
    for ln in add:
        ln["song_id"] = song["id"]
        en = ln.pop("english", None)
        if en and not subtitled:
            english.append({"start": ln["start"], "end": ln["end"], "text": en, "style": "song", "song": song["id"]})
        lines.insert(next((i for i, l in enumerate(lines) if l["start"] > ln["start"]), len(lines)), ln)
    english.sort(key=lambda e: e["start"])


def _library_doc(slug: str):
    f = LIBRARY / f"{slug}.json"
    return json.load(open(f, encoding="utf-8")) if f.exists() else None


def _save_doc(doc: dict):
    json.dump(doc, open(LIBRARY / f"{doc['id']}.json", "w", encoding="utf-8"), ensure_ascii=False,
              separators=(",", ":"))


def refresh_library(song: dict, skip: str | None = None, log=print):
    """Re-apply a song to every processed episode it plays in (all episodes get the same, latest lyrics)."""
    for slug, occ in song["seen"].items():
        doc = None if slug == skip else _library_doc(slug)
        if doc:
            apply_song(song, occ, doc["lines"], doc["english"])
            _save_doc(doc)


def process_episode(slug: str, show: str, lines: list[dict], english: list[dict], log=print) -> list[str]:
    """Pipeline hook: find this episode's songs (learning new ones), improve their lyrics with this episode's
    take, update the other episodes they play in, and swap them into `lines` / `english`."""
    try:
        found = register(slug, show, lines, log)
    except Exception as e:  # songs are an extra: never fail an episode over them
        log(f"  songs skipped: {e}")
        return []
    songs = {s["id"]: s for s in load_songs(show)}
    for sid, occ in found.items():
        s = songs[sid]
        rebuild_edited(s)
        if learn(s, log, {slug: lines}):
            refresh_library(s, skip=slug, log=log)
        apply_song(s, occ, lines, english)
        log(f"  {sid}: {sum(l.get('song_id') == sid for l in lines)} lyric lines at "
            f"{int(occ[0] + occ[1]) // 60}:{(occ[0] + occ[1]) % 60:04.1f}")
    return list(found)


# ------------------------------------------------------------------ CLI

def _with_llm(fn):
    """Run fn with the local LLM loaded (as the processing queue does), unloading it after if we loaded it."""
    from .correct import available
    from .jobs import LMS
    loaded = False
    if not available() and Path(LMS).exists():
        subprocess.run([LMS, "server", "start"], capture_output=True)
        loaded = subprocess.run([LMS, "load", "qwen3.6-35b-a3b-mlx", "--identifier", "qwen", "--context-length",
                                 "32768", "-y"], capture_output=True).returncode == 0
    try:
        return fn()
    finally:
        if loaded:
            subprocess.run([LMS, "unload", "qwen"], capture_output=True)


def _shows(query: str) -> list[str]:
    shows = {json.load(open(f, encoding="utf-8")).get("show") for f in LIBRARY.glob("*.json")}
    return sorted(s for s in shows if s and query.lower() in s.lower())


def scan(query: str, log=print, force: bool = False):
    for show in _shows(query):
        eps = _episodes(show)
        log(f"== {show}: {len(eps)} episodes with audio")
        for rnd in range(2):  # 1) where every song plays; a second round finds songs met later in earlier episodes
            for e in eps:
                found = register(e["id"], show, _library_doc(e["id"])["lines"], lambda *m: None if rnd else log(*m))
                if rnd:
                    log(f"{e['id']}: {', '.join(found) or 'no songs'}")
        for s in load_songs(show):  # 2) lyrics from all takes, 3) into every episode
            learn(s, log, force=force)
            refresh_library(s, log=log)
            log(f"  {s['id']}: in {len(s['seen'])} episodes, {len(s['lines'])} lines")


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Opening/ending songs shared across a show's episodes")
    ap.add_argument("cmd", choices=["scan", "apply", "list"])
    ap.add_argument("show", nargs="?", default="")
    ap.add_argument("--force", action="store_true", help="scan: re-merge and re-translate songs (unless locked)")
    a = ap.parse_args()
    if a.cmd == "scan":
        _with_llm(lambda: scan(a.show, force=a.force))
    elif a.cmd == "apply":
        for show in _shows(a.show):
            for s in load_songs(show):
                edited = rebuild_edited(s)
                refresh_library(s)
                print(f"{show} {s['id']}: {edited} edited lines rebuilt; applied to {len(s['seen'])} episodes")
    else:
        for show in _shows(a.show):
            for s in load_songs(show):
                print(f"{show}  {s['id']:<10} {s['duration']:5.0f}s  {len(s['lines']):3} lines  "
                      f"{len(s['seen'])} episodes  {s.get('merged')}{'  locked' if s.get('locked') else ''}")


if __name__ == "__main__":
    main()
