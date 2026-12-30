"""The test run window: OpenCore running in a virtual machine, shown inside the app."""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from .. import modpicker, vm

SIZES = {"1280×720": (1280, 720), "1920×1080": (1920, 1080), "2560×1440": (2560, 1440),
         "As configured": None}
KEYS = {Qt.Key.Key_Left: "left", Qt.Key.Key_Right: "right", Qt.Key.Key_Up: "up",
        Qt.Key.Key_Down: "down", Qt.Key.Key_Return: "ret", Qt.Key.Key_Enter: "ret",
        Qt.Key.Key_Space: "spc", Qt.Key.Key_Escape: "esc", Qt.Key.Key_Tab: "tab",
        Qt.Key.Key_Backspace: "backspace"}


class Screen(QWidget):
    def __init__(self, send_key):
        super().__init__()
        self.image, self.send_key = QImage(), send_key
        self.message = "Starting…"
        self.setMinimumSize(640, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self.image.isNull():
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            return
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage((self.width() - size.width()) // 2, (self.height() - size.height()) // 2,
                          self.image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))

    def keyPressEvent(self, event):
        code = KEYS.get(event.key())
        if not code and len(event.text()) == 1 and event.text().isascii() and event.text().isalnum():
            code = event.text().lower()
        if code:
            self.send_key(code)

    def event(self, event):
        # Keep Tab, Esc and arrows for the virtual machine.
        if event.type() == event.Type.KeyPress and event.key() == Qt.Key.Key_Tab:
            self.keyPressEvent(event)
            return True
        return super().event(event)


class TestRunDialog(QDialog):
    def __init__(self, parent, oc_dir, root, theme=None):
        super().__init__(parent)
        self.setWindowTitle("Test run — OpenCore in a virtual machine")
        self.resize(1100, 760)
        self.oc_dir, self.root, self.theme, self.machine = oc_dir, root, theme, None

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Virtual screen"))
        self.size_box = QComboBox()
        self.size_box.addItems(list(SIZES))
        self.size_box.setCurrentText("1920×1080")
        self.size_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.size_box.currentIndexChanged.connect(self.start)
        row.addWidget(self.size_box)
        row.addStretch()
        for text, slot in (("Restart Test", self.start), ("Show/Hide Extras (Space)" if modpicker.is_in_use(oc_dir) else "Show Hidden (Space)", lambda: self.send("spc")),
                           ("Save Screenshot…", self.save)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(button)
        layout.addLayout(row)

        self.modded = modpicker.is_in_use(oc_dir)
        self.picker_label = QLabel()
        self.picker_label.setWordWrap(True)
        layout.addWidget(self.picker_label)
        if self.modded:
            self.picker_label.setText("Boot picker: your modded OpenCanopy (detected on this EFI).")
            extra = QHBoxLayout()
            for text, key in (("Boot Options (↓)", "down"), ("Tools Drawer (Tab)", "tab"), ("Back (Esc)", "esc")):
                button = QPushButton(text)
                button.setAutoDefault(False)
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.clicked.connect(lambda _=False, k=key: self.send(k))
                extra.addWidget(button)
            extra.addStretch()
            layout.addLayout(extra)
        else:
            self.picker_label.setText("Boot picker: standard OpenCanopy." if modpicker.driver(oc_dir)
                                      else "Boot picker: this EFI has no OpenCanopy.efi.")

        self.screen_view = Screen(self.send)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        tabs = QTabWidget()
        tabs.addTab(self.screen_view, "Screen")
        tabs.addTab(self.log_view, "Log")
        tabs.addTab(self.notes, "What differs from your PC")
        layout.addWidget(tabs, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(lambda _: self.stop())
        self.start()

    def start(self, *_):
        self.stop()
        self.screen_view.image, self.screen_view.message = QImage(), "Starting…"
        self.screen_view.update()
        try:
            self.machine = vm.Machine(self.oc_dir, self.root, self.theme,
                                      SIZES[self.size_box.currentText()])
        except Exception as error:
            self.screen_view.message = "The test run could not start."
            self.status.setText(str(error))
            return
        speed = "" if self.machine.accelerated else " (no KVM access, so it is slow to start)"
        self.status.setText(f"Click the screen, then use ←/→, Space, Enter and number keys{speed}. "
                            "Nothing on your disks is changed.")
        self.notes.setPlainText(
            "This boots your OpenCore files and your unsaved settings, so the picker, theme, "
            "resolution and drivers are real. It cannot test ACPI patches, kexts, device "
            "properties or whether macOS boots on your hardware. The systems listed are empty "
            "stand-ins.\n\nChanged in the temporary copy only:\n• " + "\n• ".join(self.machine.notes))
        self.screen_view.setFocus()
        self.timer.start()

    def tick(self):
        machine = self.machine
        if not machine.running:
            self.timer.stop()
            self.status.setText("The virtual machine stopped. See the Log tab.")
            self.log_view.setPlainText(machine.log())
            return
        try:
            path = machine.screen()
            if path:
                image = QImage(str(path))
                if not image.isNull():
                    self.screen_view.image = image
                    self.screen_view.update()
        except (OSError, ValueError) as error:
            self.status.setText(f"Lost contact with the virtual machine: {error}")
        if self.log_view.isVisible():
            text = machine.log()
            if text != self.log_view.toPlainText():
                self.log_view.setPlainText(text)

    def send(self, code):
        if self.machine:
            try:
                self.machine.key(code)
            except (OSError, ValueError) as error:
                self.status.setText(str(error))

    def keyPressEvent(self, event):
        if event.key() != Qt.Key.Key_Escape:     # Esc belongs to the picker
            super().keyPressEvent(event)

    def stop(self):
        self.timer.stop()
        if self.machine:
            self.machine.close()
            self.machine = None

    def save(self):
        image = self.screen_view.image.copy()
        path, _ = QFileDialog.getSaveFileName(
            self, "Save screenshot", str(Path.home() / "opencore-test.png"), "PNG (*.png)")
        if path and (image.isNull() or not image.save(path, "PNG")):
            QMessageBox.warning(self, "Screenshot", "There is no picture to save yet.")
