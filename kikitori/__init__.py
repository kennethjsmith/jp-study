import os

# Apps opened from Finder/Dock (Kikitori.app starts the server) get launchd's bare PATH,
# which lacks Homebrew, so ffmpeg/ffprobe aren't found. Add it here so the server and the
# pipeline jobs it spawns can run them however the server was started.
_path = os.environ.get("PATH", "").split(os.pathsep)
os.environ["PATH"] = os.pathsep.join(
    _path + [d for d in ("/opt/homebrew/bin", "/usr/local/bin") if d not in _path])
