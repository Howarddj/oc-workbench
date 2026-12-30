"""Theme Studio: change a theme's artwork and watch the boot screen update."""
import copy
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSlider, QSplitter,
                               QVBoxLayout, QWidget)

from .. import checker, draft, modpicker, picker, themes, workspace
from .converter import ConverterDialog
from .preview import PickerView, PreviewDialog
from .testrun import TestRunDialog

NAME = Qt.ItemDataRole.UserRole
IMAGES = (".png", ".jpg", ".jpeg", ".svg", ".bmp", ".icns")


class IconList(QListWidget):
    """Icon grid that accepts image files dropped onto a slot."""

    def __init__(self, dropped):
        super().__init__()
        self.dropped = dropped
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setIconSize(QSize(52, 52))
        self.setGridSize(QSize(104, 84))
        self.setAcceptDrops(True)

    def _image(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile() and url.toLocalFile().lower().endswith(IMAGES):
                return url.toLocalFile()
        return None

    def dragEnterEvent(self, event):
        event.acceptProposedAction() if self._image(event) else event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and self._image(event):
            event.acceptProposedAction()
            self.dropped(item.data(NAME), self._image(event))


class ThemeStudio(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.draft = None
        self.source = None              # "efi" or "zip"
        self.resources = None
        self._zip = None
        self._adjusting = None          # icons as they were before the sliders moved
        self.tint = QColor("#3584e4")
        self.scratch = {"Misc": {"Boot": {"PickerAttributes": 17, "PickerMode": "External"}}}
        self.setWindowTitle("Theme Studio")
        self.resize(1240, 780)

        def button(text, slot, tip=""):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.setToolTip(tip)
            b.clicked.connect(lambda: self._safely(slot))
            return b

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(button("Open Theme .zip…", self.open_zip))
        top.addWidget(button("Read from EFI Partition…", self.open_partition,
                             "Mount an EFI partition and load the themes installed on it"))
        top.addWidget(QLabel("Theme"))
        self.theme_box = QComboBox()
        self.theme_box.setMinimumWidth(240)
        self.theme_box.activated.connect(lambda _: self._safely(self.choose_theme))
        top.addWidget(self.theme_box)
        self.source_label = QLabel()
        self.source_label.setEnabled(False)
        top.addWidget(self.source_label, 1)
        layout.addLayout(top)

        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(QLabel("Icons (double-click, or drop a picture on one)"))
        self.icons = IconList(lambda name, path: self._safely(lambda: self.replace(name, path)))
        self.icons.itemDoubleClicked.connect(lambda _: self._safely(self.replace))
        self.icons.currentItemChanged.connect(lambda *_: self._end_adjust())
        column.addWidget(self.icons, 1)
        grid = QGridLayout()
        for index, (text, slot) in enumerate((
                ("Replace…", self.replace), ("Export PNG…", self.export_icon), ("Remove", self.remove),
                ("Revert Icon", self.revert), ("Undo (Ctrl+Z)", self.undo), ("Revert All", self.revert_all))):
            grid.addWidget(button(text, slot), index // 3, index % 3)
        column.addLayout(grid)

        adjust = QGroupBox("Adjust colours")
        form = QFormLayout(adjust)
        self.scope_box = QComboBox()
        self.scope_box.addItems(["Selected icon", "All icons"])
        self.scope_box.currentIndexChanged.connect(lambda _: self._end_adjust())
        form.addRow("Apply to", self.scope_box)
        self.tint_button = button("Tint colour…", self.choose_tint)
        form.addRow("", self.tint_button)
        self.sliders = {}
        for key, text, low, high, start in (("tint_strength", "Tint", 0, 100, 0),
                                            ("brightness", "Brightness", -80, 80, 0),
                                            ("opacity", "Opacity", 10, 100, 100)):
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low, high)
            slider.setValue(start)
            slider.valueChanged.connect(lambda _: self._safely(self.apply_adjust))
            form.addRow(text, slider)
            self.sliders[key] = (slider, start)
        column.addWidget(adjust)

        background = QGroupBox("Background")
        row = QHBoxLayout(background)
        row.addWidget(button("Picture…", self.background_picture, "Cropped to fill the preview's screen size"))
        row.addWidget(button("Remove Picture", self.remove_background))
        row.addWidget(button("Colour…", self.background_colour))
        column.addWidget(background)
        column.addWidget(button("Convert Images…", self.convert_images,
                                "Make .icns files from PNG, JPEG, SVG and other pictures"))

        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.size_box = QComboBox()
        self.size_box.addItems(PreviewDialog.SIZES)
        self.size_box.setCurrentText("1920×1080")
        self.scale_box = QComboBox()
        self.scale_box.addItems(["Scale: Auto", "1x", "2x"])
        for combo in (self.size_box, self.scale_box):
            combo.currentIndexChanged.connect(lambda _: self.redraw())
            row.addWidget(combo)
        self.examples = {}
        for name in picker.EXAMPLES:
            box = QCheckBox(name)
            box.setChecked(name != "External drive")
            box.toggled.connect(lambda _: self.redraw())
            row.addWidget(box)
            self.examples[name] = box
        row.addStretch()
        column.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Boot picker"))
        self.picker_box = QComboBox()
        self.picker_box.addItems(["Standard OpenCanopy", "Modded OpenCanopy"])
        self.picker_box.currentIndexChanged.connect(lambda _: self._picker_changed())
        row.addWidget(self.picker_box)
        self.picker_label = QLabel()
        self.picker_label.setWordWrap(True)
        row.addWidget(self.picker_label, 1)
        column.addLayout(row)
        self.view = PickerView(interactive=True)
        column.addWidget(self.view, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.summary)
        self.problems = QListWidget()
        self.problems.setMaximumHeight(130)
        self.problems.setWordWrap(True)
        self.problems.currentRowChanged.connect(self._show_finding)
        column.addWidget(self.problems)
        row = QHBoxLayout()
        self.fix_button = button("Fix Selected", self.fix_selected)
        self.fix_all_button = button("Fix All", self.fix_all)
        row.addWidget(self.fix_button)
        row.addWidget(self.fix_all_button)
        row.addStretch()
        column.addLayout(row)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([360, 880])
        layout.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.saved_label = QLabel()
        bottom.addWidget(self.saved_label, 1)
        self.test_button = button("Test in Virtual Machine…", self.test_run,
                                  "Boot the real OpenCore with these unsaved changes")
        self.export_button = button("Export .zip…", self.export)
        self.save_button = button("Save to EFI", self.save)
        for widget in (self.test_button, self.export_button, self.save_button, button("Close", self.reject)):
            bottom.addWidget(widget)
        layout.addLayout(bottom)
        QShortcut(QKeySequence("Ctrl+Z"), self, lambda: self._safely(self.undo))

        self.detected = None        # STANDARD, MODDED or None: what the open EFI boots with
        self._detect_picker()
        if window.doc:
            self.load_efi()
        self.refresh()

    def _safely(self, slot):
        try:
            slot()
        except Exception as error:  # show any file or format problem to the user
            QMessageBox.warning(self, "That did not work", str(error))

    @property
    def root(self):
        return self.window.doc.root if self.window.doc else self.scratch

    def _need_draft(self):
        if not self.draft:
            raise ValueError("Open a theme first.")

    def _discard_ok(self):
        if not self.draft or not self.draft.dirty:
            return True
        return QMessageBox.question(self, "Unsaved theme changes", "Discard your changes to this theme?") \
            == QMessageBox.StandardButton.Yes

    # ---- which boot picker ----
    def _detect_picker(self):
        ws = self.window.workspace
        try:
            self.detected = modpicker.installed(ws.oc_dir) if ws else None
        except OSError:
            self.detected = None
        self.picker_box.blockSignals(True)
        self.picker_box.setCurrentIndex(int(self.detected == modpicker.MODDED))
        self.picker_box.blockSignals(False)
        self._describe_picker()

    @property
    def modded(self):
        return self.picker_box.currentIndex() == 1

    def _describe_picker(self):
        if self.detected is None:
            text = "No OpenCanopy.efi on an open EFI: choose which to preview."
        else:
            found = "your modded OpenCanopy" if self.detected == modpicker.MODDED else "standard OpenCanopy"
            text = f"Detected on this EFI: {found}."
            if self.modded != (self.detected == modpicker.MODDED):
                text += " The preview differs; the VM test still boots what is on the EFI."
        if self.modded:
            text += " In the preview: ↓ boot options, Tab tools, Space show/hide."
        self.picker_label.setText(text)

    def _picker_changed(self):
        self._describe_picker()
        self.view.picker = None         # selection does not carry over between layouts
        self.redraw()
        self.view.setFocus()

    # ---- sources ----
    def load_efi(self, variant=None):
        ws = self.window.workspace
        self._detect_picker()
        names = themes.list_themes(ws.oc_dir)
        self.theme_box.clear()
        for name in names:
            self.theme_box.addItem(name, name)
        self.source = "efi"
        self.source_label.setText(f"Installed on {ws.real_dir}")
        resources = ws.oc_dir / "Resources"
        if not names:
            self.draft = None
            return
        active = themes.resolve_variant(str(self.root.get("Misc", {}).get("Boot", {}).get("PickerVariant", "Auto")))
        variant = variant if variant in names else active if active in names else names[0]
        self.theme_box.setCurrentIndex(names.index(variant))
        self._use(draft.ThemeDraft(themes.theme_dir(ws.oc_dir, variant), variant), resources)

    def open_partition(self):
        if not self._discard_ok():
            return
        before = self.window.workspace
        self.window.find_efi()
        if self.window.workspace is not None and self.window.workspace is not before:
            self.load_efi()
            if not self.draft:
                QMessageBox.information(self, "Theme Studio",
                                        "That EFI has no themes in OC/Resources/Image.")
            self.refresh()

    def open_zip(self):
        if not self._discard_ok():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open theme", str(Path.home()), "Zip archives (*.zip)")
        if path:
            self.load_zip(path)

    def load_zip(self, path):
        source = themes.ImportSource(path)
        root = source.__enter__()
        found = themes.find_themes_in(root)
        if not found:
            source.__exit__()
            raise ValueError("No .icns theme files were found there.")
        self._zip = source                      # kept: holds the other themes in the archive
        self.source = "zip"
        self.source_label.setText(f"From {Path(path).name}")
        self.theme_box.clear()
        for folder, label in found:
            self.theme_box.addItem(label, str(folder))
        fonts = next((p.parent for p in root.rglob("Font") if p.is_dir()), None)
        self._zip_resources = fonts
        self._use_zip(0)

    def _use_zip(self, index):
        installed = self.window.workspace.oc_dir / "Resources" if self.window.workspace else None
        self._use(draft.ThemeDraft(self.theme_box.itemData(index), self.theme_box.itemText(index)),
                  self._zip_resources or installed)

    def choose_theme(self):
        index = self.theme_box.currentIndex()
        if self.draft and self.theme_box.currentText() == self.draft.variant:
            return
        if not self._discard_ok():
            self.theme_box.setCurrentText(self.draft.variant)
            return
        if self.source == "zip":
            self._use_zip(index)
        else:
            ws = self.window.workspace
            variant = self.theme_box.itemData(index)
            self._use(draft.ThemeDraft(themes.theme_dir(ws.oc_dir, variant), variant), ws.oc_dir / "Resources")

    def _use(self, new, resources):
        self.draft, self.resources = new, resources
        self._end_adjust()
        self.refresh()

    # ---- display ----
    def _size(self):
        return tuple(int(n) for n in self.size_box.currentText().split("×"))

    def _scale(self):
        return self.scale_box.currentIndex() or picker.auto_scale(self.root, self._size()[1])

    def redraw(self):
        if not self.draft:
            self.view.set_picker(None)
            return
        width, height = self._size()
        shown = picker.Picker(self.draft.folder, self.resources, self.root, width, height, self._scale(),
                              tuple(n for n, box in self.examples.items() if box.isChecked()), self.modded)
        old = self.view.picker
        if old:
            for name in ("selected", "cursor", "hide_auxiliary", "drawer_focused", "drawer_hovered",
                         "tool_selected", "tool_first", "menu"):
                setattr(shown, name, getattr(old, name))
        self.view.set_picker(shown)

    def _thumbnail(self, data):
        image = themes.icns_image(data)
        if image.isNull():
            return None
        pixmap = QPixmap(52, 52)
        pixmap.fill(QColor(*(themes.background_color(self.root) or themes.APPLE_BLACK)))
        painter = QPainter(pixmap)
        scaled = image.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        painter.drawImage((52 - scaled.width()) // 2, (52 - scaled.height()) // 2, scaled)
        painter.end()
        return QIcon(pixmap)

    def refresh(self):
        chosen = self.selected_icon()
        self.icons.blockSignals(True)
        self.icons.clear()
        if self.draft:
            written, removed = self.draft.changes()
            for icon in themes.ICONS:
                data = self.draft.get(icon.name)
                changed = f"{icon.name}.icns" in written or f"{icon.name}.icns" in removed
                item = QListWidgetItem(("● " if changed else "") + icon.name)
                item.setData(NAME, icon.name)
                size = ("any size" if icon.name == "Background" else
                        f"{'' if icon.exact else 'up to '}{icon.width}×{icon.height} (2x art is double)")
                item.setToolTip(f"{icon.about}\n{size}\n{'Required' if icon.required else 'Optional'}")
                try:
                    thumb = self._thumbnail(data) if data else None
                except ValueError:
                    thumb = None
                if thumb:
                    item.setIcon(thumb)
                else:
                    item.setText(item.text() + f"\n({'missing' if icon.required else 'not set'})")
                self.icons.addItem(item)
                if icon.name == chosen:
                    self.icons.setCurrentItem(item)
        self.icons.blockSignals(False)
        self.redraw()
        self._status()

    def _status(self):
        dirty = bool(self.draft and self.draft.dirty)
        self.saved_label.setText("● Unsaved theme changes — nothing has been written yet" if dirty
                                 else "Nothing to save" if self.draft else "")
        for widget in (self.export_button, self.save_button):
            widget.setEnabled(bool(self.draft))
        self.save_button.setEnabled(bool(self.draft and self.window.workspace))
        self.save_button.setText("Save to EFI" if self.source == "efi" else "Install into EFI…")
        self.test_button.setEnabled(bool(self.draft and self.window.workspace))
        self._check()

    # ---- errors ----
    def _check(self):
        self.problems.blockSignals(True)
        self.problems.clear()
        self.findings = []
        if self.draft:
            ws = self.window.workspace
            self.findings = checker.check(self.draft.folder, self.window.doc.root if ws else None,
                                          ws.oc_dir if ws else None)
        for finding in self.findings:
            mark = {"error": "✖", "warning": "⚠"}.get(finding.level, "•")
            item = QListWidgetItem(f"{mark} {finding.message}")
            item.setToolTip(f"Fix: {finding.fix}" if finding.fix else "Cannot be fixed automatically")
            self.problems.addItem(item)
        self.problems.blockSignals(False)
        errors = sum(f.level == checker.ERROR for f in self.findings)
        if not self.draft:
            text = "Open a theme .zip, or read the themes on your EFI partition."
        elif not self.findings:
            text = "✓ No errors found in this theme."
        else:
            text = f"{errors} error(s), {len(self.findings) - errors} warning(s)"
        if self.draft and self.view.picker and self.view.picker.font is None:
            text += " · No Resources/Font, so preview labels use a stand-in font."
        if self.draft and not self.window.workspace:
            text += " · No EFI is open: you can edit and export, but not install or test."
        self.summary.setText(text)
        self.problems.setVisible(bool(self.findings))
        self.fix_button.setEnabled(False)
        self.fix_all_button.setEnabled(any(f.fix and f.name for f in self.findings))

    def _show_finding(self, row):
        finding = self.findings[row] if 0 <= row < len(self.findings) else None
        self.fix_button.setEnabled(bool(finding and finding.fix and finding.name))
        if finding and finding.name:
            for index in range(self.icons.count()):
                if self.icons.item(index).data(NAME) == finding.name:
                    self.icons.setCurrentRow(index)

    def _donor(self):
        """An installed theme to borrow missing icons from."""
        ws = self.window.workspace
        if not ws:
            return None
        names = themes.list_themes(ws.oc_dir)
        best = "Acidanthera\\GoldenGate"
        for name in ([best] if best in names else []) + names:
            if not (self.source == "efi" and name == self.draft.variant):
                return themes.theme_dir(ws.oc_dir, name)
        return None

    def _fix(self, findings):
        donor, failed = self._donor(), []
        self.draft.remember(sorted({f.name for f in findings}))       # one undo step
        for finding in findings:
            try:
                data = checker.repair(self.draft.folder, finding, donor)
            except (ValueError, OSError):
                data = None
            if data is None:
                failed.append(finding.name)
            else:
                self.draft.set(finding.name, data, record=False)
        self._changed()
        if failed:
            QMessageBox.information(self, "Theme Studio", "Nothing to build these from, so add a picture "
                                    "for them: " + ", ".join(sorted(set(failed))))

    def fix_selected(self):
        row = self.problems.currentRow()
        if self.draft and 0 <= row < len(self.findings) and self.findings[row].fix:
            self._fix([self.findings[row]])

    def fix_all(self):
        self._need_draft()
        # Widths are matched last, after the pictures they depend on are sound.
        todo = sorted((f for f in self.findings if f.fix and f.name),
                      key=lambda f: f.fix == "Match the Selector width")
        if todo:
            self._fix(todo)

    def convert_images(self):
        ConverterDialog(self, self).exec()

    def selected_icon(self):
        item = self.icons.currentItem()
        return item.data(NAME) if item else None

    def _require_icon(self):
        self._need_draft()
        name = self.selected_icon()
        if not name:
            raise ValueError("Select an icon first.")
        return name

    # ---- editing ----
    def replace(self, name=None, path=None):
        name = name or self._require_icon()
        if name == "Background":
            return self.background_picture(path)
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, f"New image for {name}", str(Path.home()), "Images (*.png *.jpg *.jpeg *.svg *.bmp *.icns)")
        if path:
            self.draft.set(name, themes.icns_from_file(path, name))
            self._changed()

    def _changed(self):
        self._end_adjust()
        self.refresh()

    def remove(self):
        self.draft.set(self._require_icon(), None)
        self._changed()

    def revert(self):
        self.draft.revert(self._require_icon())
        self._changed()

    def revert_all(self):
        self._need_draft()
        self.draft.set_many({i.name: self.draft.original.get(f"{i.name}.icns") for i in themes.ICONS})
        self._changed()

    def undo(self):
        if self.draft and self.draft.undo():
            self._changed()

    def export_icon(self):
        name = self._require_icon()
        data = self.draft.get(name)
        if not data:
            raise ValueError("This theme has no such icon.")
        target, _ = QFileDialog.getSaveFileName(self, "Export PNG", str(Path.home() / f"{name}.png"), "PNG (*.png)")
        if target and not themes.icns_image(data).save(target, "PNG"):
            raise OSError("The PNG could not be written.")

    def choose_tint(self):
        color = QColorDialog.getColor(self.tint, self, "Tint colour")
        if color.isValid():
            self.tint = color
            self.tint_button.setIcon(self._swatch(color))
            slider = self.sliders["tint_strength"][0]
            if slider.value():
                self.apply_adjust()
            else:
                slider.setValue(50)

    def _swatch(self, color):
        pixmap = QPixmap(16, 16)
        pixmap.fill(color)
        return QIcon(pixmap)

    def _end_adjust(self):
        """Keep what the sliders did and put them back to neutral."""
        self._adjusting = None
        for slider, start in getattr(self, "sliders", {}).values():
            slider.blockSignals(True)
            slider.setValue(start)
            slider.blockSignals(False)

    def apply_adjust(self):
        if not self.draft:
            return
        if self._adjusting is None:
            if self.scope_box.currentIndex():
                names = [i.name for i in themes.ICONS if i.name != "Background" and self.draft.get(i.name)]
            else:
                names = [self.selected_icon()] if self.selected_icon() else []
            if not names:
                return
            self.draft.remember(names)
            self._adjusting = {n: self.draft.get(n) for n in names if self.draft.get(n)}
        values = {key: slider.value() for key, (slider, _) in self.sliders.items()}
        self.draft.set_many({n: draft.adjusted(data, self.tint, **values)
                             for n, data in self._adjusting.items()}, record=False)
        self._repaint_icons()

    def _repaint_icons(self):
        """Update thumbnails without disturbing the selection or the sliders."""
        for row in range(self.icons.count()):
            item = self.icons.item(row)
            name = item.data(NAME)
            if name in (self._adjusting or {}):
                item.setIcon(self._thumbnail(self.draft.get(name)) or QIcon())
                if not item.text().startswith("● "):
                    item.setText("● " + item.text())
        self.redraw()
        self._status()

    def background_picture(self, path=None):
        self._need_draft()
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Background picture", str(Path.home()), "Images (*.png *.jpg *.jpeg *.svg *.bmp *.icns)")
        if not path:
            return
        if path.lower().endswith(".icns"):
            data = themes.icns_from_file(path, "Background")
        else:
            data = draft.screen_background(path, *self._size(), self._scale())
        self.draft.set("Background", data)
        self._changed()

    def remove_background(self):
        self._need_draft()
        self.draft.set("Background", None)
        self._changed()

    def background_colour(self):
        color = QColorDialog.getColor(
            QColor(*(themes.background_color(self.root) or themes.APPLE_BLACK)), self, "Background colour")
        if color.isValid():
            self.set_colour((color.red(), color.green(), color.blue()))

    def set_colour(self, rgb):
        if self.window.doc:             # part of config.plist: saved with the main Save button
            self.window.doc.checkpoint()
            themes.set_background_color(self.window.doc.root, rgb)
            self.window.editor.refresh()
        else:
            themes.set_background_color(self.scratch, rgb)
        self.refresh()
        if self.window.doc:
            self.saved_label.setText("Colour changed in config.plist: press Save in the main window to keep it.")

    # ---- output ----
    def export(self):
        self._need_draft()
        name = self.draft.variant.split("\\")[-1]
        path, _ = QFileDialog.getSaveFileName(
            self, "Export theme", str(Path.home() / f"{name}.zip"), "Zip archives (*.zip)")
        if path:
            themes.export_zip(self.draft.folder, path, self.draft.variant)

    def save(self):
        self._need_draft()
        ws = self.window.workspace
        if not ws:
            raise ValueError("Read an EFI partition first.")
        if self.source == "efi":
            self._save_installed(ws)
        else:
            self._install(ws)

    def _save_installed(self, ws):
        written, removed = self.draft.changes()
        relative = Path("Resources", "Image", *self.draft.variant.split("\\"))
        if written:
            keep = workspace.state_dir() / "replaced-icons" / self.draft.variant.replace("\\", "-")
            keep.mkdir(parents=True, exist_ok=True)
            for name in written:
                if name in self.draft.original:
                    (keep / name).write_bytes(self.draft.original[name])
            with tempfile.TemporaryDirectory() as staging:     # one copy, one password prompt
                for name, data in written.items():
                    (Path(staging) / name).write_bytes(data)
                ws.put_tree(staging, relative)
        for name in removed:
            ws.remove(relative / name)
        self.draft.saved()
        self.refresh()
        self.saved_label.setText(f"Saved to {ws.real_dir / relative}")

    def _install(self, ws):
        suggestion = self.draft.variant
        name, ok = QInputDialog.getText(self, "Install theme", "Name as Vendor\\Set", text=suggestion)
        if not ok:
            return
        name = name.strip().replace("/", "\\")
        if not themes.valid_variant(name) or len(name.split("\\")) != 2:
            raise ValueError("Use the form Vendor\\Set with plain ASCII names.")
        relative = Path("Resources", "Image", *name.split("\\"))
        if themes.theme_dir(ws.oc_dir, name).exists():
            if QMessageBox.question(self, "Replace theme", f"Replace the existing {name}? A backup is kept.") \
                    != QMessageBox.StandardButton.Yes:
                return
            ws.remove(relative)
        ws.put_tree(self.draft.folder, relative)
        self.load_efi(name)
        self.refresh()
        self.saved_label.setText(f"Installed {name}. Use Apply Theme on the Themes page to select it.")

    def test_run(self):
        self._need_draft()
        ws = self.window.workspace
        if not ws:
            raise ValueError("Read an EFI partition first: the test boots its OpenCore.")
        root = copy.deepcopy(self.window.doc.root)
        themes.apply_to_config(root, self.draft.variant)
        TestRunDialog(self, ws.oc_dir, root, (self.draft.variant, self.draft.folder)).exec()

    def reject(self):
        if self._discard_ok():
            super().reject()
