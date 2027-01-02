#!/bin/sh
# Build the program for the system this runs on: dist/oc-workbench (Linux), dist/oc-workbench.exe
# (Windows, from Git Bash) or "dist/OC Workbench.app" (macOS). Needs "uv" and internet access.
set -e
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "Install uv first (pacman -S uv, or pip install uv)"; exit 1; }
# A uv-managed Python is built against an old glibc, so the result runs on old distros too,
# whichever distro you build on.
uv venv --clear --managed-python --python 3.12 .build-venv
case "$(uname -s)" in
    Linux) python=.build-venv/bin/python; extra= ;;
    Darwin) python=.build-venv/bin/python; extra="certifi pillow" ;;
    *) python=.build-venv/Scripts/python.exe; extra="certifi pillow" ;;
esac
# shellcheck disable=SC2086
uv pip install --python "$python" "PySide6-Essentials==6.8.*" pyinstaller $extra
rm -rf build
[ -z "$extra" ] || "$python" packaging/make_icons.py
# No --clean: it would delete the icons just made.
"$python" -m PyInstaller --noconfirm --distpath dist --workpath build/work packaging/oc-workbench.spec
echo "Built in dist/"
