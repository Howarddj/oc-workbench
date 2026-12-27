"""Installed Tools tab: disable or delete the tools on the EFI."""
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import plistio
from ..efi import installed


class InstalledPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.rows = []
        layout = QVBoxLayout(self)
        note = QLabel("The tools in EFI/OC/Tools. Disable hides a tool from the boot picker. Delete removes "
                      "its file and config.plist entry; a copy is kept on this computer.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Tool", "File", "State", "What it is for"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for column in range(3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.itemSelectionChanged.connect(self._buttons)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()

        def button(text, slot):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False: slot())
            row.addWidget(b)
            return b

        self.enable_button = button("Enable", lambda: self.set_enabled(True))
        self.disable_button = button("Disable", lambda: self.set_enabled(False))
        self.delete_button = button("Delete…", self.delete)
        row.addStretch()
        button("Refresh", self.reload)
        layout.addLayout(row)
        self._buttons()

    def reload(self):
        if not self.window.doc:
            return
        selected = set(self.selected())
        self.rows = installed.list_tools(self.window.doc.root, self.window.workspace.oc_dir)
        self.table.clearSelection()
        self.table.setRowCount(len(self.rows))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for r, tool in enumerate(self.rows):
            for c, text in enumerate((tool.name, tool.path, tool.state, tool.about)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(r, c, item)
            if tool.path in selected:
                self.table.selectRow(r)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.resizeRowsToContents()
        self._buttons()

    def selected(self):
        return [self.rows[i.row()].path for i in self.table.selectionModel().selectedRows()
                if i.row() < len(self.rows)]

    def _buttons(self):
        chosen = set(self.selected())
        rows = [r for r in self.rows if r.path in chosen]
        self.enable_button.setEnabled(any(r.present and not r.enabled for r in rows))
        self.disable_button.setEnabled(any(r.listed and r.enabled for r in rows))
        self.delete_button.setEnabled(bool(rows))

    def _write(self, root, delete=()):
        workspace = self.window.workspace
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / workspace.name).write_bytes(plistio.dumps(root))
            kept = workspace.apply_changes(folder, [workspace.name], delete)
        self.window.reload_config()
        return kept

    def set_enabled(self, enabled):
        paths = self.selected()
        if not paths or not self.window.prepare_disk_change():
            return
        if not enabled:
            paths = [r.path for r in self.rows if r.path in paths and r.listed]
        else:
            paths = [r.path for r in self.rows if r.path in paths and r.present]
        try:
            self._write(installed.set_enabled(self.window.doc.root, paths, enabled))
        except Exception as error:
            QMessageBox.warning(self, "Installed Tools", str(error))
        self.reload()

    def delete(self):
        paths = self.selected()
        if not paths or not self.window.prepare_disk_change():
            return
        text = ("Delete these tools from the EFI partition and remove their config.plist entries?\n\n"
                + "\n".join(paths))
        if any(p.rsplit("/", 1)[-1].lower() in ("openshell.efi", "shell.efi") for p in paths):
            text += "\n\nOpenShell is your way to rescue a broken boot. Keep a copy on a USB stick."
        buttons = QMessageBox.StandardButton
        if QMessageBox.warning(self, "Delete tools", text, buttons.Yes | buttons.No, buttons.No) != buttons.Yes:
            return
        try:
            root, files = installed.delete(self.window.doc.root, self.window.workspace.oc_dir, paths)
            kept = self._write(root, files)
            if kept:
                self.window.status(f"Deleted. Copies are in {kept}")
        except Exception as error:
            QMessageBox.warning(self, "Installed Tools", str(error))
        self.reload()
