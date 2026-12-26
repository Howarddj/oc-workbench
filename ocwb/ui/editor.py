"""The settings tree."""
import plistlib

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox,
                               QFormLayout, QHeaderView, QInputDialog, QLineEdit, QMenu,
                               QMessageBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from .. import plistio, schema
from .inspector import CONVERT_DEFAULTS, Inspector

PATH = Qt.ItemDataRole.UserRole


def summary(value):
    kind = plistio.type_of(value)
    if kind in ("dict", "array"):
        return f"{len(value)} item(s)"
    if kind == "data":
        text = bytes(value).hex(" ").upper()
    elif kind == "boolean":
        return "true" if value else "false"
    else:
        text = str(value).replace("\n", " ")
    return text if len(text) <= 90 else text[:90] + "…"


def item_name(index, value):
    if isinstance(value, dict):
        for key in ("BundlePath", "Path", "Name", "Identifier", "Comment", "TableSignature"):
            text = value.get(key)
            if isinstance(text, bytes):
                text = text.decode("latin-1").strip("\0")
            if isinstance(text, str) and text:
                return f"{index}  ·  {text[:60]}"
    return str(index)


class Editor(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.doc = None
        self.scope = ()
        self.filter = ""
        self._expanded = set()

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Setting", "Value", "Type"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tree.setColumnWidth(0, 300)
        self.tree.setColumnWidth(2, 80)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.currentItemChanged.connect(self._selected)
        self.tree.itemChanged.connect(self._checked)
        self.tree.itemExpanded.connect(lambda i: self._expanded.add(i.data(0, PATH)))
        self.tree.itemCollapsed.connect(lambda i: self._expanded.discard(i.data(0, PATH)))

        self.inspector = Inspector()
        self.inspector.edited.connect(self.set_value)
        self.inspector.error.connect(lambda m: window.status(m))

        split = QSplitter()
        split.addWidget(self.tree)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([620, 400])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

        self._pending = None
        self._timer = QTimer(self, singleShot=True, interval=0)
        self._timer.timeout.connect(self._rebuild)

        def action(text, slot, shortcut=None):
            act = QAction(text, self)
            act.triggered.connect(lambda: self._safely(slot))
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
                act.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
                self.tree.addAction(act)
            return act

        self.act_add = action("Add", self.add, "Insert")
        self.act_duplicate = action("Duplicate", self.duplicate, "Ctrl+D")
        self.act_delete = action("Delete", self.delete, "Delete")
        self.act_up = action("Move Up", lambda: self.move(-1), "Alt+Up")
        self.act_down = action("Move Down", lambda: self.move(1), "Alt+Down")
        self.act_rename = action("Rename…", self.rename, "F2")
        self.act_copy = action("Copy as XML", self.copy, "Ctrl+C")
        self.act_paste = action("Paste XML", self.paste, "Ctrl+V")

    def _safely(self, slot):
        if not self.doc or not self.inspector.commit():
            return
        try:
            slot()
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as error:
            QMessageBox.warning(self, "Cannot do that", str(error))

    # ---- view ----
    def load(self, doc):
        self.doc = doc
        self._expanded = set()
        self.tree.setCurrentItem(None)
        self.inspector.show_value(None, None)
        self.refresh()

    def set_scope(self, scope):
        self.scope = scope
        self.refresh()

    def set_filter(self, text):
        self.filter = text.strip().lower()
        self.refresh()

    def current_path(self):
        item = self.tree.currentItem()
        return item.data(0, PATH) if item else None

    def refresh(self, select=None):
        """Rebuild on the next event loop turn, so it is safe to call from tree signals."""
        if select is not None:
            self._pending = select
        self._timer.start()

    def _rebuild(self):
        tree = self.tree
        select = self._pending or self.current_path()
        self._pending = None
        scroll = tree.verticalScrollBar().value()
        tree.blockSignals(True)
        tree.clear()
        chosen = [None]
        if self.doc:
            scope = self.scope if self.doc.exists(self.scope) else ()
            node = self.doc.get(scope)
            self._fill(tree.invisibleRootItem(), node, scope, select, chosen, False)
            self._restore(tree.invisibleRootItem())
        if chosen[0]:
            tree.setCurrentItem(chosen[0])
        tree.verticalScrollBar().setValue(scroll)
        tree.blockSignals(False)
        path = self.current_path()
        if path is not None:
            self.inspector.show_value(path, self.doc.get(path))
        elif self.doc and self.scope and self.doc.exists(self.scope):
            self.inspector.show_value(self.scope, self.doc.get(self.scope))
        else:
            self.inspector.show_value(None, None)
        self.window.update_title()

    def _fill(self, parent, node, path, select, chosen, parent_matches):
        pairs = node.items() if isinstance(node, dict) else enumerate(node)
        found = False
        for key, value in pairs:
            here = path + (key,)
            name = item_name(key, value) if isinstance(node, list) else key
            matches = parent_matches or (bool(self.filter) and (
                self.filter in name.lower()
                or (not isinstance(value, (dict, list)) and self.filter in summary(value).lower())))
            item = QTreeWidgetItem([name, summary(value), plistio.type_of(value)])
            item.setData(0, PATH, here)
            if isinstance(value, bool):
                item.setCheckState(1, Qt.CheckState.Checked if value else Qt.CheckState.Unchecked)
            elif isinstance(node, list) and isinstance(value, dict) and isinstance(value.get("Enabled"), bool):
                item.setCheckState(0, Qt.CheckState.Checked if value["Enabled"] else Qt.CheckState.Unchecked)
            below = False
            if isinstance(value, (dict, list)):
                below = self._fill(item, value, here, select, chosen, matches)
            if self.filter and not (matches or below):
                continue
            parent.addChild(item)
            found = True
            if here == select:
                chosen[0] = item
        return found

    def _restore(self, parent):
        for i in range(parent.childCount()):
            item = parent.child(i)
            path = item.data(0, PATH)
            current = self._pending or self.current_path()
            if path in self._expanded or (self.filter and item.childCount()) or (
                    current and current[:len(path)] == path and len(current) > len(path)):
                item.setExpanded(True)
            self._restore(item)

    def reveal(self, path):
        for i in range(1, len(path)):
            self._expanded.add(path[:i])
        self.refresh(select=path)

    def _selected(self, item, _previous):
        if item and self.doc:
            path = item.data(0, PATH)
            if self.doc.exists(path):
                self.inspector.show_value(path, self.doc.get(path))

    def _checked(self, item, column):
        path = item.data(0, PATH)
        on = item.checkState(column) == Qt.CheckState.Checked
        if column == 0:
            path += ("Enabled",)
        if self.doc.get(path) != on:
            self.set_value(path, on)

    # ---- edits ----
    def set_value(self, path, value):
        try:
            self.doc.set(path, value)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            self.window.status(str(error))
        self.refresh()

    def _target(self):
        """The container that Add should put a new child in."""
        path = self.current_path()
        if path is None:
            return self.scope, None
        if isinstance(self.doc.get(path), (dict, list)):
            return path, None
        parent = path[:-1]
        return parent, (path[-1] + 1 if isinstance(self.doc.get(parent), list) else None)

    def add(self):
        parent, index = self._target()
        node = self.doc.get(parent)
        if isinstance(node, list):
            template = schema.template_for(parent)
            if template is not None:
                return self.reveal(self.doc.add(parent, index, template))
            current = plistio.type_of(node[0]) if node else (
                "string" if parent[:2] == ("NVRAM", "Delete") or parent[:2] == ("DeviceProperties", "Delete")
                else "dict")
            kind, ok = QInputDialog.getItem(self, "Add item", "Type", list(plistio.TYPES),
                                            plistio.TYPES.index(current), False)
            if ok:
                self.reveal(self.doc.add(parent, index, CONVERT_DEFAULTS[kind]()))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Add key")
        form = QFormLayout(dialog)
        name = QComboBox()
        name.setEditable(True)
        sample = schema.sample()
        for part in parent:
            sample = (sample[0] if isinstance(part, int) and sample else
                      sample.get(part, {}) if isinstance(sample, dict) else {})
        if isinstance(sample, dict):
            name.addItems([k for k in sample if k not in node and not k.startswith("#")])
        name.setMinimumWidth(320)
        kind = QComboBox()
        kind.addItems(plistio.TYPES)
        kind.setCurrentText("string")

        def suggest(text):
            if isinstance(sample, dict) and text in sample:
                kind.setCurrentText(plistio.type_of(sample[text]))

        name.currentTextChanged.connect(suggest)
        suggest(name.currentText())
        form.addRow("Name", name)
        form.addRow("Type", kind)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            key = name.currentText()
            chosen = kind.currentText()
            value = CONVERT_DEFAULTS[chosen]()
            if isinstance(sample, dict) and key in sample and plistio.type_of(sample[key]) == chosen:
                value = schema.default_for(parent + (key,))
            self.reveal(self.doc.add(parent, key, value))

    def duplicate(self):
        if self.current_path():
            self.reveal(self.doc.duplicate(self.current_path()))

    def delete(self):
        path = self.current_path()
        if not path:
            return
        value = self.doc.get(path)
        if isinstance(value, (dict, list)) and value:
            answer = QMessageBox.question(self, "Delete", f"Delete “{path[-1]}” and everything in it?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.tree.setCurrentItem(None)
        self.doc.delete(path)
        self.refresh()

    def move(self, step):
        if self.current_path():
            self.reveal(self.doc.move(self.current_path(), step))

    def rename(self):
        path = self.current_path()
        if not path or not isinstance(self.doc.get(path[:-1]), dict):
            return
        name, ok = QInputDialog.getText(self, "Rename", "Name", QLineEdit.EchoMode.Normal, path[-1])
        if ok:
            self.reveal(self.doc.rename(path, name))

    def copy(self):
        path = self.current_path()
        if path:
            value = {str(path[-1]): self.doc.get(path)}
            QGuiApplication.clipboard().setText(plistio.dumps(value).decode())

    def paste(self):
        """Accepts a full plist or a bare <key>…</key> fragment, as found in guides."""
        text = QGuiApplication.clipboard().text().strip()
        attempts = [text, f'<plist version="1.0">{text}</plist>',
                    f'<plist version="1.0"><dict>{text}</dict></plist>']
        value = None
        for attempt in attempts:
            try:
                value = plistlib.loads(attempt.encode())
                break
            except Exception:
                continue
        if value is None:
            raise ValueError("The clipboard does not contain plist XML.")
        parent, index = self._target()
        node = self.doc.get(parent)
        if isinstance(node, dict):
            if not isinstance(value, dict):
                raise ValueError("Paste a <key> and value into a dictionary.")
            clash = [k for k in value if k in node]
            if clash and QMessageBox.question(
                    self, "Replace", f"Replace existing {', '.join(clash)}?") != QMessageBox.StandardButton.Yes:
                return
            self.doc.checkpoint()
            self.doc.get(parent).update(value)
            self.reveal(parent + (next(iter(value), ""),) if value else parent)
        else:
            if isinstance(value, dict) and len(value) == 1:
                value = next(iter(value.values()))
            self.reveal(self.doc.add(parent, index, value))

    def _menu(self, point):
        item = self.tree.itemAt(point)
        if item:
            self.tree.setCurrentItem(item)
        menu = QMenu(self)
        menu.addActions([self.act_add, self.act_duplicate, self.act_rename, self.act_delete])
        menu.addSeparator()
        menu.addActions([self.act_up, self.act_down])
        menu.addSeparator()
        menu.addActions([self.act_copy, self.act_paste])
        menu.exec(self.tree.viewport().mapToGlobal(point))
