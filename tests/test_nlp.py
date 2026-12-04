"""Japanese text -> study words (kikitori/nlp.py): tokenizing, furigana, romaji, dictionary, grammar notes."""
import pytest

from kikitori import nlp


def words(text):
    return [w["t"] for w in nlp.tokenize(text)]


def word(text, surface):
    return next(nlp.enrich(w) for w in nlp.tokenize(text) if w["t"] == surface)


# ------------------------------------------------------------------ small helpers

def test_hira_turns_katakana_into_hiragana():
    assert nlp.hira("カタカナ") == "かたかな"
    assert nlp.hira(None) == ""


def test_romaji():
    assert nlp.romaji("たべる") == "taberu"
    assert nlp.romaji("") == ""


@pytest.mark.parametrize("surface, reading, expected", [
    ("食べる", "たべる", [["食", "た"], ["べる", ""]]),        # ruby only over the kanji
    ("お茶", "おちゃ", [["お", ""], ["茶", "ちゃ"]]),
    ("図書館", "としょかん", [["図書館", "としょかん"]]),
    ("ひらがな", "ひらがな", [["ひらがな", ""]]),               # no kanji, no ruby
    ("食べる", "", [["食べる", ""]]),                           # no reading known
    ("食べる", "のむ", [["食べる", "のむ"]]),                   # reading doesn't fit: whole word gets it
])
def test_furigana(surface, reading, expected):
    assert nlp.furigana(surface, reading) == expected


@pytest.mark.parametrize("code, label", [
    ("v5k-s", "godan verb"), ("v1", "ichidan verb"), ("adj-i", "i-adjective"), ("n", "noun"), ("xyz", "xyz"),
])
def test_short_pos(code, label):
    assert nlp.short_pos(code) == label


# ------------------------------------------------------------------ tokenizing

def test_conjugations_stay_with_their_verb():
    # 食べています is one study word (食べる + て + いる + ます), not four
    assert words("食べています") == ["食べています"]
    assert words("コーヒーを飲みたいな") == ["コーヒー", "を", "飲みたい", "な"]


def test_character_offsets_point_into_the_text():
    text = "図書館で勉強する"
    for w in nlp.tokenize(text):
        assert text[w["c0"]:w["c1"]] == w["t"]


def test_punctuation_is_marked():
    toks = nlp.tokenize("おはよう、元気？")
    assert [w["t"] for w in toks if w["punct"]] == ["、", "？"]


def test_dictionary_expressions_are_joined():
    # に + とって is listed in the dictionary as one expression
    toks = nlp.tokenize("私にとって")
    assert [w["t"] for w in toks] == ["私", "にとって"]
    assert toks[1].get("expr")


def test_known_character_names_are_joined(monkeypatch):
    # the tagger splits this made-up name into 空 + 之 + 助; data/names.json tells us it's one name
    assert words("空之助だ") == ["空", "之", "助", "だ"]
    monkeypatch.setattr(nlp, "known_names", lambda: frozenset({"空之助"}))
    toks = nlp.tokenize("空之助だ")
    assert [w["t"] for w in toks] == ["空之助", "だ"]
    assert toks[0]["parts"][0]["pos2"] == "固有名詞"  # proper noun


def test_katakana_nouns_are_joined():
    toks = nlp._merge_katakana([
        {"t": "グランド", "c0": 0, "c1": 4, "punct": False, "parts": [{"t": "グランド", "pos": "名詞"}]},
        {"t": "ライン", "c0": 4, "c1": 7, "punct": False, "parts": [{"t": "ライン", "pos": "名詞"}]},
    ])
    assert [w["t"] for w in toks] == ["グランドライン"]
    assert toks[0]["compound"] == ["グランド", "ライン"]


# ------------------------------------------------------------------ enrich: what the popup shows

def test_enrich_verb_has_reading_dictionary_entry_and_breakdown():
    w = word("食べています", "食べています")
    assert w["r"] == "たべています"
    assert w["rom"] == "tabeteimasu"
    assert w["pos"] == "verb"
    assert w["base"] == "食べる"
    assert w["dict"]["head"] == "食べる"
    assert w["dict"]["senses"][0]["gloss"] == ["to eat"]
    assert [p[0] for p in w["breakdown"]] == ["食べ", "て", "い", "ます"]
    assert w["ruby"][0] == ["食", "た"]


def test_particles_are_romanized_as_pronounced_and_get_a_grammar_note():
    w = word("私は食べる", "は")
    assert w["rom"] == "wa"           # written は, said "wa"
    assert "topic marker" in w["note"]


def test_punctuation_gets_no_dictionary_lookup():
    w = word("おはよう、", "、")
    assert w == {"t": "、", "c0": 4, "c1": 5, "punct": True}


def test_kana_word_shows_the_kana_headword():
    w = word("コーヒーを飲む", "コーヒー")
    assert w["dict"]["head"] == "コーヒー"
    assert w["dict"]["senses"][0]["gloss"] == ["coffee"]


def test_lookup_prefers_the_entry_with_the_matching_reading():
    # 実 (み, fruit) and 身 (み, body) are different entries; the written form decides
    assert nlp.lookup(["実"], "み")["senses"][0]["gloss"] == ["fruit; nut"]
    assert nlp.lookup(["身"], "み")["senses"][0]["gloss"] == ["body"]
    assert nlp.lookup(["存在しない語"]) is None


def test_grammar_note_lookup_order():
    m = {"t": "は", "pos2": "係助詞", "lemma": "は"}
    assert "topic marker" in nlp.grammar_note(m)
    assert nlp.grammar_note({"t": "猫", "pos2": "普通名詞", "lemma": "猫"}) is None


def test_dictionary_index_is_cached_to_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(nlp, "JMDICT_PKL", tmp_path / "index.pkl")
    nlp.jmdict.cache_clear()
    try:
        entries, by_text = nlp.jmdict()
        assert (tmp_path / "index.pkl").exists()
        assert "食べる" in by_text and "たべる" in by_text
    finally:
        nlp.jmdict.cache_clear()
