import os
import sys

from ocwb import __version__, appupdate


def self_test(app, window):
    """Used by the builds: does the packaged program reach what it needs on this system?"""
    from PySide6.QtCore import QTimer

    from ocwb import system, updater
    window.show()
    QTimer.singleShot(1500, app.quit)
    app.exec()
    context = updater.ssl_context()
    parts = system.efi_partitions() if not system.WINDOWS or system.is_admin() else []
    # A windowed Windows program has no console, so the exit code is the result.
    print(f"oc-workbench {__version__}: {len(context.get_ca_certs())} certificates, "
          f"{len(parts)} EFI partitions, install kind {appupdate.kind()}")
    for part in parts:
        print(f"  {part['device']}  {part['size']}  {part['label']}  {part['mountpoint']}")
    return 0


def main():
    if "--version" in sys.argv:
        print(f"oc-workbench {__version__}")
        return 0
    if sys.platform.startswith("linux"):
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
    if "--self-test" in sys.argv:
        return self_test(app, Window(Appearance(app)))
    window = Window(Appearance(app))
    window.show()
    appupdate.clean_up()
    arguments = [a for a in app.arguments()[1:] if not a.startswith("-")]
    if arguments:
        window.open_path(arguments[0])
    if "--open-efi" in app.arguments():     # restarted as administrator to do this
        window.open_efi()
    window.check_app_update()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
