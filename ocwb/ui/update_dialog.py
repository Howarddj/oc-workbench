"""Check for a newer OpenCore and install it without touching the user's setup."""
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from .. import modpicker, plistio, updater
from .testrun import TestRunDialog


def describe(plan):
    def block(title, items):
        return f"{title} ({len(items)}):\n" + "".join(f"  {i}\n" for i in items) + "\n" if items else ""

    text = "".join(f"⚠ {w}\n" for w in plan.warnings) + ("\n" if plan.warnings else "")
    if plan.switch:
        if plan.empty:
            return text + f"You already have the {plan.switch} picker for OpenCore {plan.version}."
        return (text + f"Switch to the {plan.switch} boot picker for OpenCore {plan.version}.\n\n"
                + block("Files to replace", [r for r, *_ in plan.files])
                + "Nothing else on the EFI, including config.plist, is changed.")
    if plan.empty:
        return text + f"Already up to date: your OpenCore files match {plan.version}."
    text += block("Files to replace", [r for r, *_ in plan.files])
    text += block("Settings added to config.plist", plan.added)
    text += block("Obsolete settings removed from config.plist", plan.removed)
    text += block("Left as they are", plan.kept)
    text += ("Not touched: themes and other Resources, ACPI, Kexts, and every other setting. "
             "Kexts are separate projects and are not updated.\n\n")
    state = {True: "passed", False: "FOUND PROBLEMS", None: "not run"}[plan.valid]
    return text + f"ocvalidate {state}:\n{plan.validation}"


class UpdateDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.plan, self.release, self._job = None, None, None
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-update-")
        self.setWindowTitle("Update OpenCore")
        self.resize(760, 560)
        layout = QVBoxLayout(self)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.debug = QCheckBox("Use the DEBUG build (writes detailed logs)")
        layout.addWidget(self.debug)
        picker_row = QHBoxLayout()
        picker_row.addWidget(QLabel("Boot picker"))
        self.picker_box = QComboBox()
        self.picker_box.addItem("Standard (Acidanthera)", modpicker.STANDARD)
        self.picker_box.addItem(f"Modded ({modpicker.REPO})", modpicker.MODDED)
        current = modpicker.installed(window.workspace.oc_dir)
        self.picker_box.setCurrentIndex(max(0, self.picker_box.findData(current)))
        self.picker_box.setEnabled(current is not None)
        self.picker_box.currentIndexChanged.connect(lambda _=0: self._picker_changed())
        picker_row.addWidget(self.picker_box)
        self.switch_button = QPushButton("Switch Picker Only")
        self.switch_button.setAutoDefault(False)
        self.switch_button.clicked.connect(lambda _=False: self._safely(self.switch))
        picker_row.addWidget(self.switch_button)
        picker_row.addStretch()
        layout.addLayout(picker_row)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(self.view, 1)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        row = QHBoxLayout()

        def button(text, slot):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False: self._safely(slot))
            row.addWidget(b)
            return b

        self.check_button = button("Check for Updates", self.check)
        self.file_button = button("Use a Release .zip…", self.from_file)
        self.rollback_button = button("Roll Back Last Update", self.roll_back)
        row.addStretch()
        self.test_button = button("Test in VM…", self.test)
        self.install_button = button("Install Update", self.install)
        button("Close", self.reject)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self.refresh()

    def refresh(self):
        version, how = updater.installed_version(self.window.workspace.oc_dir)
        self.heading.setText(f"EFI: {self.window.workspace.real_dir}\nInstalled OpenCore: "
                             f"{version or 'unknown'} ({how})\nInstalled boot picker: "
                             f"{modpicker.installed(self.window.workspace.oc_dir) or 'none'}")
        busy = self._job is not None
        ready = bool(self.plan and not self.plan.empty) and not busy
        for widget in (self.check_button, self.file_button, self.rollback_button, self.debug):
            widget.setEnabled(not busy)
        current = modpicker.installed(self.window.workspace.oc_dir)
        self.picker_box.setEnabled(current is not None and not busy)
        self.switch_button.setEnabled(current is not None and current != self._picker() and not busy)
        self.test_button.setEnabled(ready)
        self.install_button.setEnabled(ready)

    def _safely(self, slot):
        try:
            slot()
        except Exception as error:  # network, file and password problems are all shown to the user
            QMessageBox.warning(self, "Update OpenCore", str(error))
            self.refresh()

    # ---- preparing (in a thread so the window stays responsive) ----
    def _start(self, work):
        job = {"progress": (0, 0), "result": None, "error": None}

        def run():
            try:
                job["result"] = work(lambda done, total: job.update(progress=(done, total)))
            except Exception as error:
                job["error"] = error

        job["thread"] = threading.Thread(target=run, daemon=True)
        self._job, self.plan = job, None
        self.progress.setRange(0, 0)
        self.progress.show()
        job["thread"].start()
        self.timer.start()
        self.refresh()

    def _poll(self):
        job = self._job
        done, total = job["progress"]
        if total:
            self.progress.setRange(0, total)
            self.progress.setValue(min(done, total))
        if job["thread"].is_alive():
            return
        self.timer.stop()
        self.progress.hide()
        self._job = None
        if job["error"]:
            self.view.setPlainText(f"Could not prepare the update:\n{job['error']}")
        else:
            self.plan = job["result"]
            self.view.setPlainText(describe(self.plan))
        self.refresh()

    def _picker(self):
        return self.picker_box.currentData()

    def _picker_changed(self):
        self.plan = None            # it was prepared for the other picker
        self.view.clear()
        self.refresh()

    def switch(self):
        target = self._picker()
        folder = tempfile.mkdtemp(dir=self._temp.name)
        self.view.setPlainText("Matching your OpenCore version, then downloading the picker…")
        self._start(lambda progress: modpicker.switch_plan(self.window.workspace, target, folder, progress))

    def _prepare(self, archive, version, choice, debug):
        package = updater.unpack(archive, tempfile.mkdtemp(dir=self._temp.name))
        picker = None
        if choice == modpicker.MODDED and modpicker.installed(self.window.workspace.oc_dir):
            picker = modpicker.download(version, debug, tempfile.mkdtemp(dir=self._temp.name))
        plan = updater.make_plan(package, self.window.workspace, version, picker)
        if not plan.empty:
            updater.validate(plan)
        return plan

    def check(self):
        debug, choice = self.debug.isChecked(), self._picker()
        self.view.setPlainText("Asking GitHub for the latest release, then downloading it…")

        def work(progress):
            release = updater.latest_release(debug)
            archive = updater.download(release, self._temp.name, progress)
            return self._prepare(archive, release.version, choice, debug)

        self._start(work)

    def from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "OpenCore release", str(Path.home()),
                                              "OpenCore release (OpenCore-*.zip);;Zip archives (*.zip)")
        if not path:
            return
        if QMessageBox.question(self, "Use this file", "This file cannot be checked against GitHub, and its "
                                "ocvalidate program will be run. Only continue if you got it from "
                                "Acidanthera.") != QMessageBox.StandardButton.Yes:
            return
        parts = Path(path).stem.split("-")
        version = parts[1] if len(parts) > 2 else "from file"
        self.view.setPlainText("Reading the release…")
        choice, debug = self._picker(), "DEBUG" in Path(path).stem
        self._start(lambda _progress: self._prepare(path, version, choice, debug))

    # ---- acting ----
    def test(self):
        with tempfile.TemporaryDirectory(dir=self._temp.name) as folder:
            oc = updater.preview_copy(self.plan, self.window.workspace, Path(folder) / "EFI")
            root = plistio.loads(self.plan.config or self.plan.old_config)
            TestRunDialog(self, oc, root).exec()

    def install(self):
        yes = QMessageBox.StandardButton.Yes
        what = f" (the {self.plan.switch} boot picker)" if self.plan.switch else ""
        text = (f"Replace {len(self.plan.files)} file(s) on {self.window.workspace.real_dir} with OpenCore "
                f"{self.plan.version}{what}? The old files are backed up first.\n\nKeep a bootable USB stick "
                "with your current OpenCore: if the PC does not start, you will need it.")
        if self.plan.warnings:
            text += "\n\n" + "\n".join(self.plan.warnings)
        if self.plan.valid is False:
            text += "\n\nocvalidate found problems with the new config. It may not boot."
        if QMessageBox.warning(self, "Install update", text, yes | QMessageBox.StandardButton.No,
                               QMessageBox.StandardButton.No) != yes:
            return
        backup = updater.apply(self.plan, self.window.workspace)
        self.window.reload_config()
        self.plan = None
        self.view.setPlainText(f"Update installed.\nThe previous files are in {backup}")
        self.refresh()

    def roll_back(self):
        if QMessageBox.question(self, "Roll back", "Restore the files replaced by the last update of this "
                                "EFI, including config.plist as it was then?") != QMessageBox.StandardButton.Yes:
            return
        backup = updater.roll_back(self.window.workspace)
        self.window.reload_config()
        self.plan = None
        self.view.setPlainText(f"Restored the files saved in {backup}")
        self.refresh()

    def reject(self):
        if self._job:
            QMessageBox.information(self, "Update OpenCore", "Wait for the download to finish.")
            return
        self._temp.cleanup()
        super().reject()
