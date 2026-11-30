"""Japanese text -> study words: tokenizing, furigana, romaji, dictionary lookups."""
from __future__ import annotations

import json
import pickle
import re
from functools import lru_cache
from pathlib import Path

import cutlet
import fugashi
import jaconv

ROOT = Path(__file__).resolve().parent.parent
JMDICT_JSON = next((ROOT / "data").glob("jmdict-eng-*.json"), None)
JMDICT_PKL = ROOT / "data" / "jmdict_index.pkl"

_tagger = fugashi.Tagger()
_katsu = cutlet.Cutlet()
_katsu.use_foreign_spelling = False

KANJI = re.compile(r"[一-鿿㐀-䶿々〆ヶ]")
JP_CHAR = re.compile(r"[぀-ヿ一-鿿㐀-䶿々〆ヶー0-9０-９a-zA-Zａ-ｚＡ-Ｚ]")

# Parts of speech that glue onto the previous word (conjugation, auxiliaries).
ATTACH_POS = {"助動詞", "接尾辞"}
ATTACH_PARTICLES = {"て", "で", "ちゃ", "じゃ", "ば", "たら", "たり", "ながら"}

POS_EN = {
    "名詞": "noun", "代名詞": "pronoun", "動詞": "verb", "形容詞": "i-adjective",
    "形状詞": "na-adjective", "副詞": "adverb", "助詞": "particle", "助動詞": "auxiliary",
    "連体詞": "pre-noun adjectival", "感動詞": "interjection", "接続詞": "conjunction",
    "接頭辞": "prefix", "接尾辞": "suffix",
}


def hira(s: str) -> str:
    return jaconv.kata2hira(s or "")


def romaji(kana: str) -> str:
    if not kana:
        return ""
    try:
        return _katsu.romaji(kana.replace("・", " ")).lower().replace("/", " ").strip()
    except Exception:
        return ""


def furigana(surface: str, reading: str) -> list[list[str]]:
    """Split a word into [text, ruby] chunks; ruby only over kanji runs.

    食べる/たべる -> [["食","た"],["べる",""]]
    """
    reading = hira(reading)
    if not KANJI.search(surface) or not reading:
        return [[surface, ""]]
    # Build a regex: kanji runs become (.+?), kana stays literal.
    parts = re.findall(r"[一-鿿㐀-䶿々〆ヶ]+|[^一-鿿㐀-䶿々〆ヶ]+", surface)
    pattern = "".join("(.+?)" if KANJI.match(p) else "(" + re.escape(hira(p)) + ")" for p in parts)
    m = re.fullmatch(pattern, reading)
    if not m:
        return [[surface, reading]]
    return [[p, m.group(i + 1) if KANJI.match(p) else ""] for i, p in enumerate(parts)]


# ---------------------------------------------------------------- dictionary

def short_pos(code: str) -> str:
    """JMdict part-of-speech code -> short learner label."""
    if code.startswith("v5"):
        return "godan verb"
    if code.startswith("v1"):
        return "ichidan verb"
    return {"n": "noun", "n-pr": "name", "adj-i": "i-adjective", "adj-ix": "i-adjective", "adj-na": "na-adjective",
            "adj-no": "no-adjective", "adj-pn": "pre-noun", "adj-t": "taru-adjective", "adj-f": "adjectival",
            "adv": "adverb", "adv-to": "adverb (と)", "exp": "expression", "prt": "particle", "int": "interjection",
            "pn": "pronoun", "suf": "suffix", "pref": "prefix", "ctr": "counter", "aux": "auxiliary",
            "aux-v": "auxiliary verb", "aux-adj": "auxiliary adjective", "conj": "conjunction", "cop": "copula",
            "vs": "suru verb", "vs-i": "suru verb", "vs-s": "suru verb", "vk": "kuru verb", "vz": "zuru verb",
            "vt": "transitive", "vi": "intransitive", "num": "number", "unc": "", "n-suf": "noun suffix",
            "n-pref": "noun prefix", "n-adv": "adverbial noun", "n-t": "time noun"}.get(code, code)


