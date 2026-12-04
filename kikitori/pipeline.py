"""Episode pipeline: mkv -> Japanese karaoke study track (+ mp4 for the browser player).

Stages are cached in work/<id>/ so re-running only redoes what changed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "work"
LIBRARY = ROOT / "library"
CONFIG = Path.home() / ".config" / "kikitori" / "config.json"


def video_cache() -> Path:
    """Where the browser-playable MP4s go: "video_cache" in ~/.config/kikitori/config.json, else ~/Movies/Kikitori."""
    try:
        p = json.loads(CONFIG.read_text()).get("video_cache")
    except (OSError, ValueError):
        p = None
    return Path(p).expanduser() if p else Path.home() / "Movies" / "Kikitori"


MEDIA = video_cache()
WHISPER_MODEL = "mlx-community/whisper-large-v3-mlx"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def episode_id(mkv: Path) -> tuple[str, dict]:
    """'One Pace - S01E01 - Romance Dawn 01.mkv' -> ('one-pace-s01e01', meta)"""
    # "Show - S01E09 - Title.mkv", or without a title: "Show - S01E09.mkv"
    m = re.match(r"(?P<show>.+?) - S(?P<s>\d+)E(?P<e>\d+)(?: - (?P<title>.+))?\.\w+$", mkv.name)
    mv = re.match(r"(?P<title>.+?) \((?P<year>\d{4})\)", mkv.stem)
    if not m and mv:  # movie: "Title (Year)[ [Edition]].mkv"
        slug = re.sub(r"[^a-z0-9]+", "-", f"{mv['title']} {mv['year']}".lower()).strip("-")
        return slug, {"show": mv["title"], "title": mv["title"], "year": int(mv["year"]), "season": 0, "episode": 0,
                      "kind": "movie"}
    if not m:
        slug = re.sub(r"[^a-z0-9]+", "-", mkv.stem.lower()).strip("-")
        return slug, {"show": mkv.stem, "title": mkv.stem, "season": 0, "episode": 0}
    show = re.sub(r"\s*\(\d{4}\)$", "", m["show"])
    slug = re.sub(r"[^a-z0-9]+", "-", show.lower()).strip("-") + f"-s{int(m['s']):02d}e{int(m['e']):02d}"
    return slug, {"show": show, "title": m["title"] or f"Episode {int(m['e'])}", "season": int(m["s"]), "episode": int(m["e"])}


def jpn_audio_index(mkv: Path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                          "stream=index:stream_tags=language", "-of", "json", str(mkv)],
                         capture_output=True, text=True, check=True).stdout
    streams = json.loads(out)["streams"]
    for s in streams:
        if s.get("tags", {}).get("language") == "jpn":
            return s["index"]
    return streams[0]["index"]


# ------------------------------------------------------------------ audio stages

def stage_audio(mkv: Path, wd: Path):
    full = wd / "audio_full.wav"
    if not full.exists():
        log("extracting Japanese audio")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mkv), "-map", f"0:{jpn_audio_index(mkv)}",
                        "-ar", "44100", "-ac", "2", str(full)], check=True)
    vocals16 = wd / "vocals.wav"
    if not vocals16.exists():
        log("separating voices from music (demucs)")
        subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs", "-d", "mps",
                        "-o", str(wd / "demucs"), str(full)], check=True, capture_output=True)
        sep = wd / "demucs" / "htdemucs" / "audio_full" / "vocals.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(sep), "-ar", "16000", "-ac", "1", str(vocals16)],
                       check=True)
        subprocess.run(["rm", "-rf", str(wd / "demucs")])
    return vocals16


def name_prompt(cc_events, show: str) -> str:
    """Whisper prompt seeded with the show's character names (in katakana where we know them)."""
    names = json.load(open(ROOT / "data" / "names.json", encoding="utf-8"))
    known = names.get(show, {})
    seen = []
    for e in cc_events:
        jp = known.get(e["name"].title())
        if jp and jp not in seen:
            seen.append(jp)
    extra = names.get(f"{show}:terms", [])
    return "。".join(["、".join(seen + extra)]) + "。" if seen or extra else ""


