# Kikitori

**聞き取り** (*kikitori*): listening comprehension.

Kikitori turns an anime episode from your own collection into a Japanese study track: karaoke subtitles
where every word lights up as it's said, in the speaker's color, with furigana and a pop-up dictionary
for any word you pause on. Everything runs on your Mac.

![Paused on a word: reading, romaji, dictionary meanings, and who said it](docs/screenshots/player-hover.png)

## Why

Watching with Japanese subtitles is a great way to learn, but regular subtitles don't help much. They
show a whole line at once, so you lose track of which sound is which word. Many shows don't have Japanese
subtitles at all, or the ones that exist are condensed and don't match what's actually said. Looking up
a word means pausing, typing it into a dictionary, and finding your place again.

Kikitori listens to the episode itself. It transcribes the Japanese audio, times every word to the
sound, and looks each word up ahead of time. While you watch, you can see exactly what's being said as
it's said. When something goes by too fast, pause, hover over the word and hear it again.

## What you get

- Each word lights up as it's spoken, colored by who's speaking
- Furigana over kanji, with an optional romaji line
- Pause and hover over any word to see its reading, romaji, dictionary meanings, dictionary form, a
  grammar note for particles and endings, and a ▶ button to hear it again
- English underneath: always, only when paused, or off (for weaning yourself off it)
- Line-by-line mode, replay a line, slow down
- A library view of your [Jellyfin](https://jellyfin.org) shows (optional), with a queue for making study
  tracks and your progress kept for each episode

![Karaoke subtitles: the word being said is highlighted](docs/screenshots/player.png)

Bring your own episodes: nothing here includes or downloads video, audio or subtitles. To try it without
any, `tools/make_demo.py` makes a 30-second demo episode with the Mac's built-in Japanese voices (that's
what the screenshots show).

## What you need

