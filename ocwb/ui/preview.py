"""Interactive preview of the boot picker, inline or full screen."""
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .. import picker as engine


PICKER_KEYS = {Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Up: "up",
               Qt.Key.Key_Down: "down", Qt.Key.Key_Tab: "tab", Qt.Key.Key_Space: "space",
               Qt.Key.Key_Return: "enter", Qt.Key.Key_Enter: "enter"}


class PickerView(QWidget):
    changed = Signal()

    def __init__(self, interactive=False):
        super().__init__()
        self.picker, self._image = None, None
        self.interactive = interactive
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        if interactive:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setMouseTracking(True)

    def set_picker(self, picker):
        self.picker = picker
        self.redraw()

    def redraw(self):
        self._image = self.picker.render() if self.picker else None
        self.update()
        self.changed.emit()

    def _target(self):
        scale = min(self.width() / self._image.width(), self.height() / self._image.height())
        w, h = self._image.width() * scale, self._image.height() * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, _event):
        painter = QPainter(self)
        if self._image is None:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No theme to preview")
            return
        if self.window().isFullScreen():
            painter.fillRect(self.rect(), QColor("black"))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self._target(), self._image)

    def _screen_point(self, event):
        target = self._target()
        return (int((event.position().x() - target.x()) * self._image.width() / target.width()),
                int((event.position().y() - target.y()) * self._image.height() / target.height()))

    def mouseMoveEvent(self, event):
        if self.interactive and self._image is not None:
            point = self._screen_point(event)
            moved = self.picker.hover(*point)
            if self.picker.attributes & engine.ATTR_POINTER:
                self.picker.cursor, moved = point, True
            if moved:
                self.redraw()

    def mousePressEvent(self, event):
        if self.interactive and self._image is not None:
            self.picker.click(*self._screen_point(event))
            self.redraw()

    def event(self, event):
        # Tab and, while a panel is open, Esc belong to the picker.
        if self.interactive and self.picker and self.picker.modded and event.type() in (
                event.Type.ShortcutOverride, event.Type.KeyPress):
            key = event.key()
            panel = self.picker.menu is not None or self.picker.drawer_focused
            if key == Qt.Key.Key_Tab or (key == Qt.Key.Key_Escape and panel):
                if event.type() == event.Type.KeyPress:
                    self.picker.key("tab" if key == Qt.Key.Key_Tab else "esc")
                    self.redraw()
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        if not self.interactive or not self.picker:
            return super().keyPressEvent(event)
        key = event.key()
        if key in PICKER_KEYS:
            self.picker.key(PICKER_KEYS[key])
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            self.picker.select(key - Qt.Key.Key_1)
        else:
            return super().keyPressEvent(event)
        self.redraw()


class PreviewDialog(QDialog):
    SIZES = ["1280×720", "1366×768", "1920×1080", "2560×1440", "2560×1600", "3840×2160"]

    def __init__(self, parent, theme_dir, resources_dir, root, title, modded=False):
        super().__init__(parent)
        self.setWindowTitle(f"Boot picker preview — {title}")
        self.resize(1100, 720)
        self.theme_dir, self.resources_dir, self.root = theme_dir, resources_dir, root
        self.modded = modded

        layout = QVBoxLayout(self)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.size_box = QComboBox()
        self.size_box.addItems(self.SIZES)
        wanted = str(root.get("UEFI", {}).get("Output", {}).get("Resolution", "")).split("@")[0]
        wanted = wanted.replace("x", "×")
        parts = wanted.split("×")
        if len(parts) == 2 and all(p.isdigit() and 640 <= int(p) <= 7680 for p in parts):
            if wanted not in self.SIZES:
                self.size_box.addItem(wanted)
            self.size_box.setCurrentText(wanted)
        else:
            self.size_box.setCurrentText("1920×1080")
        self.scale_box = QComboBox()
        self.scale_box.addItems(["Scale: Auto", "1x", "2x"])
        row.addWidget(self.size_box)
        row.addWidget(self.scale_box)
        self.examples = {}
        for name in engine.EXAMPLES:
            box = QCheckBox(name)
            box.setChecked(name != "External drive")
            box.toggled.connect(self.rebuild)
            box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(box)
            self.examples[name] = box
        row.addStretch()
        for text, slot in (("Full Screen (F11)", self.toggle_full_screen), ("Save Image…", self.save)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(slot)
            row.addWidget(button)
        layout.addWidget(self.bar)

        self.view = PickerView(interactive=True)
        layout.addWidget(self.view, 1)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        self.view.changed.connect(self._describe)

        for combo in (self.size_box, self.scale_box):
            combo.currentIndexChanged.connect(self.rebuild)
        QShortcut(QKeySequence("F11"), self, self.toggle_full_screen)
        self.rebuild()
        self.view.setFocus()

    def rebuild(self):
        width, height = (int(n) for n in self.size_box.currentText().split("×"))
        choice = self.scale_box.currentIndex()
        scale = choice or engine.auto_scale(self.root, height)
        self.view.set_picker(engine.Picker(
            self.theme_dir, self.resources_dir, self.root, width, height, scale,
            tuple(n for n, box in self.examples.items() if box.isChecked()), self.modded))
        self.view.setFocus()

    def _describe(self):
        picker = self.view.picker
        keys = ("Your modded picker: ↓ opens boot options, → past the last drive or Tab opens the tools, "
                "Space shows and hides extra entries, F11 full screen." if picker.modded else
                "←/→ or click to select, Space shows hidden entries, F11 full screen, Esc closes.")
        notes = [keys,
                 "Disk entries are examples; custom Entries and Tools come from your config."]
        missing = picker.missing_required()
        if missing:
            notes.insert(0, "⚠ OpenCore would use the text picker: missing " + ", ".join(missing))
        boot = self.root.get("Misc", {}).get("Boot", {})
        if boot.get("PickerMode") != "External":
            notes.insert(0, "⚠ PickerMode is not External yet: press Apply Theme to use this picker.")
        if picker.font is None:
            notes.append("Resources/Font is missing, so labels use a stand-in font.")
        self.note.setText("\n".join(notes))

    def toggle_full_screen(self):
        full = not self.isFullScreen()
        self.bar.setVisible(not full)
        self.note.setVisible(not full)
        self.layout().setContentsMargins(*((0, 0, 0, 0) if full else (9, 9, 9, 9)))
        self.showFullScreen() if full else self.showNormal()

    def reject(self):
        if self.isFullScreen():
            self.toggle_full_screen()
        else:
            super().reject()

    def save(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save preview", str(Path.home() / "opencore-picker.png"), "PNG (*.png)")
        if path and not self.view.picker.render().save(path, "PNG"):
            QMessageBox.warning(self, "Save preview", "The image could not be written.")
