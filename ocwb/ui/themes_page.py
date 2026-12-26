"""Install, apply and edit OpenCanopy themes."""
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QColorDialog, QFileDialog, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from .. import picker, themes, workspace
from .preview import PickerView, PreviewDialog

NAME = Qt.ItemDataRole.UserRole


class ThemesPage(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window

        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self.show_selected())

        def button(text, slot, tip=""):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda: self._safely(slot))
            return b

        left = QWidget()
        column = QVBoxLayout(left)
        column.addWidget(QLabel("Installed themes"))
        column.addWidget(self.list, 1)
        self.apply_button = button("Apply Theme", self.apply,
                                   "Set PickerVariant, PickerMode and the OpenCanopy driver")
        self.apply_button.setDefault(True)
        column.addWidget(self.apply_button)
        column.addWidget(button("Import Theme (.zip)…", self.import_zip))
        column.addWidget(button("Import Theme Folder…", self.import_folder))
        column.addWidget(button("Import Resources…", self.import_resources,
                                "Copy themes, fonts, labels and audio from an OcBinaryData folder"))
        column.addWidget(button("Duplicate…", self.duplicate, "Make your own copy to edit"))
        column.addWidget(button("Export .zip…", self.export))
        column.addWidget(button("Delete", self.delete))

        right = QWidget()
        column = QVBoxLayout(right)
        self.preview = PickerView()
        column.addWidget(self.preview, 3)
        row = QHBoxLayout()
        row.addWidget(button("Preview Boot Screen…", self.open_preview,
                             "Interactive, full-screen capable preview of the selected theme"))
        row.addWidget(button("Preview a Theme File…", self.preview_file,
                             "Try a theme .zip before importing it"))
        row.addStretch()
        column.addLayout(row)
        self.problems = QLabel()
        self.problems.setWordWrap(True)
        self.problems.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.problems)

        background = QGroupBox("Picker background colour (saved in config.plist)")
        row = QHBoxLayout(background)
        self.color_label = QLabel()
        row.addWidget(self.color_label, 1)
        row.addWidget(button("Choose…", self.choose_color))
        row.addWidget(button("Black", lambda: self.set_color(themes.APPLE_BLACK)))
        row.addWidget(button("Apple Grey", lambda: self.set_color(themes.APPLE_GRAY)))
        column.addWidget(background)

        self.icons = QListWidget()
        self.icons.setViewMode(QListWidget.ViewMode.IconMode)
        self.icons.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.icons.setMovement(QListWidget.Movement.Static)
        self.icons.setIconSize(QSize(56, 56))
        self.icons.setGridSize(QSize(112, 88))
        self.icons.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.icons.itemDoubleClicked.connect(lambda _: self._safely(self.replace_icon))
        column.addWidget(self.icons, 3)
        row = QHBoxLayout()
        row.addWidget(button("Replace Icon…", self.replace_icon, "PNG, JPEG, SVG or ICNS"))
        row.addWidget(button("Export PNG…", self.export_icon))
        row.addWidget(button("Remove Icon", self.remove_icon))
        row.addStretch()
        column.addLayout(row)
        note = QLabel("Theme files are written to disk straight away (old copies are backed up). "
                      "Changes to config.plist wait until you press Save.")
        note.setWordWrap(True)
        note.setEnabled(False)
        column.addWidget(note)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([240, 760])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(split)

    def _safely(self, slot):
        if not self.window.doc or not self.window.editor.inspector.commit():
            return
        try:
            slot()
        except Exception as error:  # show any file or format problem to the user
            QMessageBox.warning(self, "That did not work", str(error))

    @property
    def ws(self):
        return self.window.workspace

    def active_variant(self):
        root = self.window.doc.root
        return themes.resolve_variant(str(root.get("Misc", {}).get("Boot", {}).get("PickerVariant", "Auto")))

    def current(self):
        item = self.list.currentItem()
        return item.data(NAME) if item else None

    def folder(self):
        name = self.current()
        if not name:
            raise ValueError("Select a theme first.")
        return themes.theme_dir(self.ws.oc_dir, name)

    def relative(self, variant):
        return Path("Resources", "Image", *variant.split("\\"))

    def reload(self, select=None):
        if not self.window.doc:
            return
        select = select or self.current() or self.active_variant()
        self.list.blockSignals(True)
        self.list.clear()
        active = self.active_variant()
        for name in themes.list_themes(self.ws.oc_dir):
            item = QListWidgetItem(f"✓ {name}" if name == active else name)
            item.setData(NAME, name)
            self.list.addItem(item)
            if name == select:
                self.list.setCurrentItem(item)
        if not self.list.currentItem() and self.list.count():
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self.show_selected()

    def show_selected(self):
        name = self.current()
        color = themes.background_color(self.window.doc.root)
        self.color_label.setText("Not set (firmware default, normally black)" if color is None
                                 else "#%02X%02X%02X" % color)
        folder = themes.theme_dir(self.ws.oc_dir, name) if name else None
        self.preview.set_picker(picker.Picker(
            folder, self.ws.oc_dir / "Resources", self.window.doc.root, 960, 540) if folder else None)
        chosen = self.icons.currentItem().data(NAME) if self.icons.currentItem() else None
        self.icons.clear()
        self.apply_button.setEnabled(bool(name))
        if not folder:
            self.problems.setText("No themes installed. Use “Import Resources” with a copy of "
                                  "OcBinaryData, or import a theme .zip.")
            return
        for icon in themes.ICONS:
            path = folder / f"{icon.name}.icns"
            item = QListWidgetItem(icon.name)
            item.setData(NAME, icon.name)
            size = ("any size" if icon.name == "Background" else
                    f"{'' if icon.exact else 'up to '}{icon.width}×{icon.height} (2x art is double)")
            item.setToolTip(f"{icon.about}\n{size}\n{'Required' if icon.required else 'Optional'}")
            image = None
            if path.is_file():
                try:
                    image = themes.icns_image(path.read_bytes())
                except (OSError, ValueError):
                    pass
            if image is not None and not image.isNull():
                pixmap = QPixmap(56, 56)
                pixmap.fill(QColor(*(color or themes.APPLE_BLACK)))
                painter = QPainter(pixmap)
                scaled = image.scaled(52, 52, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                painter.drawImage((56 - scaled.width()) // 2, (56 - scaled.height()) // 2, scaled)
                painter.end()
                item.setIcon(QIcon(pixmap))
            else:
                item.setText(f"{icon.name}\n({'missing' if icon.required else 'not set'})")
                item.setForeground(self.palette().placeholderText())
            self.icons.addItem(item)
            if icon.name == chosen:
                self.icons.setCurrentItem(item)
        issues = themes.check_theme(folder) + [f"Missing: {m}" for m in themes.missing_runtime(self.ws.oc_dir)]
        self.problems.setText("\n".join(f"⚠ {i}" for i in issues[:6])
                              + (f"\n… and {len(issues) - 6} more" if len(issues) > 6 else "")
                              if issues else "✓ Theme and picker files look complete.")

    # ---- preview ----
    def open_preview(self):
        folder = self.folder()
        PreviewDialog(self, folder, self.ws.oc_dir / "Resources", self.window.doc.root,
                      self.current()).exec()

    def preview_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Preview theme", str(Path.home()), "Zip archives (*.zip)")
        if not path:
            return
        with themes.ImportSource(path) as root:
            found = themes.find_themes_in(root)
            if not found:
                raise ValueError("No .icns theme files were found there.")
            labels = [label for _, label in found]
            label = labels[0]
            if len(found) > 1:
                label, ok = QInputDialog.getItem(self, "Choose theme", "Theme", labels, 0, False)
                if not ok:
                    return
            PreviewDialog(self, found[labels.index(label)][0], self.ws.oc_dir / "Resources",
                          self.window.doc.root, label).exec()

    # ---- config ----
    def _edit_config(self, change):
        doc = self.window.doc
        doc.checkpoint()
        change(doc.root)
        self.window.editor.refresh()
        self.show_selected()

    def apply(self):
        name = self.current()
        if not name:
            return
        if not themes.valid_variant(name):
            raise ValueError("OpenCore needs plain ASCII theme folder names. Duplicate it under a new name.")
        issues = themes.check_theme(self.folder()) + themes.missing_runtime(self.ws.oc_dir)
        if issues and QMessageBox.question(
                self, "Apply anyway?",
                "OpenCore may fall back to the text picker:\n\n• " + "\n• ".join(issues[:10])
        ) != QMessageBox.StandardButton.Yes:
            return
        changes = []
        self._edit_config(lambda root: changes.extend(themes.apply_to_config(root, name)))
        self.reload(name)
        QMessageBox.information(self, "Theme applied",
                                ("\n".join(changes) or "The config already used this theme.")
                                + "\n\nPress Save to write config.plist.")

    def set_color(self, rgb):
        self._edit_config(lambda root: themes.set_background_color(root, rgb))

    def choose_color(self):
        start = QColor(*(themes.background_color(self.window.doc.root) or themes.APPLE_BLACK))
        color = QColorDialog.getColor(start, self, "Picker background")
        if color.isValid():
            self.set_color((color.red(), color.green(), color.blue()))

    # ---- themes ----
    def _ask_name(self, suggestion, title="Theme name"):
        while True:
            name, ok = QInputDialog.getText(self, title, "Name as Vendor\\Set", text=suggestion)
            if not ok:
                return None
            name = name.strip().replace("/", "\\")
            if themes.valid_variant(name) and len(name.split("\\")) == 2:
                return name
            QMessageBox.warning(self, title, "Use the form Vendor\\Set with plain ASCII names.")

    def _install(self, folder, suggestion):
        name = self._ask_name(suggestion)
        if not name:
            return
        if themes.theme_dir(self.ws.oc_dir, name).exists():
            if QMessageBox.question(self, "Replace theme", f"Replace the existing {name}?") \
                    != QMessageBox.StandardButton.Yes:
                return
        with tempfile.TemporaryDirectory() as staging:
            clean = Path(staging) / "theme"
            themes.copy_theme(folder, clean)
            if themes.theme_dir(self.ws.oc_dir, name).exists():
                self.ws.remove(self.relative(name))
            self.ws.put_tree(clean, self.relative(name))
        self.reload(name)

    def _import(self, source):
        with themes.ImportSource(source) as root:
            found = themes.find_themes_in(root)
            if not found:
                raise ValueError("No .icns theme files were found there.")
            if len(found) > 1:
                labels = [label for _, label in found]
                label, ok = QInputDialog.getItem(self, "Choose theme", "Theme", labels, 0, False)
                if not ok:
                    return
                found = [found[labels.index(label)]]
            self._install(*found[0])

    def import_zip(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import theme", str(Path.home()), "Zip archives (*.zip)")
        if path:
            self._import(path)

    def import_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Theme folder", str(Path.home()))
        if path:
            self._import(path)

    def import_resources(self):
        path = QFileDialog.getExistingDirectory(
            self, "Choose OcBinaryData or a Resources folder", str(Path.home()))
        if not path:
            return
        source = themes.resources_in(path)
        parts = [p for p in ("Image", "Font", "Label", "Audio") if (source / p).is_dir()]
        if QMessageBox.question(
                self, "Import resources",
                f"Copy {', '.join(parts)} into this EFI? Files with the same name are replaced. "
                "Audio can be large; check the partition has room.") != QMessageBox.StandardButton.Yes:
            return
        for part in parts:
            self.ws.put_tree(source / part, Path("Resources") / part)
        self.reload()

    def duplicate(self):
        folder = self.folder()
        name = self._ask_name("Custom\\" + self.current().split("\\")[-1], "Duplicate theme")
        if name:
            if themes.theme_dir(self.ws.oc_dir, name).exists():
                raise ValueError("A theme with that name already exists.")
            self.ws.put_tree(folder, self.relative(name))
            self.reload(name)

    def export(self):
        folder = self.folder()
        path, _ = QFileDialog.getSaveFileName(
            self, "Export theme", str(Path.home() / f"{folder.name}.zip"), "Zip archives (*.zip)")
        if path:
            themes.export_zip(folder, path, self.current())

    def delete(self):
        name = self.current()
        if not name:
            return
        extra = " It is the active theme." if name == self.active_variant() else ""
        if QMessageBox.question(self, "Delete theme", f"Delete {name}?{extra} A backup is kept.") \
                == QMessageBox.StandardButton.Yes:
            self.ws.remove(self.relative(name))
            self.reload()

    # ---- icons ----
    def _icon(self):
        item = self.icons.currentItem()
        if not item:
            raise ValueError("Select an icon first.")
        return item.data(NAME)

    def _backup(self, path):
        if path.is_file():
            keep = workspace.state_dir() / "replaced-icons"
            keep.mkdir(parents=True, exist_ok=True)
            stamp = path.stat().st_mtime_ns
            shutil.copyfile(path, keep / f"{self.current().replace(chr(92), '-')}-{stamp}-{path.name}")

    def replace_icon(self):
        name = self._icon()
        folder = self.folder()
        source, _ = QFileDialog.getOpenFileName(
            self, f"New image for {name}", str(Path.home()), "Images (*.png *.jpg *.jpeg *.svg *.bmp *.icns)")
        if not source:
            return
        data = themes.icns_from_file(source, name)
        self._backup(folder / f"{name}.icns")
        self.ws.put_file(self.relative(self.current()) / f"{name}.icns", data)
        self.show_selected()

    def export_icon(self):
        name = self._icon()
        path = self.folder() / f"{name}.icns"
        if not path.is_file():
            raise ValueError("This theme has no such icon.")
        target, _ = QFileDialog.getSaveFileName(
            self, "Export PNG", str(Path.home() / f"{name}.png"), "PNG (*.png)")
        if target and not themes.icns_image(path.read_bytes()).save(target, "PNG"):
            raise OSError("The PNG could not be written.")

    def remove_icon(self):
        name = self._icon()
        icon = themes.ICON_BY_NAME[name]
        path = self.folder() / f"{name}.icns"
        if not path.is_file():
            return
        warning = " OpenCanopy needs this one to start." if icon.required else ""
        if QMessageBox.question(self, "Remove icon", f"Remove {name}?{warning}") \
                == QMessageBox.StandardButton.Yes:
            self.ws.remove(self.relative(self.current()) / f"{name}.icns")
            self.show_selected()
