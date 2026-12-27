"""Updating OC Workbench itself."""
import tempfile

from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QVBoxLayout)

from .. import __version__, appupdate
from .jobs import Job


class AppUpdateDialog(QDialog):
    def __init__(self, window, update=None):
        super().__init__(window)
        self.window = window
        self.update_info, self.how, self.busy = None, appupdate.kind(), False
        self.installed = None
        self.setWindowTitle("Update OC Workbench")
        self.resize(560, 380)
        layout = QVBoxLayout(self)
        self.heading = QLabel(f"You have version {__version__}.")
        self.heading.setWordWrap(True)
        layout.addWidget(self.heading)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        layout.addWidget(self.notes, 1)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        row.addStretch()
        self.action = QPushButton("Update Now")
        self.action.clicked.connect(lambda _=False: self.act())
        self.action.setEnabled(False)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(self.action)
        row.addWidget(close)
        layout.addLayout(row)
        if update:
            self.found(update)
        else:
            self.check()

    def check(self):
        self.heading.setText(f"You have version {__version__}. Checking GitHub…")
        how = self.how
        Job(self, lambda _report: appupdate.check(how), self.found, self.failed)

    def found(self, update):
        self.update_info = update
        if not update.newer:
            self.heading.setText(f"You have the latest version ({__version__}).")
            return
        text = f"Version {update.version} is available (you have {__version__})."
        if self.how == "source":
            text += " This copy runs from source: update it with git pull."
        elif self.how in appupdate.PACKAGES:
            text += f" It is installed with your package manager ({update.asset}); you will be asked for your password."
        self.heading.setText(text)
        self.notes.setPlainText(update.notes)
        self.action.setEnabled(self.how != "source")

    def failed(self, error):
        self.busy = False
        self.progress.hide()
        self.heading.setText(f"Could not update:\n{error}")
        self.action.setEnabled(bool(self.update_info and self.update_info.newer and self.how != "source"))

    def act(self):
        if self.installed:
            self.restart()
            return
        update = self.update_info
        folder = tempfile.TemporaryDirectory(prefix="ocwb-self-")
        self.busy = True
        self.action.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()

        def work(report):
            return appupdate.download(update, folder.name, lambda done, total: report((done, total)))

        def tick(value):
            done, total = value
            if total:
                self.progress.setRange(0, total)
                self.progress.setValue(min(done, total))

        def downloaded(path):
            try:
                self.installed = appupdate.install(update, path, self.how)
            except Exception as error:
                self.failed(error)
                return
            finally:
                folder.cleanup()
            self.busy = False
            self.progress.hide()
            self.heading.setText(f"Version {update.version} is installed. Restart to use it.")
            self.action.setText("Restart Now")
            self.action.setEnabled(True)

        def failed(error):
            folder.cleanup()
            self.failed(error)

        Job(self, work, downloaded, failed, tick)

    def restart(self):
        if not self.window._confirm_discard():
            return
        arguments = [str(self.window.workspace.real_dir)] if self.window.workspace else []
        appupdate.restart(self.installed, arguments)
        if self.window.doc:
            self.window.doc.mark_saved()
        self.accept()
        self.window.close()

    def reject(self):
        if self.busy:
            QMessageBox.information(self, "Update OC Workbench", "Wait for the update to finish.")
            return
        super().reject()
