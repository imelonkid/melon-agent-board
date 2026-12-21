#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
python3 -m unittest -v

node --test scripts/canvas.test.mjs scripts/model-editor.test.mjs
