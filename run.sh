#!/bin/sh
# Run from source (needs PySide6: see README).
cd "$(dirname "$0")" && exec python3 -m ocwb "$@"