def _build_index():
    data = json.load(open(JMDICT_JSON, encoding="utf-8"))
    tags = data.get("tags", {})
    entries, by_text = [], {}
    for e in data["words"]:
        kanji = [k["text"] for k in e["kanji"]]
        kana = [k["text"] for k in e["kana"]]
        common = any(k.get("common") for k in e["kanji"] + e["kana"])
        senses = []
        for s in e["sense"]:
            gl = [g["text"] for g in s["gloss"] if g.get("lang", "eng") == "eng"]
            if gl:
                senses.append({"pos": [short_pos(p) for p in s["partOfSpeech"]], "gloss": gl,
                               "misc": [tags.get(p, p) for p in s.get("misc", [])]})
        idx = len(entries)
        entries.append({"kanji": kanji, "kana": kana, "common": common, "senses": senses})
        for t in set(kanji + kana):
            by_text.setdefault(t, []).append(idx)
    return entries, by_text


@lru_cache(maxsize=1)
def jmdict():
    if JMDICT_PKL.exists() and JMDICT_JSON and JMDICT_PKL.stat().st_mtime > JMDICT_JSON.stat().st_mtime:
        return pickle.load(open(JMDICT_PKL, "rb"))
    idx = _build_index()
    pickle.dump(idx, open(JMDICT_PKL, "wb"))
    return idx


def lookup(forms: list[str], reading: str = "", pos: str = "") -> dict | None:
    """Best JMdict entry for the first form that exists; prefers reading match + common."""
    entries, by_text = jmdict()
    reading = hira(reading)
    for form in forms:
        if not form or form not in by_text:
            continue
        cands = [entries[i] for i in by_text[form]]

        def score(e):
            s = 0
            if reading and reading in [hira(k) for k in e["kana"]]:
                s += 4
            if form in e["kanji"]:
                s += 2
            if e["common"]:
                s += 2
            posn = POS_EN.get(pos, "")
            if posn and any(posn.split("-")[0] in p.lower() for sn in e["senses"] for p in sn["pos"]):
                s += 1
            # a kana-only lookup that matches an entry normally written in kanji is weaker
            if form not in e["kanji"] and e["kanji"] and not any("kana" in m for sn in e["senses"] for m in sn["misc"]):
                s -= 1
            return s

        best = max(cands, key=score)
        return {
            "head": form if form in best["kanji"] else (best["kanji"] or best["kana"])[0],
            "kana": best["kana"][0] if best["kana"] else "",
            "senses": [{"pos": sn["pos"][:2], "gloss": sn["gloss"][:4]} for sn in best["senses"][:3]],
        }
    return None


@lru_cache(maxsize=1)
def _grammar():
    return json.load(open(ROOT / "data" / "grammar.json", encoding="utf-8"))


def grammar_note(m: dict) -> str | None:
    """Hand-written learner note for common particles/auxiliaries (JMdict's first sense is often wrong)."""
    g = _grammar()
    for key in (f'{m["t"]}|{m["pos2"]}', f'{m["lemma"]}|{m["pos2"]}', m["t"], m["lemma"]):
        if key in g:
            return g[key]
    return None


# ---------------------------------------------------------------- tokenizing

def _base_form(f) -> str:
    base = f.orthBase if f.orthBase and f.orthBase != "*" else (f.lemma or "")
    return base.split("-")[0]


