"""Make a short demo episode, so you can try the pipeline without any video of your own.

Two speakers have a 30-second conversation in Japanese, voiced by the Mac's built-in text-to-speech
(`say`), over a plain moving background. The MKV has a Japanese audio track plus an English
subtitle track and an English CC track with [NAME] speaker tags, like a real episode would.

usage: uv run python tools/make_demo.py [out-dir]     (default: demo/, which git ignores)
then:  bin/kikitori-add "demo/Kikitori Demo - S01E01 - Coffee First.mkv"
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
SR = 22050
GAP = 0.7  # seconds of silence between lines

# (speaker, Japanese, English)
SCRIPT = [
    ("HANA", "おはよう、リク！今日は何をするの？", "Morning, Riku! What are you doing today?"),
    ("RIKU", "図書館で日本語を勉強するつもりだよ。", "I'm going to study Japanese at the library."),
    ("HANA", "いいね。私も一緒に行ってもいい？", "Nice. Can I come too?"),
    ("RIKU", "もちろん！でも、その前にコーヒーを飲みたいな。", "Of course! But I want a coffee first."),
    ("HANA", "じゃあ、駅の近くの喫茶店に行こう。", "Then let's go to the café by the station."),
    ("RIKU", "あそこのケーキはとても美味しいんだよね。", "Their cake is really good, isn't it?"),
    ("HANA", "うん、早く食べたい！", "Yeah, I can't wait to eat it!"),
]
NAME = "Kikitori Demo - S01E01 - Coffee First.mkv"
# Japanese voices that ship with macOS (more can be added in System Settings → Accessibility → Spoken Content)
VOICES = {"HANA": ["Kyoko", "Flo", "Shelley"], "RIKU": ["Reed", "Eddy", "Rocko", "Otoya"]}


def pick_voices() -> dict[str, str]:
    listing = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, check=True).stdout
    # names look like "Kyoko" or "Reed (Japanese (Japan))"; the plain "Reed" would be the English voice
    japanese = [m[1] for m in re.finditer(r"^(.+?)[ \t]+ja_JP[ \t]", listing, re.M)]
    if not japanese:
        raise SystemExit("No Japanese voice found: add one in System Settings → Accessibility → Spoken Content "
                         "→ System voice → Manage Voices.")

    def find(name):
        return next((v for v in japanese if v == name or v.startswith(name + " (")), None)
    return {who: next((find(n) for n in prefs if find(n)), japanese[0]) for who, prefs in VOICES.items()}


def voice(text: str, who: str, tmp: Path, n: int = 0, sr: int = SR) -> np.ndarray:
    """Speak `text` with the macOS voice `who`; mono float32 samples at `sr`."""
    out = tmp / f"line{n}.wav"
    subprocess.run(["say", "-v", who, "--file-format=WAVE", f"--data-format=LEI16@{sr}", "-o", str(out), text],
                   check=True)
    audio, got = sf.read(str(out), dtype="float32")
    assert got == sr
    return audio if audio.ndim == 1 else audio.mean(axis=1)


def srt_time(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt(cues: list[tuple[float, float, str]]) -> str:
    return "\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n" for i, (a, b, text) in enumerate(cues, 1))


def make(out_dir: Path) -> Path:
    """Write the demo episode into out_dir and return its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / NAME
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        voices = pick_voices()
        track, english, cc, t = [np.zeros(int(SR * 1.0), dtype="float32")], [], [], 1.0
        for n, (who, jp, en) in enumerate(SCRIPT):
            clip = voice(jp, voices[who], tmp, n)
            dur = len(clip) / SR
            english.append((t, t + dur, en))
            cc.append((t, t + dur, f"[{who}]\n{en}"))
            track += [clip, np.zeros(int(SR * GAP), dtype="float32")]
            t += dur + GAP
        track.append(np.zeros(SR, dtype="float32"))
        audio = np.concatenate(track)
        sf.write(str(tmp / "ja.wav"), audio, SR)
        (tmp / "en.srt").write_text(srt(english), encoding="utf-8")
        (tmp / "cc.srt").write_text(srt(cc), encoding="utf-8")
        seconds = len(audio) / SR
        background = f"gradients=s=1280x720:c0=0x0b1026:c1=0x3a1c4f:c2=0x0e4a5c:n=3:speed=0.004:d={seconds:.2f}:r=30"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", background,
                        "-i", str(tmp / "ja.wav"), "-i", str(tmp / "en.srt"), "-i", str(tmp / "cc.srt"),
                        "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "28",
                        "-c:a", "aac", "-b:a", "128k", "-c:s", "ass",
                        "-metadata:s:a:0", "language=jpn", "-metadata:s:a:0", "title=Japanese",
                        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
                        "-metadata:s:s:1", "language=eng", "-metadata:s:s:1", "title=English CC",
                        str(dst)], check=True)
    return dst


def main():
    print(make(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "demo"))


if __name__ == "__main__":
    main()
