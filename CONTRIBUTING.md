# Contributing to Kikitori

Thanks for helping! Bug reports, fixes, better grammar notes and new ideas are all welcome. For anything
big, open an issue first so we can talk it through. [docs/first-issues.md](docs/first-issues.md) has a list
of smaller, well-scoped things to start with.

## Dev setup

Follow the [README setup](README.md#setup) (tools, `uv sync`, dictionary). `uv sync` also installs the dev
tools: pytest, plus Playwright for `tools/shoot.py`, which drives your installed Google Chrome, so no
browser download is needed.

The demo episode is the quickest way to get a study track to work with. It doesn't need any video files,
Jellyfin or LM Studio:

```sh
uv run python tools/make_demo.py
bin/kikitori-add "demo/Kikitori Demo - S01E01 - Coffee First.mkv"
```

### Running your copy

`bin/kikitori` starts the server on port 8097 and opens it. If you also use the Mac app, it's already on
8097, so run your working copy on another port:

```sh
KIKITORI_PORT=8197 bin/kikitori         # or: uv run python -m kikitori.server --port 8197
```

What needs a restart after a change:

| You changed | To see it |
|---|---|
| `web/*` (the UI) | reload the page |
| the pipeline (`pipeline.py`, `nlp.py`, `align.py`, …) | nothing: every job is a fresh process. Already-made study tracks keep their old output until reprocessed |
| `server.py`, `jellyfin.py`, `jobs.py`, `llm.py` | restart the server. Check the Queue page first, because stopping the server stops a running job |
| `app/main.swift` | `app/build.sh` |

## Tests

```sh
uv run pytest                    # the default: ~140 fast tests, a few seconds, no models/GPU/Jellyfin needed
```

That's also what CI runs, on a macOS (Apple Silicon) runner, for every push and pull request
([.github/workflows/tests.yml](.github/workflows/tests.yml)).

Slower tests are marked, and they're left out unless you ask for them:

| Marker | Needs | Run with |
|---|---|---|
| `models` | the speech models (~4.5 GB download the first time) | `uv run pytest -m models` |
| `gpu` | an Apple Silicon GPU (Whisper, and the whole pipeline on the demo episode) | `uv run pytest -m "models or gpu"` |
| `jellyfin` | your real Jellyfin set up in the app (read-only: it asks for the server info) | `uv run pytest -m jellyfin` |
| `ffmpeg` | `ffmpeg` on PATH (skipped automatically when it's missing) | runs by default |

`uv run pytest -m ""` runs everything. The model tests make their Japanese speech with macOS's `say`, so
they need a Japanese voice installed (see the README's demo step).

What the test setup does for you (`tests/conftest.py`):

- **Your data is never touched.** Every test gets throwaway folders for the settings in
  `~/.config/kikitori`, the queue, progress, study tracks, voice bank, songs, speaker colors and logs.
  If you add a module-level path into `data/`, `work/`, `library/` or `logs/`, `tests/test_sandbox.py`
  fails until `isolated` in `conftest.py` redirects it too.
- **The dictionary is a tiny stand-in.** `tests/fixtures/jmdict-mini.json` has a few hand-written entries
  in JMdict's format, so tests don't need the 110 MB download. Add an entry there if your test needs a word.
- **LM Studio is never called.** To the code under test it looks not installed, so nothing is loaded, and
  `correct._ask` and `songs._chat` raise if anything tries to ask it; stub them with `monkeypatch`, as in
  `tests/test_correct.py`. `tests/test_llm.py` has a fake `lms` for testing the loading itself.
- **A fake Jellyfin** (`fake_jellyfin` fixture) answers the handful of API calls Kikitori makes, so the
  library, queue, settings and watched-sync code is tested without a server.
- **Helpers:** `chars("テキスト", start)` makes per-character timings like the Whisper stage produces,
  `write_study()` writes a study track, `LiveServer` runs the real HTTP handler on a free port, and
  `make_mkv()` builds a small MKV with subtitle tracks via ffmpeg.

When you fix a bug, add a test that fails without the fix. For pipeline changes that affect timing or text,
also do the quality check below.

### Checking quality

Unit tests can't tell you whether highlights still match the voices. Before and after a pipeline change,
process an episode (or the demo) and check:

```sh
uv run python tools/check_timing.py <episode-id> --n 50     # transcribes the audio around sampled words
uv run python tools/shoot.py <episode-id> /tmp/shots 12.5 30 --hover 3 [--port 8197]   # screenshots via Chrome
```

`check_timing` cuts the vocal track at each sampled word's highlight start and end and transcribes both
clips. The word should be audible by the end, and not before the start. Timing is the easiest thing to
break, so please include the before/after numbers in your pull request.

## Code layout

```
kikitori/            Python package (no framework; standard library HTTP server)
  pipeline.py          the episode pipeline: stages, caching, writes library/<id>.json   (python -m kikitori.pipeline)
  subs.py              reads the episode's subtitle tracks: English dialogue, CC [NAME] tags, song spans
  reference.py         Japanese subtitles as a reference: compares them with what was heard, using the audio
  correct.py           LLM fixes for mishearings via LM Studio's OpenAI-style API; retime() carries timings over
  llm.py               the LM Studio model: which one ("llm_model" in config.json), loaded only if downloaded   (python -m kikitori.llm)
  nlp.py               Japanese text -> study words: fugashi/UniDic tokens, furigana, romaji, JMdict, grammar notes
  align.py             MMS forced alignment (word timing) and ctc_nll(), the "does this text fit the audio" score
  songs.py             openings/endings: found by their audio, lyrics worked out once per show   (python -m kikitori.songs)
  speakers.py          speaker colors: CC-tagged lines as voice samples, ECAPA voice matching for the rest
  server.py            local web server: study tracks, video with Range requests, progress, Jellyfin proxy, queue API
  jellyfin.py          small read-mostly Jellyfin client (settings in ~/.config/kikitori/jellyfin.json)
  jobs.py              background queue: runs the pipeline as a subprocess, one episode at a time
web/                 the UI: plain HTML/CSS/JS, no build step
  index.html, app.js   library pages: home, shows, movies, queue, settings (hash routes like #/show/<id>)
  player.js            the player: karaoke rendering, word pop-up, keys, progress
app/                 the Mac app: main.swift (a WKWebView window) and build.sh
bin/                 kikitori (start + open), kikitori-add (process files from the command line)
tools/               get-dictionary.sh, make_demo.py, check_timing.py, shoot.py
data/                names.json (character names per show), characters.json (example speaker colors),
                     grammar.json (hand-written notes); downloaded/learned files here are git-ignored,
                     including characters.local.json (colors the pipeline gives your shows' speakers)
tests/               pytest suite (see above)
```

Generated folders, all git-ignored: `work/<episode-id>/` (per-stage cache), `library/` (study tracks),
`logs/`, `demo/`.

## How the pipeline fits together

`python -m kikitori.pipeline <file.mkv>` (or `bin/kikitori-add`, or the app's queue) takes one episode
through these stages. Each one caches its output in `work/<episode-id>/`, so a rerun only redoes what's
missing. `--redo audio,whisper,correct,speakers` forces a stage.

```
episode.mkv
  │
  ├─ subtitle tracks ───────── subs.py: English dialogue, CC [NAME] speaker tags, song spans
  │
  1. Audio       ffmpeg extracts the Japanese track → demucs separates the voices   → vocals.wav (16 kHz)
  2. Transcribe  Whisper large-v3 (MLX), prompted with character names           → whisper.json
                 → per-character timings, split into display lines (pauses, sentence ends)
  3. Reference   if there are Japanese subtitles (embedded or .ja.srt):           → reference.json
                 subtitle text wins unless it clearly doesn't fit the audio
  4. Correct     lines with no subtitle match: LM Studio suggests fixes,          → corrections.json
                 each one checked against the audio (skipped without LM Studio)
  5. Words       nlp.py: tokens, readings, furigana, romaji, JMdict, grammar notes
  6. Songs       songs.py: openings/endings found by audio fingerprint, their     → data/songs/<show>/
                 lyrics worked out once per show and put in every episode
  7. Timing      align.py: MMS forced alignment of each line's romanized reading  (falls back to Whisper's times)
  8. Speakers    speakers.py: CC-tagged lines → voice bank (data/voices/<show>.json) → match the rest  → embeddings.npz
  9. Video       remux (no re-encode) to MP4 with the Japanese audio            → <video_cache>/<show>/<id>.mp4
  │
  └─ library/<episode-id>.json   (served by server.py, played by web/player.js)
```

**Songs** are the odd stage out, because they're shared across episodes. An opening or ending is the same
recording every episode, often without subtitles, so speech recognition on singing would give different
lyrics each time. `songs.py` finds each song by a log-mel fingerprint (a new song is a long stretch of
audio two episodes of a show share, minus subtitled dialogue such as recaps). It lines up the takes from
every episode it has heard the song in, lets the local LLM settle each line's words when LM Studio is on,
translates the lyrics once, and puts the same timed lyrics into every episode, updating the ones already
made. Songs are stored in `data/songs/<show>/` (git-ignored); the docstring at the top of `songs.py`
covers editing a song by hand and `python -m kikitori.songs scan|apply|list`.

A few ideas run through the whole pipeline:

- **Character timings travel with the text.** Whisper's word times are spread over their characters, and
  when text is replaced (by a subtitle line or an LLM fix), `correct.retime()` carries the timings over by
  aligning old and new text. Forced alignment then refines word times against the audio.
- **The audio is the referee.** `align.ctc_nll(audio, sr, t0, t1, text)` scores how well a text explains a
  clip (lower is better). Same clip, two texts, directly comparable. Subtitle lines and LLM fixes are kept
  only when they fit the sound. `pipeline.homophone_fix()` lets through kanji-only changes that keep the
  same reading, since the acoustic model can't hear kanji.
- **Unsure means leave it alone.** Forced alignment falls back to Whisper's timing when its confidence is
  low, and voice matching leaves a line uncolored unless it's clearly one character.

### The study track format

`library/<episode-id>.json`, abridged:

```jsonc
{
  "id": "kikitori-demo-s01e01", "show": "Kikitori Demo", "title": "Coffee First", "season": 1, "episode": 1,
  "video": "~/Movies/Kikitori/Kikitori Demo/kikitori-demo-s01e01.mp4", "source": "/path/to/the.mkv",
  "jellyfin_id": null,
  "speakers": {"Hana": "#ff6b6b", "Riku": "#ffb347"},          // data/characters.json + characters.local.json
  "english": [{"start": 4.82, "end": 8.06, "text": "I'm going to study Japanese at the library.", "style": "Default"}],
  "lines": [{
    "start": 4.734, "end": 7.208, "text": "図書館で日本語を勉強するつもりだよ",
    "src": "speech",               // speech | subs | subs-only: where the text came from
    "spk": "Riku", "spk_src": "cc",  // cc (tagged) | voice (matched, with spk_conf)
    "align": 0.54,                 // mean forced-alignment confidence
    "words": [{
      "t": "勉強", "r": "べんきょう", "rom": "benkyou", "ruby": [["勉強", "べんきょう"]],
      "pos": "noun", "base": "勉強",
      "dict": {"head": "勉強", "kana": "べんきょう", "senses": [{"pos": ["noun", "suru verb"], "gloss": ["study"]}]},
      "start": 5.881, "end": 6.323,  // after forced alignment (ws/we keep Whisper's guess, as = confidence)
      "p": 1.0                       // Whisper's probability for the word
    }]
  }]
}
```

Other word fields: `note` (grammar note), `breakdown` (the parts of a conjugated word), `proper` (a name),
`punct`, and `gap` (follows a space). Other line fields: `song` (inside an opening or ending) and `ref_spk`
(speaker tag from the Japanese subtitles).

### The server API

All routes answer only requests from the app's own pages (the `Host` and `Origin` checks in
`Handler._local_only`).

| Route | |
|---|---|
| `GET /api/episodes` | study tracks (+ Jellyfin watched flag) |
| `GET /api/episode/<id>` | one study track |
| `GET /video/<id>` | the MP4, with Range support |
| `GET/POST /api/progress[/<id>]` | watch position per episode |
| `GET /api/library`, `GET /api/show/<id>` | Jellyfin shows/movies with Japanese audio, and one show's episodes |
| `GET /img/<item>/<kind>` | Jellyfin artwork, cached in `data/cache/images` |
| `GET/POST /api/settings` | Jellyfin connection |
| `GET/POST /api/queue`, `DELETE /api/queue/<job>`, `POST /api/queue/clear` | processing queue |
| `POST /api/played/<id>` | mark the linked Jellyfin item watched |

## Style

- Plain Python 3.12, standard library first. No web framework, and no build step for the UI.
- Match the code around you: short functions, a docstring that says *why*, lines up to about 120
  characters. No formatter is enforced.
- Write UI text and docs in plain, friendly words. Learners use this, not engineers.
- Keep personal details out of commits: no media file names, home paths, server addresses or keys.
  `data/voices/`, `data/songs/`, `data/characters.local.json` (your speaker colors) and everything
  generated are git-ignored. `data/names.json` is in git: add a show's names there only if you mean to share
  them.

## Pull requests

1. Branch from `main`.
2. `uv run pytest` passes. For pipeline changes, include `check_timing` numbers from before and after.
3. In the description, say what changed, why, and how you checked it.
