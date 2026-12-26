"""Right-hand panel: typed editor for the selected setting plus OpenCore's documentation."""
import base64
import binascii
import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from .. import plistio, schema, themes

CONVERT_DEFAULTS = {"dict": dict, "array": list, "string": str, "integer": int, "real": float,
                    "boolean": bool, "data": bytes,
                    "date": lambda: datetime.datetime(2026, 1, 1)}


def parse_integer(text):
    text = text.strip().replace("_", "")
    value = int(text, 16 if text.lower().lstrip("-").startswith("0x") else 10)
    if not plistio.INT_MIN <= value <= plistio.INT_MAX:
        raise ValueError("Number is out of range.")
    return value


def parse_data(text, view):
    if view == "Text":
        return text.encode("utf-8")
    try:
        if view == "Base64":
            return base64.b64decode("".join(text.split()), validate=True)
        cleaned = text.strip().strip("<>").replace("0x", "").replace(",", " ").replace(":", " ")
        return bytes.fromhex("".join(cleaned.split()))
    except (binascii.Error, ValueError):
        raise ValueError(f"That is not valid {view}.") from None


def format_data(value, view):
    if view == "Base64":
        return base64.b64encode(value).decode()
    if view == "Text":
        return value.decode("utf-8", "replace")
    return value.hex(" ").upper()


def convert(value, target):
    """Best-effort conversion when the user changes a value's type."""
    try:
        if target == "string":
            if isinstance(value, bytes):
                return plistio.check_text(value.decode("utf-8"))
            if isinstance(value, (int, float)):
                return str(value)
        if target == "data" and isinstance(value, str):
            return value.encode()
        if target == "integer":
            if isinstance(value, str):
                return parse_integer(value)
            if isinstance(value, bytes):
                return int.from_bytes(value[:8], "little")
            if isinstance(value, (bool, float)):
                return int(value)
        if target == "boolean" and isinstance(value, int):
            return bool(value)
        if target == "real" and isinstance(value, (str, int)):
            return float(value)
    except (ValueError, UnicodeError):
        pass
    return CONVERT_DEFAULTS[target]()


