"""Main window: opening, saving, validating, and navigation."""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QActionGroup, QFont, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
                               QStackedWidget, QTabWidget, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import OPENCORE_VERSION, __version__, appupdate, plistio, schema, snapshot, system, updater, workspace
from ..document import Document
from .app_update import AppUpdateDialog
from .converter import ConverterDialog
from .custom_page import CustomPage
from .editor import Editor
from .installed_page import InstalledPage
from .jobs import Job
from .studio import ThemeStudio
from .testrun import TestRunDialog
from .themes_page import ThemesPage
from .update_dialog import UpdateDialog


class Window(QMainWindow):
    def __init__(self, appearance):
        super().__init__()
        self.appearance = appearance
        self.settings = QSettings("oc-workbench", "oc-workbench")
        self.doc, self.workspace, self._disk_hash = None, None, None
        self.resize(1200, 760)

        self.editor = Editor(self)
        self.themes = ThemesPage(self)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._welcome())
        self.pages.addWidget(self.editor)
        self.pages.addWidget(self.themes)

        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(170)
        self.sidebar.currentRowChanged.connect(self._navigate)

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(4, 4, 4, 0)
        row.addWidget(self.sidebar)
        row.addWidget(self.pages, 1)
        self.installed_page = InstalledPage(self)
        self.custom_page = CustomPage(self)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(central, "Configuration")
        self.tabs.addTab(self.installed_page, "Installed Tools")
        self.tabs.addTab(self.custom_page, "Custom EFI Tools")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.setCentralWidget(self.tabs)
        self._toolbar()
        self.statusBar()
        self._set_enabled(False)
        self.update_title()

    def _welcome(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch()
        title = QLabel("OC Workbench")
        font = QFont(title.font())
        font.setPointSizeF(font.pointSizeF() * 2)
        font.setBold(True)
        title.setFont(font)
        for widget in (title, QLabel(f"Edit OpenCore settings and themes. Reference: OpenCore {OPENCORE_VERSION}.")):
            layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
        for text, slot in (("Find EFI Partitions…", self.find_efi), ("Open config.plist…", self.open_file),
                           ("Open EFI Folder…", self.open_folder),
                           ("Theme Studio…", self.open_studio)):
            button = QPushButton(text)
            button.setMinimumWidth(260)
            button.clicked.connect(slot)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        return page

    def _toolbar(self):
        bar = QToolBar()
        bar.setMovable(False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(bar)
        self.needs_doc = []

        def action(text, slot, shortcut=None, needs_doc=True, tip=None):
            act = QAction(text, self)
            act.triggered.connect(lambda *_: slot())
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
                self.addAction(act)
            if tip:
                act.setToolTip(tip)
            if needs_doc:
                self.needs_doc.append(act)
            return act

        def menu_button(text, actions):
            button = QToolButton()
            button.setText(text)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(button)
            menu.addActions(actions)
            button.setMenu(menu)
            bar.addWidget(button)
            return menu

        menu_button("Open ▾", [
            action("Find EFI Partitions…", self.find_efi, needs_doc=False),
            action("Open config.plist…", self.open_file, "Ctrl+O", needs_doc=False),
            action("Open EFI Folder…", self.open_folder, needs_doc=False)])
        bar.addAction(action("Save", self.save, "Ctrl+S"))
        bar.addAction(action("Undo", self.undo, "Ctrl+Z"))
        bar.addAction(action("Redo", self.redo, "Ctrl+Shift+Z"))
        bar.addSeparator()
        for act in (self.editor.act_add, self.editor.act_duplicate, self.editor.act_delete):
            bar.addAction(act)
            self.needs_doc.append(act)
        bar.addSeparator()
        bar.addAction(action("Snapshot", self.snapshot,
                             tip="Sync ACPI, Kexts, Drivers and Tools with the files in the folder"))
        bar.addAction(action("Validate", self.validate, "F5", tip="Check with OpenCore's ocvalidate"))
        bar.addAction(action("Test Run", self.test_run, "F6",
                             tip="Boot OpenCore in a virtual machine with your unsaved settings"))
        bar.addAction(action("Theme Studio", self.open_studio, needs_doc=False))
        bar.addAction(action("Update OpenCore", self.update_opencore,
                             tip="Get the latest OpenCore, keeping your setup"))
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search settings (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self._search)
        bar.addWidget(self.search)
        find = action("Find", self.search.setFocus, "Ctrl+F", needs_doc=False)
        self.addAction(find)

        group = QActionGroup(self)
        modes = []
        for mode, text in (("system", "Follow System"), ("light", "Light"), ("dark", "Dark")):
            act = QAction(text, group, checkable=True)
            act.setChecked(self.appearance.mode == mode)
            act.triggered.connect(lambda _=False, m=mode: self.appearance.set_mode(m))
            modes.append(act)
        menu = menu_button("☰", [action("Add Missing Keys", self.add_missing),
                                 action("Choose ocvalidate…", self.choose_validator, needs_doc=False),
                                 action("Open Backup Folder", self.show_backups, needs_doc=False)])
        menu.addSeparator()
        menu.addMenu("Appearance").addActions(modes)
        menu.addAction(action("Convert Images…", self.convert_images, needs_doc=False))
        menu.addSeparator()
        menu.addAction(action("Check for App Updates…", self.update_app, needs_doc=False))
        at_start = QAction("Check for Updates at Start", self, checkable=True)
        at_start.setChecked(self.settings.value("check_updates", True, type=bool))
        at_start.toggled.connect(lambda on: self.settings.setValue("check_updates", on))
        menu.addAction(at_start)
        menu.addAction(action("About", self.about, needs_doc=False))

    def _set_enabled(self, on):
        for act in self.needs_doc:
            act.setEnabled(on)
        self.search.setEnabled(on)
        self.sidebar.setVisible(on)
        for index in (1, 2):
            self.tabs.setTabEnabled(index, on)

    def _tab_changed(self, index):
        page = self.tabs.widget(index)
        if page is self.installed_page:
            self.installed_page.reload()
        elif page is self.custom_page:
            self.custom_page.shown()

    # ---- navigation ----
    def _fill_sidebar(self):
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        self.sidebar.addItem("All Settings")
        self.sidebar.addItems([k for k, v in self.doc.root.items() if isinstance(v, (dict, list))])
        self.sidebar.addItem("Themes")
        self.sidebar.blockSignals(False)
        self.sidebar.setCurrentRow(0)
        self._navigate(0)

    def _navigate(self, row):
        if not self.doc or row < 0:
            return
        if not self.editor.inspector.commit():
            return
        name = self.sidebar.item(row).text()
        if row == self.sidebar.count() - 1:
            self.pages.setCurrentWidget(self.themes)
            self.themes.reload()
        else:
            self.pages.setCurrentWidget(self.editor)
            self.editor.tree.setCurrentItem(None)
            self.editor.set_scope(() if row == 0 else (name,))

    def _search(self, text):
        if not self.doc:
            return
        if text:
            self.tabs.setCurrentIndex(0)
        if text and self.sidebar.currentRow() != 0:
            self.sidebar.setCurrentRow(0)
        self.editor.set_filter(text)

    # ---- files ----
    def status(self, message):
        self.statusBar().showMessage(message, 8000)

    def update_title(self):
        if not self.doc:
            self.setWindowTitle("OC Workbench")
            return
        mark = "• " if self.doc.dirty else ""
        self.setWindowTitle(f"{mark}{self.workspace.display_path} — OC Workbench")

    def _confirm_discard(self):
        if not self.doc or not self.editor.inspector.commit() or not self.doc.dirty:
            return True
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(self, "Unsaved changes", "Save your changes first?",
                                      buttons.Save | buttons.Discard | buttons.Cancel)
        if answer == buttons.Save:
            return self.save()
        return answer == buttons.Discard

    def open_path(self, path):
        try:
            space = workspace.Workspace(path)
            raw = space.read_config()
            document = Document(plistio.loads(raw))
        except Exception as error:
            QMessageBox.critical(self, "Could not open", str(error))
            return False
        self.workspace, self.doc = space, document
        self._disk_hash = self._hash(space)
        self.settings.setValue("last_folder", str(space.real_dir))
        self.search.clear()
        self.editor.load(document)
        self._set_enabled(True)
        self._fill_sidebar()
        self.update_title()
        self._tab_changed(self.tabs.currentIndex())
        self.status(f"Opened {space.display_path}"
                    + (" (saving will ask for your password)" if space.privileged else ""))
        return True

    def open_file(self):
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Open config.plist", self.settings.value("last_folder", str(Path.home())),
            "Property lists (*.plist);;All files (*)")
        if path:
            self.open_path(path)

    def open_folder(self):
        if not self._confirm_discard():
            return
        path = QFileDialog.getExistingDirectory(
            self, "Choose the EFI, OC or partition folder",
            self.settings.value("last_folder", str(Path.home())))
        if path:
            self.open_path(path)

    def _restart_as_admin(self):
        if QMessageBox.question(
                self, "Find EFI partitions",
                "Windows only shows EFI partitions to an administrator. Restart OC Workbench as "
                "administrator?") != QMessageBox.StandardButton.Yes:
            return
        if system.restart_as_admin(["--open-efi"]):
            self.doc = None                 # unsaved changes were already confirmed
            self.close()
        else:
            self.status("Administrator rights were refused.")

    def open_efi(self):
        self.find_efi()

    def find_efi(self):
        if not self._confirm_discard():
            return
        try:
            if system.WINDOWS and not system.is_admin():
                self._restart_as_admin()
                return
            parts = system.efi_partitions()
        except Exception as error:
            QMessageBox.warning(self, "Partitions", str(error))
            return
        if not parts:
            QMessageBox.information(self, "Partitions", "No EFI or FAT partitions were found.")
            return
        labels = [f"{p['device']}  {p['size']}  {p['label']}  "
                  f"{'mounted at ' + p['mountpoint'] if p['mountpoint'] else '(not mounted)'}" for p in parts]
        label, ok = QInputDialog.getItem(self, "Find EFI partitions", "Partition", labels, 0, False)
        if not ok:
            return
        part = parts[labels.index(label)]
        try:
            where = part["mountpoint"] or system.mount(part["device"])
        except Exception as error:
            QMessageBox.warning(self, "Could not mount", str(error))
            return
        self.open_path(where)

    def _hash(self, space):
        """Hash of the file that will be overwritten (None if we cannot read it directly)."""
        try:
            return hashlib.sha256((space.real_dir / space.name).read_bytes()).hexdigest()
        except OSError:
            return None

    def save(self):
        if not self.doc or not self.editor.inspector.commit():
            return False
        yes = QMessageBox.StandardButton.Yes
        if self._hash(self.workspace) != self._disk_hash and QMessageBox.question(
                self, "File changed", "config.plist changed on disk since you opened it. Overwrite it?") != yes:
            return False
        vault = self.doc.root.get("Misc", {}).get("Security", {}).get("Vault")
        if vault in ("Basic", "Secure") and (self.workspace.oc_dir / "vault.plist").exists() and QMessageBox.warning(
                self, "Vaulted configuration",
                "This EFI is vaulted. After saving you must re-sign the vault or OpenCore will not boot. Save?",
                yes | QMessageBox.StandardButton.No) != yes:
            return False
        try:
            backup = self.workspace.save_config(plistio.dumps(self.doc.root))
        except Exception as error:
            QMessageBox.critical(self, "Could not save", str(error))
            return False
        self._disk_hash = self._hash(self.workspace)
        self.doc.mark_saved()
        self.update_title()
        self.status(f"Saved. Previous version: {backup}")
        return True

    def closeEvent(self, event):
        event.accept() if self._confirm_discard() else event.ignore()

    def prepare_disk_change(self):
        """Before a tab writes to the EFI: settle unsaved edits and re-read config.plist."""
        if self.custom_page.busy:
            QMessageBox.information(self, "Please wait", "Another tool operation is still running.")
            return False
        if not self._confirm_discard():
            return False
        try:
            self.reload_config()
        except Exception as error:
            QMessageBox.warning(self, "config.plist", str(error))
            return False
        return True

    def set_tools_busy(self, busy):
        for index in (0, 1):
            self.tabs.setTabEnabled(index, not busy and (index == 0 or bool(self.doc)))
        for bar in self.findChildren(QToolBar):
            bar.setEnabled(not busy)

    # ---- updating this program ----
    def check_app_update(self):
        """Look for a newer OC Workbench quietly, at start."""
        if not self.settings.value("check_updates", True, type=bool):
            return

        def done(update):
            if update.newer:
                button = QPushButton(f"OC Workbench {update.version} is available")
                button.clicked.connect(lambda _=False: self.update_app(update))
                self.statusBar().addPermanentWidget(button)

        Job(self, lambda _report: appupdate.check(), done, lambda _error: None)

    def update_app(self, update=None):
        AppUpdateDialog(self, update).exec()

    # ---- tools ----
    def _after_history(self):
        self.editor.refresh()
        if self.pages.currentWidget() is self.themes:
            self.themes.reload()

    def undo(self):
        if self.editor.inspector.commit() and self.doc.undo():
            self._after_history()

    def redo(self):
        if self.doc.redo():
            self._after_history()

    def _replace_root(self, new):
        self.doc.checkpoint()
        self.doc.root = new
        self._after_history()

    def _report(self, title, heading, text, ask=False):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(680, 420)
        layout = QVBoxLayout(dialog)
        label = QLabel(heading)
        label.setWordWrap(True)
        layout.addWidget(label)
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(view)
        standard = QDialogButtonBox.StandardButton
        buttons = QDialogButtonBox(standard.Apply | standard.Cancel if ask else standard.Close)
        if ask:
            buttons.button(standard.Apply).clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def snapshot(self):
        if not self.editor.inspector.commit():
            return
        try:
            new, changes = snapshot.snapshot(self.doc.root, self.workspace.oc_dir)
        except Exception as error:
            QMessageBox.warning(self, "Snapshot", str(error))
            return
        if not changes:
            self.status("Snapshot: config already matches the files.")
        elif self._report("Snapshot", "These changes will be made to the config:", "\n".join(changes), True):
            self._replace_root(new)

    def add_missing(self):
        missing = schema.missing_keys(self.doc.root)
        if not missing:
            self.status(f"No keys are missing compared with OpenCore {OPENCORE_VERSION}.")
            return
        listing = "\n".join(" › ".join(map(str, p)) for p in missing)
        if not self._report("Add missing keys",
                            f"These keys exist in OpenCore {OPENCORE_VERSION}'s Sample.plist but not here. "
                            "Only add them if your OpenCore is that version.", listing, True):
            return
        self.doc.checkpoint()
        for path in missing:
            self.doc.get(path[:-1])[path[-1]] = schema.default_for(path)
        self._after_history()

    def find_validator(self):
        saved = self.settings.value("ocvalidate", "")
        name = updater.ocvalidate_name()
        candidates = [saved]
        # As administrator, only run a program the user chose: never one that merely lies around.
        if not (system.WINDOWS and system.is_admin()):
            oc = self.workspace.oc_dir if self.workspace else Path.home()
            candidates += [shutil.which("ocvalidate"), shutil.which(name)]
            for base in (oc, oc.parent, Path.home() / "Downloads"):
                for pattern in (f"Utilities/ocvalidate/{name}", f"*/Utilities/ocvalidate/{name}"):
                    try:
                        candidates.extend(map(str, sorted(base.glob(pattern), reverse=True)))
                    except OSError:
                        pass
        return next((c for c in candidates if c and os.path.isfile(c) and os.access(c, os.X_OK)), None)

    def choose_validator(self):
        path, _ = QFileDialog.getOpenFileName(self, f"Choose {updater.ocvalidate_name()}", str(Path.home()))
        if not path:
            return None
        if not os.access(path, os.X_OK):
            QMessageBox.warning(self, "ocvalidate", "That file is not executable (chmod +x it).")
            return None
        self.settings.setValue("ocvalidate", path)
        return path

    def validate(self):
        if not self.editor.inspector.commit():
            return
        program = self.find_validator()
        if not program:
            QMessageBox.information(
                self, "Validate",
                f"Choose {updater.ocvalidate_name()}. It is in Utilities/ocvalidate of the OpenCore release "
                "you use.")
            program = self.choose_validator()
        if not program:
            return
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.plist"
            try:
                path.write_bytes(plistio.dumps(self.doc.root))
                result = system.run([program, str(path)])
            except Exception as error:
                QMessageBox.warning(self, "Validate", str(error))
                return
        verdict = "No problems found." if result.returncode == 0 else "ocvalidate reported problems."
        self._report("Validate", f"{verdict}\n{program}", result.stdout + result.stderr)

    def test_run(self):
        if self.editor.inspector.commit():
            TestRunDialog(self, self.workspace.oc_dir, self.doc.root).exec()

    def open_studio(self):
        if self.doc and not self.editor.inspector.commit():
            return
        ThemeStudio(self).exec()
        if self.doc:
            self.update_title()
            if self.pages.currentWidget() is self.themes:
                self.themes.reload()

    def convert_images(self):
        ConverterDialog(self).exec()

    def update_opencore(self):
        if not self._confirm_discard():
            return
        if self.doc.dirty:          # changes were discarded: show what is on disk
            self.reload_config()
        UpdateDialog(self).exec()

    def reload_config(self):
        """Re-read config.plist after the files changed underneath us."""
        self.doc = Document(plistio.loads(self.workspace.read_config()))
        self._disk_hash = self._hash(self.workspace)
        self.editor.load(self.doc)
        self._fill_sidebar()
        self.update_title()

    def show_backups(self):
        folder = workspace.state_dir()
        folder.mkdir(parents=True, exist_ok=True)
        try:
            system.run(["xdg-open", str(folder)], timeout=10)
        except Exception:
            QMessageBox.information(self, "Backups", str(folder))

    def about(self):
        QMessageBox.about(
            self, "OC Workbench",
            f"OC Workbench {__version__}\n\nSettings help and templates come from OpenCore "
            f"{OPENCORE_VERSION} (BSD-3-Clause, Acidanthera).\nBuilt with Qt for Python (LGPLv3).")