def tokenize(text: str) -> list[dict]:
    """Split text into study words (content word + attached conjugation/auxiliaries).

    Each word: {t: surface, parts: [...morphemes], punct: bool}.
    Character offsets (c0, c1) refer to positions in `text`.
    """
    words, pos = [], 0
    for m in _tagger(text):
        s = m.surface
        start = text.find(s, pos)
        if start < 0:
            start = pos
        end = start + len(s)
        pos = end
        f = m.feature
        morph = {
            "t": s, "c0": start, "c1": end, "pos": f.pos1 or "", "pos2": f.pos2 or "",
            "base": _base_form(f), "lemma": (f.lemma or "").split("-")[0], "kana": f.kana if f.kana and f.kana != "*" else "",
            "kanaBase": f.kanaBase if f.kanaBase and f.kanaBase != "*" else "",
            "pron": f.pron if f.pron and f.pron != "*" else "",
            "cform": f.cForm if f.cForm and f.cForm != "*" else "",
        }
        is_punct = morph["pos"] in ("補助記号", "空白") or not JP_CHAR.search(s)
        prev = words[-1] if words else None
        attach = (
            prev is not None and not prev["punct"] and not is_punct
            and prev["parts"][0]["pos"] in ("動詞", "形容詞", "形状詞", "助動詞", "名詞")
            and (
                morph["pos"] in ATTACH_POS
                or (morph["pos"] == "助詞" and morph["pos2"] == "接続助詞" and s in ATTACH_PARTICLES
                    and prev["parts"][0]["pos"] in ("動詞", "形容詞", "助動詞"))
                or (morph["pos"] in ("動詞", "形容詞") and morph["pos2"] == "非自立可能"
                    and prev["parts"][-1]["t"] in ("て", "で", "ちゃ", "じゃ"))
            )
            # nouns only take suffixes (さん, たち) or copula-ish auxiliaries, not every 助動詞
            and not (prev["parts"][0]["pos"] == "名詞" and morph["pos"] == "助動詞")
        )
        if attach:
            prev["parts"].append(morph)
            prev["t"] += s
            prev["c1"] = end
        else:
            words.append({"t": s, "c0": start, "c1": end, "parts": [morph], "punct": is_punct})
    return _merge_expressions(_merge_katakana(_merge_names(words)))


@lru_cache(maxsize=1)
def known_names() -> frozenset:
    data = json.load(open(ROOT / "data" / "names.json", encoding="utf-8"))
    return frozenset(v for k, d in data.items() if isinstance(d, dict) for v in d.values())


def _merge_names(words: list[dict]) -> list[dict]:
    """Join tokens that together spell a known character name (シャン+クス -> シャンクス)."""
    names = known_names()
    out, i = [], 0
    while i < len(words):
        best = None
        text = ""
        for j in range(i, min(i + 5, len(words))):
            if j > i and words[j]["c0"] != words[j - 1]["c1"]:
                break
            text += words[j]["t"]
            if text in names and j > i:
                best = j
            if not any(n.startswith(text) for n in names):
                break
        if best is None:
            out.append(words[i])
            i += 1
            continue
        group = words[i:best + 1]
        t = "".join(w["t"] for w in group)
        m = dict(group[0]["parts"][0])
        m.update(t=t, c1=group[-1]["c1"], base=t, lemma=t, kana=t if KATA.match(t) else m["kana"], kanaBase=t,
                 pron=t, pos="名詞", pos2="固有名詞", cform="")
        out.append({"t": t, "c0": group[0]["c0"], "c1": group[-1]["c1"], "parts": [m], "punct": False})
        i = best + 1
    return out


KATA = re.compile(r"^[\u30a0-\u30ffー・]+$")


def _merge_katakana(words: list[dict]) -> list[dict]:
    """シャン+クス -> シャンクス, グランド+ライン -> グランドライン (names / loanword compounds)."""
    out = []
    for w in words:
        prev = out[-1] if out else None
        if (prev and not prev["punct"] and not w["punct"] and len(prev["parts"]) == 1 and len(w["parts"]) == 1
                and KATA.match(prev["t"]) and KATA.match(w["t"]) and w["c0"] == prev["c1"]
                and prev["parts"][0]["pos"] == "名詞" and w["parts"][0]["pos"] in ("名詞", "接尾辞")):
            m = dict(prev["parts"][0])
            m.update(t=prev["t"] + w["t"], c1=w["c1"], base=prev["t"] + w["t"], lemma=prev["t"] + w["t"],
                     kana=prev["t"] + w["t"], kanaBase=prev["t"] + w["t"], pron=prev["t"] + w["t"], pos2="固有名詞")
            prev.update(t=m["t"], c1=w["c1"], parts=[m], compound=[prev["t"], w["t"]])
            continue
        out.append(w)
    return out


