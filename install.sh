#!/bin/sh
# Install for the current user (no root). "./install.sh --uninstall" removes it.
set -e
here=$(cd "$(dirname "$0")" && pwd)
data=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin
if [ "$1" = "--uninstall" ]; then
  rm -f "$bin/oc-workbench" "$data/applications/oc-workbench.desktop" \
        "$data/icons/hicolor/scalable/apps/oc-workbench.svg"
  echo "Removed."
  exit 0
fi
program=$here/oc-workbench
[ -x "$program" ] || program=$here/dist/oc-workbench
[ -x "$program" ] || { echo "No built program found. Run packaging/build.sh first."; exit 1; }
install -Dm755 "$program" "$bin/oc-workbench"
install -Dm644 "$here/packaging/oc-workbench.svg" "$data/icons/hicolor/scalable/apps/oc-workbench.svg"
mkdir -p "$data/applications"
sed "s|^Exec=oc-workbench|Exec=\"$bin/oc-workbench\"|" "$here/packaging/oc-workbench.desktop" \
  > "$data/applications/oc-workbench.desktop"
echo "Installed. Find OC Workbench in your app menu, or run $bin/oc-workbench"
