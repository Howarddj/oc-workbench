"""Turn ordinary pictures into the .icns files OpenCanopy reads."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from .. import checker, draft, themes
from .preview import PreviewDialog

FILTER = "Images (*.png *.jpg *.jpeg *.svg *.bmp *.webp *.gif *.icns)"
CHOOSE = "(choose what this is)"


def convert(path, slot, size=(1920, 1080), scale=1):
    if slot == "Background" and Path(path).suffix.lower() != ".icns":
        data = draft.screen_background(path, *size, scale)
    else:
        data = themes.icns_from_file(path, slot)
    errors = [f.message for f in checker.check_icon(slot, data) if f.level != checker.INFO]
    if errors:
        raise ValueError("\n".join(errors))
    return data


class ConverterDialog(QDialog):
    def __init__(self, parent, studio=None):
        super().__init__(parent)
        self.studio = studio
        self.setWindowTitle("Convert images for OpenCore")
        self.resize(760, 480)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        note = QLabel("Add or drop pictures and say what each one is. They are resized to what "
                      "OpenCanopy accepts and saved as .icns with 1x and 2x versions. A square "
                      "picture of 256 px or more gives the sharpest icons.")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Picture", "Use as"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setIconSize(QSize(40, 40))
        self.table.verticalHeader().setDefaultSectionSize(46)
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Background fills a screen of"))
        self.size_box = QComboBox()
        self.size_box.addItems(PreviewDialog.SIZES)
        self.size_box.setCurrentText("1920×1080")
        self.scale_box = QComboBox()
        self.scale_box.addItems(["1x", "2x"])
        row.addWidget(self.size_box)
        row.addWidget(self.scale_box)
        row.addStretch()
        layout.addLayout(row)
        row = QHBoxLayout()

        def button(text, slot):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False: slot())
            row.addWidget(b)
            return b

        button("Add Pictures…", self.choose)
        button("Remove", lambda: self.table.removeRow(self.table.currentRow()))
        row.addStretch()
        if studio and studio.draft:
            button("Add to Current Theme", self.into_theme)
        button("Save .icns Files…", self.save)
        button("Close", self.reject)
        layout.addLayout(row)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Pictures to convert", str(Path.home()), FILTER)
        self.add(paths)

    def add(self, paths):
        for path in paths:
            row = self.table.rowCount()
            self.table.insertRow(row)
            item = QTableWidgetItem(Path(path).name)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(str(path))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                item.setIcon(QIcon(pixmap))
            self.table.setItem(row, 0, item)
            box = QComboBox()
            box.addItems([CHOOSE] + [i.name for i in themes.ICONS])
            box.setCurrentText(checker.guess_slot(path) or CHOOSE)
            self.table.setCellWidget(row, 1, box)

    def converted(self):
        """{slot: icns bytes}; raises with every problem listed."""
        result, problems = {}, []
        size = tuple(int(n) for n in self.size_box.currentText().split("×"))
        for row in range(self.table.rowCount()):
            path = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            slot = self.table.cellWidget(row, 1).currentText()
            name = Path(path).name
            if slot == CHOOSE:
                problems.append(f"{name}: choose what it is")
            elif slot in result:
                problems.append(f"{name}: another picture is already {slot}")
            else:
                try:
                    result[slot] = convert(path, slot, size, self.scale_box.currentIndex() + 1)
                except (ValueError, OSError) as error:
                    problems.append(f"{name}: {error}")
        if problems:
            raise ValueError("\n".join(problems))
        if not result:
            raise ValueError("Add a picture first.")
        return result

    def into_theme(self):
        try:
            icons = self.converted()
        except ValueError as error:
            QMessageBox.warning(self, "Convert", str(error))
            return
        self.studio.draft.set_many(icons)
        self.studio.refresh()
        self.accept()

    def save(self):
        try:
            icons = self.converted()
            folder = QFileDialog.getExistingDirectory(self, "Save the .icns files to", str(Path.home()))
            if not folder:
                return
            targets = {Path(folder) / f"{slot}.icns": data for slot, data in icons.items()}
            existing = [p.name for p in targets if p.exists()]
            if existing and QMessageBox.question(self, "Replace files", "Replace " + ", ".join(existing)
                                                 + "?") != QMessageBox.StandardButton.Yes:
                return
            for path, data in targets.items():
                path.write_bytes(data)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Convert", str(error))
            return
        QMessageBox.information(self, "Convert", f"Saved {len(targets)} .icns file(s) to {folder}")
