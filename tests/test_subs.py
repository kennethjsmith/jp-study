"""Reading English dialogue, CC speaker tags and song spans from an episode's subtitle tracks (kikitori/subs.py)."""
import pytest

from kikitori import subs

TRACKS = [
    {"index": 2, "codec": "ass", "lang": "eng", "title": "Signs & Songs"},
    {"index": 3, "codec": "ass", "lang": "eng", "title": "English"},
    {"index": 4, "codec": "subrip", "lang": "eng", "title": "English CC"},
    {"index": 5, "codec": "hdmv_pgs_subtitle", "lang": "jpn", "title": ""},
]


def ev(start, end, text, style="Main"):
    return {"start": start, "end": end, "style": style, "text": text}


@pytest.fixture
def episode(monkeypatch):
    """Fake the ffprobe/ffmpeg calls: tracks above, and events per track index."""
    events = {}
    monkeypatch.setattr(subs, "subtitle_tracks", lambda mkv: TRACKS)
    monkeypatch.setattr(subs, "read_ass", lambda mkv, index: events.get(index, []))
    return events


# ------------------------------------------------------------------ small parsers

def test_ass_time():
    assert subs.ass_time("0:01:02.50") == 62.5
    assert subs.ass_time("1:00:00.00") == 3600


def test_clean_strips_override_tags_and_line_breaks():
    assert subs.clean(r"{\i1}Hello{\i0}\Nthere\hfriend") == "Hello there friend"


def test_is_drawing():
    assert subs.is_drawing(r"{\p1}m 0 0 l 100 0 100 100")
    assert subs.is_drawing("m 0 142 b 8 141.8 15 140")
    assert not subs.is_drawing("Let's go!")


def test_pick_track():
    assert subs.pick_track(TRACKS, "eng", r"^english$") == 3
    assert subs.pick_track(TRACKS, "eng", r"\bcc\b") == 4
    assert subs.pick_track(TRACKS, "jpn", "") is None   # image subtitles can't be read as text


# ------------------------------------------------------------------ English dialogue

def test_english_track_prefers_the_one_called_english(episode):
    assert subs.english_track("x.mkv") == 3


def test_english_lines_keep_dialogue_styles_only(episode):
    episode[3] = [
        ev(5.0, 6.0, "Second line", "Main"),
        ev(1.0, 2.0, r"{\i1}First{\i0} line", "Main-Top"),
        ev(3.0, 4.0, "A SIGN ON A WALL", "Sign"),
        ev(3.5, 4.5, "Narrated bit", "Narrator"),
        ev(7.0, 8.0, r"{\fscx0}Your player doesn't support this", "Main"),
    ]
    out = subs.english_lines("x.mkv")
    assert [(e["text"], e["style"]) for e in out] == [
        ("First line", "Main"), ("Narrated bit", "Narrator"), ("Second line", "Main")]


def test_plain_srt_keeps_everything_but_songs_and_signs(episode, monkeypatch):
    monkeypatch.setattr(subs, "subtitle_tracks", lambda mkv: [{"index": 1, "codec": "subrip", "lang": "eng", "title": ""}])
    episode[1] = [ev(1, 2, "Hello", "Default"), ev(2, 3, "la la la", "Song Lyrics"), ev(3, 4, "Exit", "Sign")]
    assert [e["text"] for e in subs.english_lines("x.mkv")] == ["Hello"]


def test_no_english_track(monkeypatch):
    monkeypatch.setattr(subs, "subtitle_tracks", lambda mkv: [])
    assert subs.english_lines("x.mkv") == []


# ------------------------------------------------------------------ CC speaker tags

def test_cc_speaker_events(episode):
    episode[4] = [
        ev(1, 2, r"[HANA]\NGood morning!"),
        ev(3, 4, r"[RIKU laughs]"),                      # a sound, no speech
        ev(5, 6, r"[HANA'S MOTHER]\NDinner's ready."),   # a different character
        ev(5.5, 6, r"[RIKU'S voice]\NHello?"),           # "X's voice" is still X
        ev(7, 8, r"[PIRATES]\NYeah!"),                   # a group, not one voice
        ev(9, 10, r"[HANA, RIKU]\NLet's go!"),           # two speakers: skipped
        ev(11, 12, "No tag here"),
    ]
    out = subs.cc_speaker_events("x.mkv")
    assert [(e["name"], e["speech"], e["generic"]) for e in out] == [
        ("HANA", True, False), ("RIKU", False, False), ("HANA'S MOTHER", True, False), ("RIKU", True, False),
        ("PIRATES", True, True)]
    assert out[0]["text"] == "Good morning!"


def test_cc_lines_keep_tags_as_context(episode):
    episode[4] = [ev(2, 3, r"[RIKU]\NHi."), ev(1, 2, r"[door slams]")]
    assert [e["text"] for e in subs.cc_lines("x.mkv")] == ["[door slams]", "[RIKU] Hi."]


def test_song_spans_merge_nearby_lyrics(episode):
    episode[3] = [ev(10, 12, "la", "Lyrics"), ev(13, 15, "la", "Lyrics"), ev(40, 42, "la", "OP Karaoke"),
                  ev(20, 21, "talk", "Main")]
    assert subs.song_spans("x.mkv") == [(10, 15), (40, 42)]


# ------------------------------------------------------------------ real files through ffmpeg

ENGLISH_SRT = "1\n00:00:00,500 --> 00:00:01,500\nHello there\n\n2\n00:00:01,800 --> 00:00:02,600\nBye\n"
CC_SRT = "1\n00:00:00,500 --> 00:00:01,500\n[HANA]\nHello there\n"


@pytest.mark.ffmpeg
def test_reads_tracks_from_a_real_mkv(make_mkv):
    mkv = str(make_mkv(subs=[(ENGLISH_SRT, "eng", "English"), (CC_SRT, "eng", "English CC")]))
    tracks = subs.subtitle_tracks(mkv)
    assert [(t["lang"], t["title"]) for t in tracks] == [("eng", "English"), ("eng", "English CC")]
    assert [e["text"] for e in subs.english_lines(mkv)] == ["Hello there", "Bye"]
    cc = subs.cc_speaker_events(mkv)
    assert [(e["name"], e["start"], e["end"]) for e in cc] == [("HANA", 0.5, 1.5)]
