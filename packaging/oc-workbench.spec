# PyInstaller recipe. Bundles only Python and Qt (both built against an old glibc);
# system libraries come from the machine the program runs on, so it works across distros.
import os
import sys

root = os.path.dirname(SPECPATH)
# sys.prefix is the build venv, sys.base_prefix the uv-managed Python.
bundled_roots = tuple(os.path.realpath(p) + os.sep for p in (sys.prefix, sys.base_prefix))

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[root],
    datas=[(os.path.join(root, "ocwb", "data"), "ocwb/data")],
    hiddenimports=["PySide6.QtDBus", "PySide6.QtSvg"],
    excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "tkinter"],
)


def keep(entry):
    name, source = entry[0], entry[1]
    if "libqgtk3" in name:  # would drag in the build machine's whole GTK stack
        return False
    return os.path.realpath(source).startswith(bundled_roots)


a.binaries = [e for e in a.binaries if keep(e)]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="oc-workbench", console=True, upx=False)
