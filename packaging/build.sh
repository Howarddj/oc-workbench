#!/bin/sh
# Build dist/oc-workbench: one self-contained program. Needs "uv" and internet access.
set -e
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "Install uv first (pacman -S uv, or pip install uv)"; exit 1; }
# A uv-managed Python is built against an old glibc, so the result runs on old distros too,
# whichever distro you build on.
uv venv --clear --managed-python --python 3.12 .build-venv
uv pip install --python .build-venv/bin/python "PySide6-Essentials==6.8.*" pyinstaller
.build-venv/bin/pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/oc-workbench.spec
echo "Built dist/oc-workbench"