def stage_whisper(vocals: Path, wd: Path, prompt: str):
    out = wd / "whisper.json"
    if out.exists():
        return json.load(open(out, encoding="utf-8"))
    import mlx_whisper
    log("transcribing (whisper large-v3)")
    r = mlx_whisper.transcribe(str(vocals), path_or_hf_repo=WHISPER_MODEL, language="ja", word_timestamps=True,
                               initial_prompt=prompt or None, condition_on_previous_text=False,
                               hallucination_silence_threshold=2.0)
    json.dump(r, open(out, "w", encoding="utf-8"), ensure_ascii=False)
    return r


# ------------------------------------------------------------------ lines

def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return s.replace("!", "！").replace("?", "？").replace("...", "…")


HALLUCINATION = re.compile(r"(ご視聴ありがとうございました|チャンネル登録|字幕|お疲れ様でした)")


def whisper_chars(result) -> list[dict]:
    """Flatten whisper words into per-character timings, grouped by segment."""
    segs = []
    for s in result["segments"]:
        if HALLUCINATION.search(s["text"]) or (s.get("no_speech_prob", 0) > 0.8 and s.get("avg_logprob", 0) < -1):
            continue
        chars = []
        for w in s.get("words", []):
            text = normalize(w["word"])
            n = len(text)
            if not n:
                continue
            dur = max(w["end"] - w["start"], 0.01)
            for i, ch in enumerate(text):
                chars.append({"ch": ch, "start": w["start"] + dur * i / n, "end": w["start"] + dur * (i + 1) / n,
                              "p": w.get("probability", 1)})
        if chars:
            segs.append(chars)
    return segs


SENT_END = set("。！？…")


def split_lines(segs, max_len=22, gap=0.6):
    """Break whisper segments into display lines at pauses / sentence ends."""
    lines = []
    for chars in segs:
        cur = []
        for i, c in enumerate(chars):
            if cur:
                pause = c["start"] - cur[-1]["end"]
                last = cur[-1]["ch"]
                textlen = len([x for x in cur if not x["ch"].isspace()])
                if (pause > gap and textlen >= 2) or (last in SENT_END and textlen >= 6) or \
                        (last.isspace() and textlen >= 8) or (textlen >= max_len and last in "、 "):
                    lines.append(cur)
                    cur = []
            cur.append(c)
        if cur:
            lines.append(cur)
    out = []
    for cs in lines:
        while cs and cs[0]["ch"].isspace():
            cs = cs[1:]
        while cs and cs[-1]["ch"].isspace():
            cs = cs[:-1]
        if cs:
            out.append(cs)
    return out


def build_line(chars) -> dict:
    from .nlp import enrich, tokenize
    text = "".join(c["ch"] for c in chars)
    words = []
    for w in tokenize(text):
        e = enrich(w)
        seg = chars[e["c0"]:e["c1"]]
        if not seg:
            continue
        e["start"] = round(seg[0]["start"], 3)
        e["end"] = round(seg[-1]["end"], 3)
        e["p"] = round(min(c["p"] for c in seg), 2)
        del e["c0"], e["c1"]
        words.append(e)
    # keep whitespace visible as a gap: mark words that follow a space
    pos = 0
    for w in words:
        i = text.find(w["t"], pos)
        if i > 0 and text[i - 1].isspace():
            w["gap"] = True
        pos = i + len(w["t"]) if i >= 0 else pos
    # screams/laughs: whisper writes ああああああ… as many tiny words; collapse a run into one word
    merged = []
    for w in words:
        if merged and not w.get("punct") and w["t"] == merged[-1]["t"] and len(w["t"]) <= 2:
            prev = merged[-1]
            prev["end"] = w["end"]
            prev["rep"] = prev.get("rep", 1) + 1
            continue
        merged.append(w)
    for w in merged:
        if w.get("rep", 1) >= 3:
            w["t"] = w["t"] * 2 + "…"
            w["ruby"] = [[w["t"], ""]]
        w.pop("rep", None)
    words = merged
    text = "".join((" " if w.get("gap") else "") + w["t"] for w in words).strip()
    return {"start": round(chars[0]["start"], 3), "end": round(chars[-1]["end"], 3), "text": text.replace(" ", "　"),
            "words": words}


GENERIC_JP = re.compile(r"[0-9０-９A-Za-zＡ-Ｚ]$|^(男|女|一同|全員|記者|兵|客|群衆|観衆|子供|少年|少女|声|アナウンス|実況|司会|店員|係員|警官|看守|囚人)")


