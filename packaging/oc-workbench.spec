# PyInstaller recipe.
# Linux: one program that bundles only Python and Qt (both built against an old glibc); system
# libraries come from the machine it runs on, so it works across distros.
# Windows: one .exe. macOS: "OC Workbench.app".
import os
import sys

root = os.path.dirname(SPECPATH)
sys.path.insert(0, root)
from ocwb import __version__

linux, mac, windows = sys.platform.startswith("linux"), sys.platform == "darwin", sys.platform == "win32"
# sys.prefix is the build venv, sys.base_prefix the uv-managed Python.
bundled_roots = tuple(os.path.realpath(p) + os.sep for p in (sys.prefix, sys.base_prefix))
icon = None if linux else os.path.join(root, "build", "oc-workbench." + ("icns" if mac else "ico"))

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[root],
    datas=[(os.path.join(root, "ocwb", "data"), "ocwb/data")],
    hiddenimports=["PySide6.QtSvg", *(["PySide6.QtDBus"] if linux else ["certifi"])],
    excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "tkinter"],
)


def keep(entry):
    name, source = entry[0], entry[1]
    if "libqgtk3" in name:  # would drag in the build machine's whole GTK stack
        return False
    return os.path.realpath(source).startswith(bundled_roots)


if linux:
    a.binaries = [e for e in a.binaries if keep(e)]
pyz = PYZ(a.pure)

if mac:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="oc-workbench", console=False, upx=False)
    folder = COLLECT(exe, a.binaries, a.datas, name="oc-workbench", upx=False)
    app = BUNDLE(folder, name="OC Workbench.app", icon=icon,
                 bundle_identifier="io.github.howarddj.oc-workbench", version=__version__,
                 info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "12.0"})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="oc-workbench", console=linux, upx=False,
              icon=icon)
