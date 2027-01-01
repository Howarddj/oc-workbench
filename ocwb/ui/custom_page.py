"""Custom EFI Tools tab: install, update and remove the author's own OpenCore tools."""
import shutil
import tempfile
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..efi import custom
from .jobs import Job

TITLE = "Custom EFI Tools"
NO_PROFILE = "None: use the saved look"
STATES = {"missing": "Not installed", "current": "Installed, up to date",
          "other": "Installed, update available", "partial": "Partly installed; Install completes it"}


def _files(oc):
    """{relative path: bytes} of the parts of an OC folder the installer touches."""
    found = {}
    for path in Path(oc).rglob("*"):
        if path.is_file():
            found[path.relative_to(oc).as_posix()] = path.read_bytes()
    return found


def stage(workspace, folder):
    """Copy what the installer reads into folder/EFI/OC. Returns (Esp, OC folder)."""
    oc = Path(folder) / "EFI" / "OC"
    oc.mkdir(parents=True)
    shutil.copyfile(workspace.config_path, oc / "config.plist")
    for name in ("Drivers", "Tools", "RgbProfiles"):
        if (workspace.oc_dir / name).is_dir():
            shutil.copytree(workspace.oc_dir / name, oc / name, copy_function=shutil.copyfile)
    return custom.Esp(str(folder), str(folder)), oc


class CustomPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.releases, self.daemon_pkg, self.keyboard = {}, None, None
        self.busy = False
        self._downloads = tempfile.TemporaryDirectory(prefix="ocwb-tools-")

        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        cards = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.ticks, self.states, self.buttons = {}, {}, {}
        for tool in custom.TOOLS:
            box = QGroupBox()
            layout = QVBoxLayout(box)
            top = QHBoxLayout()
            tick = self.ticks[tool.key] = QCheckBox(tool.name)
            tick.setChecked(True)
            top.addWidget(tick)
            top.addStretch()
            button = self.buttons[tool.key] = QPushButton("Install")
            button.clicked.connect(lambda _=False, k=tool.key: self.install([k]))
            top.addWidget(button)
            layout.addLayout(top)
            blurb = QLabel(f"{tool.blurb}  ·  github.com/{custom.OWNER}/{tool.repo}")
            blurb.setWordWrap(True)
            blurb.setEnabled(False)
            layout.addWidget(blurb)
            state = self.states[tool.key] = QLabel()
            state.setWordWrap(True)
            layout.addWidget(state)
            if tool.key == "rgb":
                self._rgb_extras(layout)
            cards.addWidget(box)
        cards.addStretch()

        self.config_tick = QCheckBox("Add or remove the config.plist entries (config.plist is backed up first)")
        self.config_tick.setChecked(True)
        outer.addWidget(self.config_tick)
        row = QHBoxLayout()
        self.install_button = QPushButton("Install / Update ticked")
        self.install_button.clicked.connect(lambda _=False: self.install())
        self.remove_button = QPushButton("Remove ticked…")
        self.remove_button.clicked.connect(lambda _=False: self.remove())
        self.check_button = QPushButton("Check Releases Again")
        self.check_button.clicked.connect(lambda _=False: self.fetch())
        row.addWidget(self.install_button)
        row.addWidget(self.remove_button)
        row.addStretch()
        row.addWidget(self.check_button)
        outer.addLayout(row)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        outer.addWidget(self.log_view)
        self.reload()

    def _rgb_extras(self, layout):
        self.keyboard_label = QLabel()
        self.keyboard_label.setWordWrap(True)
        layout.addWidget(self.keyboard_label)
        self.animate = QCheckBox("Keep animated effects running until the OS starts")
        self.animate.setChecked(True)
        layout.addWidget(self.animate)
        row = QHBoxLayout()
        row.addWidget(QLabel("Boot profile"))
        self.profile = QComboBox()
        self.profile.setMinimumWidth(220)
        row.addWidget(self.profile)
        row.addStretch()
        layout.addLayout(row)
        self.daemon_tick = QCheckBox("Linux service l5prgbd: keeps effects playing in Linux")
        layout.addWidget(self.daemon_tick)
        self.daemon_label = QLabel()
        layout.addWidget(self.daemon_label)
        if not custom.daemon_supported():
            self.daemon_tick.hide()
            self.daemon_label.hide()

    def log(self, text):
        self.log_view.appendPlainText(text)

    # ---- state ----
    def shown(self):
        self.reload()
        if not self.releases and not self.busy:
            self.fetch()

    def reload(self):
        workspace = self.window.workspace
        for tool in custom.TOOLS:
            release = self.releases.get(tool.key)
            here = bool(workspace) and all((workspace.oc_dir / f.subdir / f.asset).is_file() for f in tool.files)
            usable = bool(release and release.tag and not release.error)
            text, label = "Installed" if here else "Not installed", "Install"
            if workspace and usable:
                state = self._state(workspace.oc_dir, release)
                text = f"{STATES[state]} (latest {release.tag})"
                label = {"missing": "Install", "current": "Reinstall"}.get(state, "Update")
            elif release:
                text += f"  ·  {release.error}"
            self.states[tool.key].setText(text)
            self.buttons[tool.key].setText(label)
            self.buttons[tool.key].setEnabled(usable and bool(workspace) and not self.busy)
        for widget in (self.install_button, self.remove_button):
            widget.setEnabled(bool(workspace) and bool(self.releases) and not self.busy)
        self.check_button.setEnabled(not self.busy)
        self._reload_rgb()

    def _state(self, oc, release):
        states = []
        for f in release.tool.files:
            path = oc / f.subdir / f.asset
            if not path.is_file():
                states.append("missing")
            else:
                states.append("current" if custom.sha256_file(path) == release.sha.get(f.asset) else "other")
        if set(states) == {"missing"}:
            return "missing"
        if "missing" in states:
            return "partial"
        return "current" if set(states) == {"current"} else "other"

    def _reload_rgb(self):
        workspace = self.window.workspace
        animate, profile, names = True, None, []
        if workspace:
            names = sorted(p.stem for p in (workspace.oc_dir / "RgbProfiles").glob("*.cfg")
                           if custom.PROFILE_RE.match(p.stem))
            try:
                animate, profile = custom.boot_options(str(workspace.config_path))
            except Exception:
                pass
        self.animate.setChecked(animate)
        self.profile.clear()
        self.profile.addItems([NO_PROFILE, *names])
        if profile:
            if profile not in names:
                self.profile.addItem(profile)
            self.profile.setCurrentText(profile)
        self.keyboard_label.setText(self.keyboard.message if self.keyboard else "")
        state, active = custom.daemon_state(self.daemon_pkg)
        self.daemon_label.setText("Service not installed" if state == "missing" else
                                  {"current": "Service up to date", "other": "Service update available",
                                   "installed": "Service installed"}[state] + (f", {active}" if active else ""))

    # ---- releases ----
    def _set_busy(self, busy):
        self.busy = busy
        self.window.set_tools_busy(busy)     # nothing else may change the EFI meanwhile
        self.reload()

    def _failed(self, error):
        self.log(f"error: {error}")
        self._set_busy(False)
        QMessageBox.warning(self, TITLE, str(error))

    def fetch(self):
        folder = self._downloads.name

        def work(report):
            releases = {t.key: custom.latest_release(t) for t in custom.TOOLS}
            try:
                keyboard = custom.check_rgb_keyboard()
            except Exception as error:
                keyboard = custom.RgbCheck("unknown", f"Couldn't check this computer's keyboard ({error}).")
            package = None
            rgb = releases.get("rgb")
            if custom.daemon_supported() and rgb and rgb.tag and not rgb.error:
                try:
                    package = custom.fetch_daemon(rgb, tempfile.mkdtemp(dir=folder))
                except Exception as error:
                    report(f"! couldn't fetch l5prgbd: {error}")
            return releases, keyboard, package

        def done(result):
            self.releases, self.keyboard, self.daemon_pkg = result
            for release in self.releases.values():
                self.log(f"{release.tool.repo}: " + (release.error or f"latest is {release.tag}"))
            self.daemon_tick.setChecked(custom.daemon_supported() and custom.daemon_state()[0] != "missing")
            self._set_busy(False)

        self.log("Looking up the latest releases…")
        self._set_busy(True)
        Job(self, work, done, self._failed, self.log)

    # ---- acting ----
    def _ticked(self):
        keys = [k for k, box in self.ticks.items() if box.isChecked()]
        if not keys:
            QMessageBox.information(self, TITLE, "Tick at least one tool.")
        return keys

    def _ask(self, title, text):
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(self, title, text, buttons.Yes | buttons.No, buttons.No) == buttons.Yes

    def _apply(self, oc, before):
        """Put what changed in the staged folder onto the real EFI."""
        workspace = self.window.workspace
        after = _files(oc)
        if workspace.config_path.read_bytes() != before["config.plist"]:
            raise ValueError("config.plist changed while the tools were being prepared. Try again.")
        write = [k for k, v in after.items() if before.get(k) != v]
        delete = [k for k in before if k not in after]
        if "config.plist" in write and workspace.name != "config.plist":
            raise ValueError("Open config.plist itself to change its tool entries.")
        workspace.apply_changes(oc, write, delete)
        self.window.reload_config()

    def _run(self, action, done_message, after_apply=None):
        """action(esp, log) edits a staged copy on a thread; the result is then written to the EFI."""
        temp = tempfile.TemporaryDirectory(dir=self._downloads.name)
        try:
            esp, oc = stage(self.window.workspace, temp.name)
            before = _files(oc)
        except Exception as error:
            temp.cleanup()
            self._failed(error)
            return

        def done(_):
            try:
                self._apply(oc, before)
                if after_apply:
                    after_apply()
                self.log(done_message)
            except Exception as error:
                self.log(f"error: {error}")
                QMessageBox.warning(self, TITLE, str(error))
            finally:
                temp.cleanup()
                self._set_busy(False)

        def failed(error):
            temp.cleanup()
            self._failed(error)

        self._set_busy(True)
        shown = str(self.window.workspace.real_dir)
        Job(self, lambda report: action(esp, lambda text: report(text.replace(str(oc), shown))), done, failed,
            self.log)

    def install(self, keys=None):
        keys = keys or self._ticked()
        if not keys or not self.window.prepare_disk_change():
            return
        if "rgb" in keys and self.keyboard and self.keyboard.status in ("none", "maybe") and not self._ask(
                "Keyboard RGB may not work here", self.keyboard.message + "\n\nInstall Keyboard RGB anyway?"):
            keys = [k for k in keys if k != "rgb"]
        releases = [r for k in keys if (r := self.releases.get(k)) and r.tag and not r.error]
        if not releases:
            return
        config = self.config_tick.isChecked()
        rgb = any(r.tool.key == "rgb" for r in releases)
        boot = None
        if rgb and config:
            profile = self.profile.currentText()
            boot = {"animate": None if self.animate.isChecked() else "off",
                    "profile": None if profile in ("", NO_PROFILE) else profile}
        service = self.daemon_pkg if rgb and self.daemon_tick.isChecked() else None
        self._run(lambda esp, log: custom.install(esp, releases, config=config, log=log, boot=boot),
                  "Done. Reboot and pick the new entries in the OpenCore picker.",
                  (lambda: custom.install_daemon(service, self.log)) if service else None)

    def remove(self):
        keys = self._ticked()
        if not keys or not self.window.prepare_disk_change():
            return
        names = ", ".join(custom.TOOL_BY_KEY[k].name for k in keys)
        service = "rgb" in keys and self.daemon_tick.isChecked() and custom.daemon_state()[0] != "missing"
        text = f"Remove {names} from this EFI partition?"
        if service:
            text += "\n\nThe l5prgbd Linux service is removed too (untick it to keep it)."
        if not self._ask(TITLE, text):
            return
        profiles = False
        folder = self.window.workspace.oc_dir / "RgbProfiles"
        if "rgb" in keys and any(folder.glob("*.cfg")):
            profiles = self._ask(TITLE, "Also delete your saved keyboard profiles?")
        config = self.config_tick.isChecked()
        self._run(lambda esp, log: custom.remove(esp, keys, config=config, log=log, profiles=profiles),
                  "Done.", (lambda: custom.remove_daemon(self.log)) if service else None)
