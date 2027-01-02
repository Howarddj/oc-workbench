"""Follow the desktop's light/dark preference and accent colour on any desktop."""
import configparser
import os
import re
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPalette

from .. import system

PORTAL = ["--session", "--dest", "org.freedesktop.portal.Desktop",
          "--object-path", "/org/freedesktop/portal/desktop"]
GNOME_ACCENTS = {"blue": "#3584e4", "teal": "#2190a4", "green": "#3a944a", "yellow": "#c88800",
                 "orange": "#ed5b00", "red": "#e62d42", "pink": "#d56199", "purple": "#9141ac",
                 "slate": "#6f8396"}


def _output(args):
    if not shutil.which(args[0]):
        return ""
    try:
        result = system.run(args, timeout=3)
    except Exception:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _portal(key):
    return _output(["gdbus", "call", *PORTAL, "--method", "org.freedesktop.portal.Settings.Read",
                    "org.freedesktop.appearance", key])


def _kde():
    path = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "kdeglobals"
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path)
        rgb = [int(x) for x in parser["Colors:Window"]["BackgroundNormal"].split(",")[:3]]
    except Exception:
        return None
    return sum(rgb) / 3 < 128


def system_is_dark():
    match = re.search(r"uint32 (\d)", _portal("color-scheme"))
    if match and match.group(1) in "12":
        return match.group(1) == "1"
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "kde" in desktop:
        kde = _kde()
        if kde is not None:
            return kde
    scheme = _output(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"])
    if "prefer-dark" in scheme:
        return True
    theme = os.environ.get("GTK_THEME") or _output(
        ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"])
    if "dark" in theme.lower():
        return True
    if scheme or match:
        return False
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def system_accent(native=None):
    """native: the accent Qt reported before the style changed (used on Windows and macOS)."""
    if not system.LINUX and native is not None and native.isValid():
        return native
    numbers = re.findall(r"\d+\.\d+", _portal("accent-color"))
    if len(numbers) == 3 and all(0 <= float(n) <= 1 for n in numbers):
        return QColor.fromRgbF(*map(float, numbers))
    name = _output(["gsettings", "get", "org.gnome.desktop.interface", "accent-color"]).strip("'")
    return QColor(GNOME_ACCENTS.get(name, GNOME_ACCENTS["blue"]))


def palette(dark, accent):
    colors = ({"window": "#242424", "base": "#1e1e1e", "alt": "#272727", "button": "#353535",
               "text": "#f2f2f2", "muted": "#7c7c7c", "tip": "#3a3a3a"} if dark else
              {"window": "#fafafa", "base": "#ffffff", "alt": "#f4f4f5", "button": "#ebebed",
               "text": "#1f1f22", "muted": "#9a9a9f", "tip": "#ffffff"})
    p = QPalette()
    roles = QPalette.ColorRole
    for role, key in ((roles.Window, "window"), (roles.Base, "base"), (roles.AlternateBase, "alt"),
                      (roles.Button, "button"), (roles.Text, "text"), (roles.WindowText, "text"),
                      (roles.ButtonText, "text"), (roles.ToolTipBase, "tip"),
                      (roles.ToolTipText, "text"), (roles.PlaceholderText, "muted")):
        p.setColor(role, QColor(colors[key]))
    p.setColor(roles.Highlight, accent)
    p.setColor(roles.HighlightedText, QColor("#ffffff"))
    p.setColor(roles.Accent, accent)
    p.setColor(roles.Link, accent.lighter(140) if dark else accent.darker(115))
    for role in (roles.Text, roles.WindowText, roles.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["muted"]))
    return p


class Appearance(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.settings = QSettings("oc-workbench", "oc-workbench")
        self.mode = self.settings.value("appearance", "system")
        self._timer = QTimer(self, singleShot=True, interval=250)
        self._timer.timeout.connect(self.apply)
        app.styleHints().colorSchemeChanged.connect(lambda _: self._timer.start())
        self._monitor = None
        if shutil.which("gdbus"):
            self._monitor = QProcess(self)
            environment = QProcessEnvironment()
            for key, value in system.host_env().items():
                environment.insert(key, value)
            self._monitor.setProcessEnvironment(environment)
            self._monitor.readyReadStandardOutput.connect(self._changed)
            self._monitor.start("gdbus", ["monitor", *PORTAL])
            app.aboutToQuit.connect(self.stop)
        self.native_accent = app.palette().color(QPalette.ColorRole.Accent)
        app.setStyle("Fusion")
        self.apply()

    def stop(self):
        if self._monitor:
            self._monitor.kill()
            self._monitor.waitForFinished(500)
            self._monitor = None

    def _changed(self):
        text = bytes(self._monitor.readAllStandardOutput()).decode(errors="replace")
        if any(k in text for k in ("color-scheme", "accent-color", "gtk-theme")):
            self._timer.start()

    def set_mode(self, mode):
        self.mode = mode
        self.settings.setValue("appearance", mode)
        self.apply()

    def apply(self):
        dark = system_is_dark() if self.mode == "system" else self.mode == "dark"
        self.app.setPalette(palette(dark, system_accent(self.native_accent)))
        self.app.setStyleSheet(
            "QTreeWidget::item { padding: 4px 0; }"
            "QListWidget#sidebar { border: none; }"
            "QListWidget#sidebar::item { padding: 8px 10px; border-radius: 6px; margin: 1px 4px; }"
            "QListWidget#sidebar::item:selected { background: palette(highlight);"
            " color: palette(highlighted-text); }")