def speech_ranges(n: int, skip: set[int], size: int = 24) -> list[list[int]]:
    """Runs of line indexes that still need LLM fixes (not confirmed by subtitles), in chunks."""
    out, cur = [], []
    for i in range(n):
        if i in skip:
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append(i)
        if len(cur) == size:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [[r[0], r[-1] + 1] for r in out]


def stage_correct(line_chars, cc_text, cc_events, show, wd: Path, skip: set[int] = frozenset()):
    """LLM fixes for mishearings; cached by original line text so reruns are free."""
    from . import correct, llm
    cache_p = wd / "corrections.json"
    cache = json.load(open(cache_p, encoding="utf-8")) if cache_p.exists() else None
    texts = ["".join(c["ch"] for c in cs) for cs in line_chars]
    if cache is None or cache.get("texts") != texts:
        if not llm.ready():
            log("  (no LM Studio model loaded: skipping transcription fixes; see README → LM Studio)")
            return line_chars
        log("fixing mishearings (local LLM)")
        names_all = json.load(open(ROOT / "data" / "names.json", encoding="utf-8"))
        known = names_all.get(show, {})
        names = sorted({known.get(e["name"].title(), "") for e in cc_events} - {""}) or list(known.values())
        if len(skip) == len(line_chars):
            changes, failed = [], []
        else:
            _, changes, failed = correct.correct_lines(line_chars, cc_text, names + names_all.get(f"{show}:terms", []), log,
                                                       ranges=speech_ranges(len(line_chars), skip) if skip else None)
        changes = verify_corrections(changes, line_chars, wd, set(known.values()))
        changes = [c for c in changes if c["i"] not in skip]
        cache = {"texts": texts, "changes": changes, "verify": VERIFY_VERSION, "failed": failed}
        json.dump(cache, open(cache_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    elif cache.get("failed"):  # some batches failed last time: retry just those lines
        if llm.ready():
            log(f"retrying transcription fixes for lines {cache['failed']}")
            names_all = json.load(open(ROOT / "data" / "names.json", encoding="utf-8"))
            known = names_all.get(show, {})
            names = sorted({known.get(e["name"].title(), "") for e in cc_events} - {""}) or list(known.values())
            _, changes, failed = correct.correct_lines(line_chars, cc_text, names + names_all.get(f"{show}:terms", []),
                                                       log, ranges=cache["failed"])
            cache["changes"] += verify_corrections(changes, line_chars, wd, set(known.values()))
            cache["failed"] = failed
            json.dump(cache, open(cache_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        else:
            log(f"  lines {cache['failed']} still need transcription fixes; load the LM Studio model and rerun")
    if cache.get("verify") != VERIFY_VERSION:  # verification rules changed: re-judge the cached suggestions
        log("re-checking cached corrections against the audio")
        for c in cache["changes"]:
            if c["kept"] or "audio" in c.get("why", ""):
                c["kept"] = True
                c.pop("why", None)
        names_all = json.load(open(ROOT / "data" / "names.json", encoding="utf-8"))
        cache["changes"] = verify_corrections(cache["changes"], line_chars, wd, set(names_all.get(show, {}).values()))
        cache["verify"] = VERIFY_VERSION
        json.dump(cache, open(cache_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    out = list(line_chars)
    for c in cache["changes"]:
        if c["kept"]:
            out[c["i"]] = correct.retime(line_chars[c["i"]], c["new"])
    kept = sum(c["kept"] for c in cache["changes"])
    log(f"  {kept} lines corrected, {len(cache['changes']) - kept} suggestions rejected")
    return out


VERIFY_VERSION = 2
PUNCT = re.compile(r"[、。！？…・\s!?,.ー〜~]")


def homophone_fix(old: str, new: str) -> bool:
    """True if new only swaps kanji for other kanji with the same reading (身→実, 線→栓) or punctuation."""
    import difflib
    from .nlp import KANJI, hira, jmdict, tokenize
    _, by_text = jmdict()
    o, n = PUNCT.sub("", old), PUNCT.sub("", new)
    if o == n:
        return True
    morphs = [p for w in tokenize(o) for p in w["parts"]]
    sm = difflib.SequenceMatcher(None, o, n, autojunk=False)
    entries = jmdict()[0]
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        if op != "replace" or not all(KANJI.match(ch) for ch in o[i1:i2] + n[j1:j2]):
            return False
        # reading of the old span (from the morphemes covering it), checked against the new kanji's readings
        cover = [m for m in morphs if m["c0"] < i2 and m["c1"] > i1]
        if not cover:
            return False
        reading = hira("".join(m["kana"] for m in cover))
        new_word = o[cover[0]["c0"]:i1] + n[j1:j2] + o[i2:cover[-1]["c1"]]
        readings = {hira(k) for e in by_text.get(new_word, []) for k in entries[e]["kana"]}
        if reading not in readings:
            return False
    return True


def verify_corrections(changes, line_chars, wd: Path, names: set[str]):
    """Acoustic check of LLM fixes: reject ones that clearly don't match the sounds in the audio.

    Uses -log P(text | audio) from the MMS model on the same clip for old vs new text.
    Paraphrases/hallucinations score far worse; small differences (homophones, one sound) are noise.
    """
    import soundfile as sf
    from .align import ctc_nll
    audio, sr = sf.read(str(wd / "vocals.wav"), dtype="float32")
    for c in changes:
        if not c["kept"]:
            continue
        cs = line_chars[c["i"]]
        t0, t1 = cs[0]["start"] - 0.3, cs[-1]["end"] + 0.3
        old, new = ctc_nll(audio, sr, t0, t1, c["old"]), ctc_nll(audio, sr, t0, t1, c["new"])
        c["nll_old"], c["nll_new"] = round(old, 1), round(new, 1)
        name_fix = any(n in c["new"] and n not in c["old"] for n in names)
        if homophone_fix(c["old"], c["new"]):
            c["why"] = "same sound, better kanji"
        elif name_fix:
            if new > old * 1.5:
                c["kept"], c["why"] = False, "doesn't match the audio"
        elif new > old + 1.0:
            c["kept"], c["why"] = False, "doesn't match the audio better than the original"
    return changes


# ------------------------------------------------------------------ media

def stage_media(mkv: Path, slug: str, meta: dict) -> Path:
    dst = MEDIA / meta["show"] / f"{slug}.mp4"
    if dst.exists():
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    log("remuxing video for the browser (no re-encode)")
    tmp = dst.with_suffix(".part.mp4")
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=index,codec_name,codec_type",
                                       "-of", "json", str(mkv)], capture_output=True, text=True, check=True).stdout)
    by_index = {st["index"]: st for st in probe["streams"]}
    vcodec = next((st["codec_name"] for st in probe["streams"] if st["codec_type"] == "video"), "")
    aidx = jpn_audio_index(mkv)
    # Safari/WebKit plays these in MP4 as-is; anything else (DTS, TrueHD, PCM...) becomes AAC
    acodec_args = ["-c:a", "copy"] if by_index.get(aidx, {}).get("codec_name") in (
        "aac", "ac3", "eac3", "mp3", "alac", "flac", "opus") else ["-c:a", "aac", "-b:a", "192k"]
    vtag = ["-tag:v", "hvc1"] if vcodec == "hevc" else []
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(mkv), "-map", "0:v:0", "-map", f"0:{aidx}",
                    "-c:v", "copy", *acodec_args, *vtag, "-movflags", "+faststart", "-sn", "-dn", str(tmp)], check=True)
    tmp.rename(dst)
    return dst


# ------------------------------------------------------------------ main

def process(mkv: Path, redo: set[str], jellyfin_id: str | None = None):
    from . import speakers, subs
    slug, meta = episode_id(mkv)
    wd = WORK / slug
    wd.mkdir(parents=True, exist_ok=True)
    for stage in redo:
        for f in {"whisper": ["whisper.json"], "audio": ["audio_full.wav", "vocals.wav"],
                  "speakers": ["embeddings.npz"], "correct": ["corrections.json"]}.get(stage, []):
            (wd / f).unlink(missing_ok=True)
    log(f"== {slug}: {meta['title']}")
    cc = subs.cc_speaker_events(str(mkv))
    english = subs.english_lines(str(mkv))
    songs = subs.song_spans(str(mkv))
    vocals = stage_audio(mkv, wd)
    from . import reference
    ref = reference.find_reference(mkv)
    ref_utts = reference.read_reference(mkv, ref) if ref else []
    prompt = name_prompt(cc, meta["show"])
    if ref_utts:  # seed Whisper with the names the subtitles use
        from collections import Counter
        tags = Counter(u["spk"] for u in ref_utts if u["spk"] and not GENERIC_JP.search(u["spk"]))
        prompt = ("、".join(n for n, _ in tags.most_common(12)) + "。" + prompt) if tags else prompt
    result = stage_whisper(vocals, wd, prompt)
    line_chars = split_lines(whisper_chars(result))
    if ref_utts:
        log(f"checking speech recognition against the Japanese subtitles ({ref['title']}, {len(ref_utts)} lines)")
        entries, st = reference.merge(line_chars, ref_utts, vocals, log)
        reference.save_report(wd, st, ref)
        log(f"  {st['subs']} lines from subtitles ({len(st.get('fixed', []))} differed from what was recognized), "
            f"{st['kept_speech_over_subs']} kept as heard (subtitle didn't match the audio), "
            f"{st['subs_only']} added that recognition missed, {st['speech']} without subtitles")
    else:
        entries = [{"chars": cs, "src": "speech", "spk": None} for cs in line_chars]
    skip = {i for i, e in enumerate(entries) if e["src"] != "speech"}
    line_chars = stage_correct([e["chars"] for e in entries], subs.cc_lines(str(mkv)), cc, meta["show"], wd, skip)
    log("building lines and dictionary entries")
    lines = [build_line(cs) for cs in line_chars]
    for ln, e in zip(lines, entries):
        ln["src"] = e["src"]
        if e["spk"] and not GENERIC_JP.search(e["spk"]):
            ln["ref_spk"] = e["spk"]
    for ln in lines:
        mid = (ln["start"] + ln["end"]) / 2
        if any(a - 1 <= mid <= b + 1 for a, b in songs):
            ln["song"] = True
    log("finding opening/ending songs")
    from . import songs as song_store
    song_store.process_episode(slug, meta["show"], lines, english, log)
    log("timing words against the audio (forced alignment)")
    from .align import align_lines
    st = align_lines(lines, vocals, log)
    log(f"  {st['aligned']} lines aligned, {st['fallback']} kept whisper timing")
    # alignment moves line starts, so a short line can end up before the one listed ahead of it;
    # the player looks lines up by start time
    lines.sort(key=lambda l: l["start"])
    log("identifying speakers")
    speakers.assign(lines, cc, vocals, wd, meta["show"], english, slug)
    media = stage_media(mkv, slug, meta)
    LIBRARY.mkdir(exist_ok=True)
    if not jellyfin_id:  # keep the link to Jellyfin from an earlier run
        try:
            jellyfin_id = json.load(open(LIBRARY / f"{slug}.json", encoding="utf-8")).get("jellyfin_id")
        except Exception:
            pass
    doc = {"id": slug, **meta, "jellyfin_id": jellyfin_id, "video": str(media), "source": str(mkv),
           "generated": time.strftime("%Y-%m-%d %H:%M"),
           "lines": lines, "english": english, "speakers": speakers.palette(meta["show"])}
    json.dump(doc, open(LIBRARY / f"{slug}.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    log(f"done: {len(lines)} lines -> library/{slug}.json")
    return LIBRARY / f"{slug}.json"


def main():
    ap = argparse.ArgumentParser(description="Make Japanese karaoke study tracks for episodes")
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--redo", default="", help="comma list of stages to redo: audio,whisper,correct,speakers")
    ap.add_argument("--jellyfin-id", default=None, help="Jellyfin item id (links the study track to the library)")
    ap.add_argument("--load-llm", action="store_true",
                    help="load the LM Studio model for this run if it's downloaded and not loaded yet, and unload it after")
    a = ap.parse_args()
    redo = {s for s in a.redo.split(",") if s}
    from . import llm
    loaded = a.load_llm and llm.load(log)
    try:
        for f in a.files:
            process(f.resolve(), redo, a.jellyfin_id if len(a.files) == 1 else None)
    finally:
        if loaded:
            llm.unload()


if __name__ == "__main__":
    main()
