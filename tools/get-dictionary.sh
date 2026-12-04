#!/bin/zsh
# Download the latest JMdict (English) into data/ (not stored in git: ~110 MB unzipped).
set -euo pipefail
cd "${0:A:h}/.." && mkdir -p data && cd data
api=https://api.github.com/repos/scriptin/jmdict-simplified/releases/latest
url=$(curl -fsSL "$api" | grep -o '"browser_download_url": *"[^"]*/jmdict-eng-3[^"]*\.json\.zip"' | head -1 |
      sed -E 's/.*"(https[^"]+)"$/\1/')
[[ -n $url ]] || { echo "Couldn't find the JMdict download on GitHub (scriptin/jmdict-simplified)" >&2; exit 1; }
echo "downloading ${url##*/}"
curl -fL --progress-bar -o jmdict.zip "$url"
rm -f jmdict-eng-*.json(N) jmdict_index.pkl   # one version at a time; the word index is rebuilt on first use
unzip -o -q jmdict.zip && rm jmdict.zip
ls -la jmdict-eng-*.json