- **A Mac with Apple Silicon** (M1 or later) and macOS 13 or newer. Speech recognition runs on the Mac's
  GPU with [MLX](https://github.com/ml-explore/mlx), so Intel Macs, Linux and Windows aren't supported yet.
- **Memory:** 16 GB should be enough for everything except the optional LM Studio step. Its default model
  is a 38 GB download meant for a Mac with 64 GB or more. A smaller model works on a smaller Mac, and
  without one the step is simply skipped. See [LM Studio](#lm-studio-optional).
- **Disk:** about 8 GB. That's 1.6 GB of Python packages, 4.5 GB of speech models (downloaded the first
  time you process an episode), and 150 MB for the dictionary. Each processed episode also gets an MP4
  copy, about the size of the original video.
- **Tools:** [Homebrew](https://brew.sh), [uv](https://docs.astral.sh/uv/), `ffmpeg`, and Xcode's
  command line tools (for `git`, and to build the Mac app).
- **Optional:** [Jellyfin](https://jellyfin.org) to browse your library, and [LM Studio](https://lmstudio.ai)
  to fix mishearings. Both are covered below, including what happens without them.

## Setup

### 1. Install the tools

```sh
xcode-select --install          # git and the Swift compiler; skip if you already have them
# Homebrew: see https://brew.sh for the one-line installer, then:
brew install uv ffmpeg
```

### 2. Get the code, the Python packages and the dictionary

```sh
git clone https://github.com/kennethjsmith/kikitori.git
cd kikitori
uv sync                         # creates .venv with Python 3.12 and everything else (~1.6 GB)
tools/get-dictionary.sh         # JMdict, ~12 MB download (~110 MB unzipped), not stored in git
```

Optionally, check that everything installed properly. The tests take a few seconds and don't need any models:

```sh
uv run pytest
```

### 3. Try the demo episode

```sh
uv run python tools/make_demo.py
bin/kikitori-add "demo/Kikitori Demo - S01E01 - Coffee First.mkv"
bin/kikitori
```

`make_demo.py` voices a short conversation with macOS's Japanese text-to-speech. If it says there's no
Japanese voice, add one in System Settings → Accessibility → Spoken Content → System voice → Manage Voices.

`kikitori-add` runs the whole pipeline. The first time, it downloads about 4.5 GB of speech models, so give
it a while. After that, the demo takes under a minute. A 24-minute episode takes about 3–4 minutes on a
recent Mac, plus 3–10 minutes if LM Studio is fixing mishearings. `bin/kikitori` starts the local server and
opens http://localhost:8097. Your demo episode is under **Continue**.

![The home page without Jellyfin: a Connect banner, and episodes made from the command line](docs/screenshots/home-without-jellyfin.png)

### 4. Your own episodes

```sh
bin/kikitori-add "/path/to/Show Name - S01E03 - Episode Title.mkv"
```

- **Names:** episodes are expected to be named like `Show - S01E03 - Title.mkv` (or `Show - S01E03.mkv`),
  and movies like `Title (2004).mkv`. That's the Jellyfin/Sonarr convention, so your files are probably
  named that way already.
- **Audio:** the file needs a Japanese audio track. The one tagged `jpn` is used, or the first track if
  none is tagged.
- **Subtitles:** none are required, but each kind helps:
  - **English** subtitles show under the Japanese.
  - **English CC/SDH** subtitles with speaker tags like `[HANA]` give the speaker colors.
  - **Japanese** subtitles make the text more accurate. They can be embedded, or sit next to the video
    as `Show - S01E03 - Title.ja.srt`. They're checked against the audio, so condensed lines don't
    replace what was actually said.
- **Where things go:** the study track goes to `library/<episode-id>.json`, and a browser-playable MP4 to
  `~/Movies/Kikitori/<show>/`. To put the MP4s somewhere else (an external drive, say), create
  `~/.config/kikitori/config.json` containing `{"video_cache": "/Volumes/Drive/Kikitori"}`.

Character names help speech recognition. Add the show's names (English → Japanese) to `data/names.json`,
following the examples there.

### 5. The Mac app (optional)

```sh
app/build.sh
```

This builds **Kikitori.app** (a native window around the local server), installs it to `~/Applications`
and adds it to the Dock. The app starts the server if it isn't running. The server keeps running after you
quit the app, so queued episodes keep processing. The app runs the code from the folder you built it in,
so don't move the folder afterwards (or rebuild if you do).

## Jellyfin (optional)

With Jellyfin connected, Kikitori becomes a library app:

- Your shows and movies with Japanese audio are listed with their artwork.
- **Make study track** on an episode puts it in the processing queue (the Queue page shows progress, and
  the log is in `logs/queue.log`).
- Finishing an episode in Kikitori marks it as watched in Jellyfin.

Jellyfin itself isn't changed: Kikitori only reads your library and sets the watched flag.

**To connect:**

1. In Jellyfin, go to **Dashboard → API Keys**, press **+**, name the key "Kikitori" and copy it.
2. In Kikitori, open **Settings** and enter the server address (`http://localhost:8096` if Jellyfin runs
   on the same Mac), paste the key, and optionally enter the Jellyfin user whose watched status you want.
   Then press **Save and test**.

The key is saved only on your Mac, in `~/.config/kikitori/jellyfin.json` (readable by you only). It's only
ever sent to the Jellyfin address it was saved with: to change the address in Settings, paste the key again.

Kikitori opens the episode files at the paths Jellyfin reports. If Jellyfin runs on another machine, its
paths (`/data/anime/…`) won't exist on your Mac and queued episodes will fail. For now, run Jellyfin on
the same Mac, or mount the media at the same path. Mapping paths is one of the
[first issues](docs/first-issues.md).

**Without Jellyfin**, everything else works. The Home page shows a *Connect Jellyfin* banner and the
episodes you've processed with `bin/kikitori-add`. Shows and Movies stay empty, and watched status
isn't synced.

## LM Studio (optional)

Speech recognition sometimes mishears: a homophone written with the wrong kanji, or a name garbled. For
lines that have no Japanese subtitle to check against, a local LLM in [LM Studio](https://lmstudio.ai)
suggests fixes, using the English captions as context. The LLM sometimes paraphrases instead of fixing,
so every suggestion is checked against the audio. A fix is kept only if it sounds at least as much like
what was said as the original.

The same model also settles the lyrics of openings and endings, which every episode of a show shares.

**Which model.** The default is **Qwen3.6 35B A3B** (`qwen3.6-35b-a3b-mlx`). It's a 38 GB download and wants
a Mac with 64 GB of memory or more, so most Macs can't run it. That's fine: any instruct model LM Studio can
run will do. A smaller model suggests fewer and worse fixes, but every suggestion is still checked against
the audio, so a weaker model mostly means fewer fixes rather than wrong ones.

**Kikitori never downloads a model.** It only uses one you've already downloaded in LM Studio. If the model
it's set to use isn't there, the step is skipped and the log says so.

**To set it up:**

1. Install LM Studio and its command line tool, `lms` (see [LM Studio's CLI docs](https://lmstudio.ai/docs/cli)).
2. Download a model in LM Studio. LM Studio tells you whether a model fits your Mac before you download it.
   Leave some room: the speech models need a few GB of their own while an episode is processed, and the
   LLM stays loaded the whole time.
3. Unless it's the default model, tell Kikitori its model key (the name `lms ls` shows) in
   `~/.config/kikitori/config.json`:

   ```json
   {"llm_model": "your-model-key"}
   ```

   If the file already has `video_cache`, add `llm_model` next to it.
4. Check what Kikitori sees: `uv run python -m kikitori.llm` shows the model, and whether it's downloaded
   and loaded.

`bin/kikitori-add` and the app's queue load the model while they work and unload it after. If you've loaded
it yourself in LM Studio, they use your copy and leave it loaded. Kikitori loads it with a 32,768-token
context; with less, long batches of lines get split into smaller ones.

**To turn it off**, even with LM Studio running, set `{"llm_model": false}` in the same file.

**Without LM Studio** (or with the step turned off, or without the model), the step is skipped with a log
line (`no LM Studio model loaded: skipping transcription fixes`) and everything else runs the same. Lines
show what speech recognition heard, or the Japanese subtitles when the episode has them. Hovering over a
word shows where its line came from. Song lyrics are then the most common reading across episodes, without
an English translation.

## Using the player

| Key | | Key | |
|---|---|---|---|
| Space | play / pause | K | furigana on/off |
| ← / → | previous / next line | R | romaji on/off |
| S | replay this line | E | English: always → when paused → off |
| P | line by line (pause after each) | H | hovering the subtitles pauses |
| [ / ] | slower / faster | F | fullscreen |
| Click a word | hear it again | ? | help |

## Where things are kept

| What | Where | In git? |
|---|---|---|
| Jellyfin address and key | `~/.config/kikitori/jellyfin.json` | no |
| Where MP4s go, which LM Studio model | `~/.config/kikitori/config.json` (`video_cache`, `llm_model`) | no |
| Study tracks | `library/*.json` | no |
| Intermediate files per episode (audio, transcripts, reports) | `work/<episode-id>/` | no |
| Watch progress, queue | `data/progress.json`, `data/queue.json` | no |
| Voice samples learned from your episodes | `data/voices/` | no |
| Opening/ending lyrics learned from your episodes | `data/songs/` | no |
| Speaker colors for your shows (edit a color here) | `data/characters.local.json` | no |
| Example speaker colors, character names, grammar notes | `data/characters.json`, `data/names.json`, `data/grammar.json` | yes |
| Logs | `logs/server.log`, `logs/queue.log` | no |

## Privacy

Everything runs on your Mac. The server listens only on `127.0.0.1:8097`. It answers only its own pages,
so other websites open in your browser can't send it requests. Other accounts on the same Mac can still
reach the port (the library, the queue, your study tracks), so Kikitori is meant for a Mac you don't share
with people you don't trust. Nothing is uploaded. The only things
downloaded are the Python packages, the dictionary, and the speech models (from Hugging Face and
PyTorch's servers) the first time they're needed.

## Troubleshooting

- **`uv isn't installed`**: install it with `brew install uv`, or see https://docs.astral.sh/uv/.
- **The app window stays dark**: the server didn't start. Look at `logs/server.log`, or run `bin/kikitori`
  in Terminal to see the error.
- **A queued episode failed**: the Queue page shows the last error, and `logs/queue.log` has the whole run.
  To retry from the command line: `bin/kikitori-add "/path/to/the file.mkv"`. Finished stages are cached,
  so it picks up where it stopped.
- **"video drive not connected"**: the MP4 lives in your `video_cache` folder, and that drive isn't
  mounted.
- **Mishearing fixes are skipped**: `uv run python -m kikitori.llm` shows which model Kikitori is looking
  for and whether LM Studio has it downloaded and loaded. See [LM Studio](#lm-studio-optional).
- **Wrong song lyrics**: openings and endings get the same lyrics in every episode, from
  `data/songs/<show>/`. Fix a line's `text` or `english` there, set `"locked": true` so new episodes don't
  change it back, then run `uv run python -m kikitori.songs apply "<show>"` to update every episode. For
  episodes made before songs were added: `uv run python -m kikitori.songs scan "<show>"`.
- **Wrong words or timing**: see *Checking quality* in [CONTRIBUTING.md](CONTRIBUTING.md). Rerun one stage
  with `--redo`, e.g. `uv run python -m kikitori.pipeline --redo whisper "/path/to/file.mkv"`.

## Contributing

Ideas and fixes are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers the dev setup, tests, code layout
and how the pipeline fits together. [docs/first-issues.md](docs/first-issues.md) lists good places to start.

## License and credits

Code: MIT, see [LICENSE](LICENSE).

Dictionary: [JMdict](https://www.edrdg.org/jmdict/j_jmdict.html) by the Electronic Dictionary Research and
Development Group, CC BY-SA 4.0, via [jmdict-simplified](https://github.com/scriptin/jmdict-simplified).
It's downloaded by `tools/get-dictionary.sh`, not included here.

Built on [Whisper](https://github.com/openai/whisper) (via [MLX Whisper](https://github.com/ml-explore/mlx-examples)),
[Demucs](https://github.com/facebookresearch/demucs), the [MMS](https://github.com/facebookresearch/fairseq/tree/main/examples/mms)
forced aligner in torchaudio, [SpeechBrain](https://speechbrain.github.io)'s ECAPA speaker model,
[fugashi](https://github.com/polm/fugashi) with UniDic, and [cutlet](https://github.com/polm/cutlet).
The models are downloaded on first use under their own licenses. Note that the MMS model weights are
licensed for non-commercial use.
