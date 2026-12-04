# Good first issues

Small, well-scoped things to start with. Each one says why it matters, where to look, and what "done"
looks like. They're drafts for GitHub issues: if you pick one up, open an issue (or comment on it) so
nobody else does the same one. [CONTRIBUTING.md](../CONTRIBUTING.md) explains the setup and the tests.

---

## 1. A clear message when the dictionary hasn't been downloaded

**Why:** if you skip `tools/get-dictionary.sh`, processing an episode crashes deep in `nlp.py` with
`TypeError: expected str, bytes or os.PathLike object, not NoneType`, which doesn't tell you what to do.

**Where:** `kikitori/nlp.py`: `JMDICT_JSON` is `None` when no `data/jmdict-eng-*.json` exists, and
`jmdict()` / `_build_index()` open it anyway.

**Done when:** a missing dictionary stops with a message like *"The dictionary isn't downloaded yet: run
tools/get-dictionary.sh"*, ideally before the slow audio stages start (a check at the top of
`pipeline.process()`). Add a test in `tests/test_nlp.py` (monkeypatch `nlp.JMDICT_JSON` to `None`).

**Size:** small · Python

---

## 2. Queueing without Jellyfin returns an empty error

**Why:** `POST /api/queue` catches every exception and returns `{"error": ""}` with status 502 when Jellyfin
isn't set up, because `str(NotConfigured())` is empty. The UI then shows a blank alert.

**Where:** `kikitori/server.py`, `do_POST`, the `/api/queue` branch. The other Jellyfin routes already
return `409 {"error": "jellyfin-not-configured"}` through `_api()`.

**Done when:** queueing without Jellyfin gives the same 409 as the other routes, and the UI shows something
helpful. Add a test next to `test_queue_an_episode` in `tests/test_server.py`.

**Size:** small · Python, a little JS

---

## 3. A `--no-llm` switch for the pipeline

**Why:** sometimes you want one run that doesn't touch LM Studio even though it's running: to compare
results with and without the fix step, to keep a model you're using loaded, or for reproducible
checks. `"llm_model": false` in `config.json` does this, but for every run until you change it back.

**Where:** `main()` and `stage_correct()` in `kikitori/pipeline.py`, and `learn()` in `kikitori/songs.py`.
Everything asks `kikitori/llm.py` whether a model is ready, so a switch there may be all it takes.
`bin/kikitori-add` passes its arguments through to the pipeline (with `--load-llm`).

**Done when:** `python -m kikitori.pipeline --no-llm file.mkv` and `bin/kikitori-add --no-llm file.mkv` skip
the fix step without asking LM Studio anything (and without loading a model). Mention it in the README.

**Size:** small · Python

---

## 4. Keep your own speaker colors out of git

**Why:** `data/characters.json` is tracked in git (it ships example colors), but the pipeline adds every
new speaker from your episodes to it. After processing anything, `git status` shows it modified, and it's
easy to commit your own shows' characters by accident.

**Where:** `_ensure_colors()` and `palette()` in `kikitori/speakers.py`. `data/voices/` is already
git-ignored for the same reason.

**Done when:** new colors go to a git-ignored file (for example `data/characters.local.json`, or
`~/.config/kikitori/`), merged over the shipped examples when reading. Existing installs keep their colors.
Extend `tests/test_speakers.py`.

**Size:** small–medium · Python

---

## 5. Compound words split with the wrong reading (日本語 → にっぽん + ご)

**Why:** UniDic splits some everyday compounds into parts, and the parts can get a reading that's wrong in
context. 日本語 shows as 日本 (にっぽん) + 語 (ご), and the dictionary pop-up shows two words instead of
"Japanese (language)". The demo episode has an example at 0:05 (Riku's first line).

**Where:** `kikitori/nlp.py`. `_merge_expressions()` already joins particle + verb sequences that JMdict lists
as one expression. A similar pass could join noun + noun/suffix runs when JMdict has the whole compound,
taking the reading from JMdict.

**Done when:** 日本語 is one word read にほんご, and words that shouldn't merge stay apart (add a few cases
to `tests/test_nlp.py`, and the words to `tests/fixtures/jmdict-mini.json`). Process the demo episode
before and after, and check that nothing else changed for the worse.

**Size:** medium · Python, some Japanese

---

## 6. Map Jellyfin's file paths to this Mac's

**Why:** Kikitori opens episode files at the path Jellyfin reports. When Jellyfin runs on a NAS or in Docker,
that path (`/data/anime/Show/…`) doesn't exist on the Mac, even if the same files are mounted at
`/Volumes/anime/Show/…`, so queued episodes fail.

**Where:** `kikitori/server.py`: the `/api/queue` POST passes `it["Path"]` to the queue, and `library()` /
`episode_view()` match study tracks by path. The settings go in `~/.config/kikitori/config.json` or the
Jellyfin settings.

**Done when:** a setting like `"path_map": {"/data/anime": "/Volumes/anime"}` is applied wherever a Jellyfin
path is used. Optionally, add a field on the Settings page. Test with the `fake_jellyfin` fixture.

**Size:** medium · Python, a little JS

---

## 7. Check that the Mac app still compiles, in CI

**Why:** CI runs the Python tests, but nothing checks `app/main.swift`, so a typo there would only show up
when someone runs `app/build.sh`.

**Where:** `.github/workflows/tests.yml` (the runner is macOS, so `swiftc` is there), `app/build.sh`.

**Done when:** CI compiles the app (for example
`swiftc -O app/main.swift -o "$RUNNER_TEMP/Kikitori" -framework Cocoa -framework WebKit`) without installing
it or touching the Dock.

**Size:** small · GitHub Actions

---

## 8. A browser smoke test for the player

**Why:** `web/player.js` (karaoke highlighting, the word pop-up, keyboard shortcuts) has no tests. The pieces
are already there: `tools/make_demo.py` makes an episode, the server can run on any port, and Playwright
is a dev dependency (`tools/shoot.py` uses it).

**Where:** a new `tests/test_player.py`, marked so it doesn't run by default (for example `browser`, and
`models` since it needs a processed demo episode). It could also use a small hand-written study track
JSON plus the `make_mkv` fixture's video, so no models are needed.

**Done when:** a test opens the player, seeks to a time, checks that the right word has the `now` class,
hovers over a word and checks the pop-up text. Document how to run it in CONTRIBUTING.md.

**Size:** medium · JS/HTML, Playwright
