import os
import sys

from ocwb import __version__


def main():
    if "--version" in sys.argv:
        print(f"oc-workbench {__version__}")
        return 0
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "gnome" in desktop:
        # Native file chooser and dark-aware window borders.
        os.environ.setdefault("QT_QPA_PLATFORMTHEME", "xdgdesktopportal")
        os.environ.setdefault("QT_WAYLAND_DECORATION", "adwaita")
    os.environ.setdefault("QT_QPA_PLATFORM", "wayland;xcb")

    from PySide6.QtWidgets import QApplication

    from ocwb.ui.appearance import Appearance
    from ocwb.ui.window import Window

    app = QApplication(sys.argv)
    app.setApplicationName("oc-workbench")
    app.setDesktopFileName("oc-workbench")
    window = Window(Appearance(app))
    window.show()
    arguments = [a for a in app.arguments()[1:] if not a.startswith("-")]
    if arguments:
        window.open_path(arguments[0])
    window.check_app_update()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