def _merge_expressions(words: list[dict]) -> list[dict]:
    """Join particle + verb-te sequences that JMdict lists as one expression (にとって, について)."""
    _, by_text = jmdict()
    out = []
    i = 0
    while i < len(words):
        w = words[i]
        if (i + 1 < len(words) and w["parts"][0]["pos"] == "助詞" and not words[i + 1]["punct"]
                and words[i + 1]["parts"][0]["pos"] == "動詞" and len(w["t"] + words[i + 1]["t"]) <= 5
                and (w["t"] + words[i + 1]["t"]) in by_text):
            n = words[i + 1]
            out.append({"t": w["t"] + n["t"], "c0": w["c0"], "c1": n["c1"],
                        "parts": w["parts"] + n["parts"], "punct": False, "expr": True})
            i += 2
            continue
        out.append(w)
        i += 1
    return out


def enrich(word: dict) -> dict:
    """Add reading, furigana, romaji, dictionary entry to a tokenized word."""
    parts = word["parts"]
    head = parts[0]
    reading = "".join(p["kana"] or p["t"] for p in parts)
    out = {"t": word["t"], "c0": word["c0"], "c1": word["c1"]}
    if word["punct"]:
        out["punct"] = True
        return out
    out["r"] = hira(reading) if reading != word["t"] else ""
    out["ruby"] = [c for p in parts for c in furigana(p["t"], p["kana"])]
    # particles are pronounced differently from their spelling (は=wa, へ=e, を=o)
    out["rom"] = romaji("".join((p["pron"] if p["pos"] == "助詞" else p["kana"]) or p["t"] for p in parts))
    out["pos"] = POS_EN.get(head["pos"], head["pos"])
    out["base"] = head["base"]
    if len(parts) > 1 or head["base"] != head["t"]:
        out["breakdown"] = [[p["t"], p["base"], POS_EN.get(p["pos"], p["pos"])] for p in parts]
    if head["pos"] in ("助詞", "助動詞") and len(parts) == 1:
        forms = [head["lemma"], head["t"]]
    elif len(parts) > 1:
        forms = [word["t"]] + ([head["base"], head["lemma"]] if KANJI.search(head["base"]) else [head["lemma"], head["base"]]) \
            + [hira(head["kanaBase"])]
    elif KANJI.search(head["base"]):
        # written with kanji: look up that spelling first (速い, not UniDic's grouped lemma 早い)
        forms = [head["base"], head["t"], head["lemma"], hira(head["kanaBase"])]
    else:
        # kana spelling: the lemma's kanji tells which word it is (なれる -> 成る, not 慣れる)
        forms = [head["lemma"], head["base"], head["t"], hira(head["kanaBase"])]
    if word.get("expr"):
        forms = [word["t"]]
    entry = lookup(forms, head["kanaBase"], head["pos"])
    note = grammar_note(head) if len(parts) == 1 else None
    if note:
        out["note"] = note
    if entry:
        # show the headword the way it's actually written here, not an obscure kanji spelling
        if not KANJI.search(word["t"]):
            entry["head"] = word["t"] if word.get("expr") else head["base"]
        out["dict"] = entry
    if head["pos"] == "名詞" and head["pos2"] == "固有名詞":
        out["proper"] = True
    if word.get("compound"):
        out["breakdown"] = [[p, p, ""] for p in word["compound"]]
        if entry:
            out["proper"] = False
    return out
