#!/bin/zsh
cd "$(dirname "$0")" || exit 1
mkdir -p inbox work output
echo "=== Starting Clipping Engine Studio (http://127.0.0.1:8787) ==="
PYTHONPATH=src /usr/bin/python3 -m clipping_engine.cli studio --port 8787
