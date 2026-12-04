"""The local LLM in LM Studio, behind two optional extras: fixing mishearings (correct.py) and settling song
lyrics (songs.py). Without it, both are skipped and everything else runs the same.

Which model: "llm_model" in ~/.config/kikitori/config.json, an LM Studio model key as `lms ls` lists it.
The default, qwen3.6-35b-a3b-mlx, is a 38 GB download meant for a Mac with 64 GB of memory or more.
"llm_model": false turns the extras off.

Kikitori only ever loads a model that's already downloaded: it never downloads one. If the model is already
loaded (by you, under any name), that copy is used and left loaded. A copy Kikitori loads itself is unloaded
when it's done.

Check what Kikitori sees:  python -m kikitori.llm
"""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

# the same file as pipeline.CONFIG (video_cache lives there too)
CONFIG = Path.home() / ".config" / "kikitori" / "config.json"
DEFAULT_MODEL = "qwen3.6-35b-a3b-mlx"
SERVER = "http://localhost:1234"
CHAT = f"{SERVER}/v1/chat/completions"
LMS = shutil.which("lms") or str(Path.home() / ".lmstudio" / "bin" / "lms")
IDENTIFIER = "kikitori"  # the API name of a copy Kikitori loads, so it unloads only its own
CONTEXT = 32768  # tokens; a copy you load yourself with less still works, but long batches get split up
LOAD_ARGS = ["--context-length", str(CONTEXT), "--parallel", "4"]
SEE = "see README → LM Studio"


def model_key() -> str | None:
    """The configured LM Studio model key, or None when the LLM extras are turned off."""
    try:
        cfg = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        cfg = {}
    key = cfg.get("llm_model", DEFAULT_MODEL) if isinstance(cfg, dict) else DEFAULT_MODEL
    if not isinstance(key, str):  # false (or null) turns it off
        return None
    return key.strip() or None


def _models() -> list[dict]:
    """What LM Studio's server knows: [{key, size_bytes, loaded_instances: [{id, ...}]}]; [] if it isn't running.
    (/v1/models can't tell loaded from downloaded: with just-in-time loading on, it lists every download.)"""
    try:
        with urllib.request.urlopen(f"{SERVER}/api/v1/models", timeout=3) as r:
            return json.load(r)["models"]
    except Exception:
        return []


def _loaded() -> dict | None:
    """A loaded copy of the configured model: {id, config: {context_length, ...}}, or None."""
    key = model_key()
    for m in _models() if key else []:
        if m.get("key") == key and m.get("loaded_instances"):
            return m["loaded_instances"][0]
    return None


def model_id() -> str | None:
    """The API name of a loaded copy of the configured model, or None if there isn't one."""
    inst = _loaded()
    return inst["id"] if inst else None


def ready() -> bool:
    return model_id() is not None


def _downloaded() -> dict[str, int]:
    """{model key: size in bytes} of the models downloaded in LM Studio (from `lms ls`, no server needed)."""
    try:
        r = subprocess.run([LMS, "ls", "--json"], capture_output=True, text=True, timeout=60)
        return {m["modelKey"]: m.get("sizeBytes") or 0 for m in json.loads(r.stdout)}
    except Exception:
        return {}


def load(log=print) -> bool:
    """Make the configured model ready if it can be, logging why when it can't.
    Returns True only if this call loaded it: then the caller unloads it with unload() when done."""
    key = model_key()
    if not key:
        log("LM Studio: turned off in ~/.config/kikitori/config.json (\"llm_model\": false)")
        return False
    if ready():
        return False
    if not Path(LMS).exists():
        log(f"LM Studio isn't installed: mishearing fixes are skipped ({SEE})")
        return False
    size = _downloaded().get(key)
    if size is None:
        log(f"LM Studio: the model {key} isn't downloaded, so mishearing fixes are skipped. "
            f"Kikitori never downloads one: download it, or set \"llm_model\" in ~/.config/kikitori/config.json "
            f"to a model you have ({SEE})")
        return False
    subprocess.run([LMS, "server", "start"], capture_output=True)
    if ready():  # it was loaded in the app; the server just wasn't on
        return False
    log(f"LM Studio: loading {key} ({size / 1e9:.0f} GB)")
    r = subprocess.run([LMS, "load", key, "--identifier", IDENTIFIER, *LOAD_ARGS, "-y"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        why = next((ln.strip() for ln in reversed((r.stderr or r.stdout).splitlines()) if ln.strip()), "")
        log(f"LM Studio couldn't load {key}, so mishearing fixes are skipped. It may not fit in this Mac's "
            f"memory; a smaller model can ({SEE}). {why}".rstrip())
        return False
    return True


def unload():
    """Unload the copy load() loaded (never a model you loaded yourself)."""
    subprocess.run([LMS, "unload", IDENTIFIER], capture_output=True)


def status() -> str:
    """What Kikitori sees, for `python -m kikitori.llm`."""
    key = model_key()
    if not key:
        return "LLM extras: off (\"llm_model\": false in ~/.config/kikitori/config.json)"
    out = [f"Model: {key}" + (" (the default)" if key == DEFAULT_MODEL else " (from config.json)")]
    if not Path(LMS).exists():
        return "\n".join(out + [f"LM Studio: not installed ({SEE})"])
    size = _downloaded().get(key)
    out.append("Downloaded: no" if size is None else f"Downloaded: yes, {size / 1e9:.0f} GB")
    inst = _loaded()
    if inst:
        loaded = f"Loaded: yes, as \"{inst['id']}\""
        ctx = inst.get("config", {}).get("context_length")
        if ctx:
            loaded += f", {ctx}-token context"
        if ctx and ctx < CONTEXT:
            loaded += f" (Kikitori loads it with {CONTEXT}; with less, long batches get split up)"
    elif size is not None:
        loaded = "Loaded: no (the queue and bin/kikitori-add load it while they work)"
    else:
        loaded = "Loaded: no"
    return "\n".join(out + [loaded])


if __name__ == "__main__":
    print(status())
