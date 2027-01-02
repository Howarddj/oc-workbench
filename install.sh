#!/bin/bash
# Installs OC Workbench for your user (no root needed): ~/.local/bin + app menu entry.
#   ./install.sh               install, or update an older copy installed this way
#   ./install.sh --uninstall   remove it (backups and settings are kept)
set -e
D=$(cd "$(dirname "$0")" && pwd)
data=${XDG_DATA_HOME:-$HOME/.local/share}
bin=$HOME/.local/bin/oc-workbench
entry=$data/applications/oc-workbench.desktop
icon=$data/icons/hicolor/scalable/apps/oc-workbench.svg
refresh() {
    if command -v update-desktop-database >/dev/null; then
        update-desktop-database "$data/applications" 2>/dev/null || true
    fi
}
case "${1:-}" in
    "") ;;
    --uninstall) rm -f "$bin" "$entry" "$icon"; refresh; echo "✓ Removed."; exit 0 ;;
    *) echo "usage: ./install.sh [--uninstall]"; exit 2 ;;
esac
program=$D/oc-workbench
[ -f "$program" ] || program=$D/dist/oc-workbench     # a copy you built from source
[ -f "$program" ] || { echo "No built program found. Run packaging/build.sh first."; exit 1; }
install -Dm755 "$program" "$bin"
install -Dm644 "$D/packaging/oc-workbench.svg" "$icon"
sed "s|^Exec=oc-workbench|Exec=\"$bin\"|" "$D/packaging/oc-workbench.desktop" \
    | install -Dm644 /dev/stdin "$entry"
refresh
command -v pkexec >/dev/null || echo "! pkexec is missing: install polkit (Arch/Fedora/openSUSE) or pkexec (Debian/Ubuntu)"
if [ -x /usr/bin/oc-workbench ]; then
    echo "! A package-manager copy is also installed (/usr/bin/oc-workbench). Remove it to avoid having two."
fi
echo "✓ Installed. Open \"OC Workbench\" from your app menu, or run: $bin"
