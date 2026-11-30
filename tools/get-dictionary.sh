#!/bin/zsh
# Download the latest JMdict (English) into data/ (not stored in git: ~110 MB).
cd "${0:A:h}/.." && mkdir -p data && cd data
gh release download -R scriptin/jmdict-simplified -p 'jmdict-eng-3*.json.zip' --clobber
unzip -o -q jmdict-eng-*.json.zip && rm jmdict-eng-*.json.zip && rm -f jmdict_index.pkl
ls -la jmdict-eng-*.json