class Inspector(QScrollArea):
    edited = Signal(tuple, object)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumWidth(300)
        self.path, self._commit = None, None
        self.show_value(None, None)

    def commit(self):
        """Apply anything typed but not yet confirmed. False if it is invalid."""
        return self._commit() if self._commit else True

    def show_value(self, path, value):
        self.path, self._commit = path, None
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(14, 10, 14, 10)
        if path is None:
            label = QLabel("Select a setting to edit it.")
            label.setEnabled(False)
            layout.addWidget(label)
            layout.addStretch()
            self.setWidget(body)
            return
        title = QLabel(str(path[-1]) if path else "config.plist")
        title.setTextFormat(Qt.TextFormat.PlainText)
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.35)
        font.setBold(True)
        title.setFont(font)
        title.setWordWrap(True)
        layout.addWidget(title)
        crumbs = QLabel(" › ".join(map(str, path)))
        crumbs.setTextFormat(Qt.TextFormat.PlainText)
        crumbs.setEnabled(False)
        crumbs.setWordWrap(True)
        layout.addWidget(crumbs)

        kind = plistio.type_of(value)
        row = QHBoxLayout()
        row.addWidget(QLabel("Type"))
        types = QComboBox()
        types.addItems(plistio.TYPES)
        types.setCurrentText(kind)
        types.textActivated.connect(
            lambda t: t != kind and self.edited.emit(path, convert(value, t)))
        row.addWidget(types, 1)
        layout.addLayout(row)
        getattr(self, f"_{kind}", self._container)(layout, path, value)

        entry, matched = schema.help_for(path)
        if entry:
            line = QFrame()
            line.setFrameShape(QFrame.Shape.HLine)
            layout.addWidget(line)
            heading = "From the OpenCore manual"
            if matched != schema.pattern(path):
                heading += f" ({matched})"
            head = QLabel(heading)
            head.setStyleSheet("font-weight: bold")
            layout.addWidget(head)
            text = QLabel(f"{entry['info']}\n\n{entry['text']}")
            text.setTextFormat(Qt.TextFormat.PlainText)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(text)
        layout.addStretch()
        self.setWidget(body)

    # ---- per type editors ----
    def _container(self, layout, path, value):
        layout.addWidget(QLabel(f"{len(value)} item(s). Use Add / Delete in the toolbar."))

    def _boolean(self, layout, path, value):
        box = QCheckBox("Enabled (true)")
        box.setChecked(value)
        box.toggled.connect(lambda on: self.edited.emit(path, on))
        layout.addWidget(box)

    def _line(self, layout, path, original, text, parse):
        edit = QLineEdit(text)
        shown = [text]

        def commit():
            if edit.text() == shown[0]:
                return True
            try:
                new = parse(edit.text())
            except ValueError as error:
                self.error.emit(str(error))
                return False
            shown[0] = edit.text()
            self.edited.emit(path, new)
            return True

        edit.editingFinished.connect(commit)
        layout.addWidget(edit)
        self._commit = commit
        return edit

    def _string(self, layout, path, value):
        choices = schema.ENUMS.get(schema.pattern(path))
        if choices is not None:
            combo = QComboBox()
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.addItems(choices)
            combo.setCurrentText(value)

            def commit():
                if combo.currentText() != value:
                    self.edited.emit(path, combo.currentText())
                return True

            combo.textActivated.connect(lambda _: commit())
            combo.lineEdit().editingFinished.connect(commit)
            layout.addWidget(combo)
            self._commit = commit
        elif "\n" in value:
            edit = QPlainTextEdit(value)
            layout.addWidget(edit)
            button = QPushButton("Apply")

            def commit():
                if edit.toPlainText() != value:
                    self.edited.emit(path, edit.toPlainText())
                return True

            button.clicked.connect(commit)
            layout.addWidget(button)
            self._commit = commit
        else:
            def parse(text):
                return plistio.check_text(text)

            self._line(layout, path, value, value, parse)

    def _integer(self, layout, path, value):
        self._line(layout, path, value, str(value), parse_integer)
        hint = QLabel(f"Hex: {value:#x}    (you can type decimal or 0x hex)")
        hint.setEnabled(False)
        layout.addWidget(hint)
        flags = schema.FLAGS.get(schema.pattern(path))
        if flags:
            grid = QGridLayout()
            for row, (bit, name) in enumerate(flags.items()):
                box = QCheckBox(f"{name}  ({bit:#x})")
                box.setChecked(bool(value & bit))
                box.toggled.connect(
                    lambda on, bit=bit: self.edited.emit(path, value | bit if on else value & ~bit))
                grid.addWidget(box, row, 0)
            layout.addLayout(grid)

    def _real(self, layout, path, value):
        self._line(layout, path, value, repr(value), float)

    def _date(self, layout, path, value):
        def parse(text):
            return datetime.datetime.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ")

        self._line(layout, path, value, value.strftime("%Y-%m-%dT%H:%M:%SZ"), parse)

    def _data(self, layout, path, value):
        value = bytes(value)
        if path[-1] == themes.BG_NAME and len(value) == 4:
            note = QLabel("Byte order is Blue Green Red 00. The Themes page has a colour picker.")
            note.setWordWrap(True)
            layout.addWidget(note)
        view = QComboBox()
        view.addItems(["Hex", "Base64", "Text"])
        layout.addWidget(view)
        current = ["Hex"]
        edit = self._line(layout, path, value, format_data(value, "Hex"),
                          lambda text: parse_data(text, current[0]))
        edit.setPlaceholderText("empty")
        base_commit = self._commit
        info = QLabel(f"{len(value)} byte(s)")
        info.setEnabled(False)
        layout.addWidget(info)

        def switch(new):
            if edit.isModified() and not base_commit():
                view.setCurrentText(current[0])
                return
            current[0] = new
            # Text view cannot represent arbitrary bytes, so make it read-only then.
            lossless = new != "Text" or format_data(value, "Text").encode() == value
            edit.setReadOnly(not lossless)
            edit.setText(format_data(value, new))
            edit.setModified(False)

        view.textActivated.connect(switch)

        def commit():
            if not edit.isModified() or edit.isReadOnly():
                return True
            return base_commit()

        edit.editingFinished.disconnect()
        edit.editingFinished.connect(commit)
        self._commit = commit
