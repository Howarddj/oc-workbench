"""An in-memory working copy of a theme: change it freely, write it only when asked."""
import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from . import themes


def adjusted(data, tint=None, tint_strength=0, brightness=0, opacity=100):
    """Recolour, lighten/darken or fade every image of an .icns (percentages)."""
    images = {}
    for kind, record in themes.read_icns(data).items():
        if kind not in ("ic07", "ic13"):
            continue
        image = QImage.fromData(record).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        if image.isNull():
            raise ValueError("This icon holds an image format that cannot be edited.")
        painter = QPainter(image)
        # SourceAtop paints only where the artwork already is.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        if tint is not None and tint_strength:
            color = QColor(tint)
            color.setAlphaF(min(1.0, tint_strength / 100))
            painter.fillRect(image.rect(), color)
        if brightness:
            color = QColor("white" if brightness > 0 else "black")
            color.setAlphaF(min(1.0, abs(brightness) / 100))
            painter.fillRect(image.rect(), color)
        if opacity < 100:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.fillRect(image.rect(), QColor(0, 0, 0, round(255 * opacity / 100)))
        painter.end()
        images[kind] = themes.png_bytes(image)
    if not images:
        raise ValueError("This icon has no images OpenCanopy uses.")
    first = next(iter(images.values()))
    return themes.write_icns(images.get("ic07", first), images.get("ic13", first))


def screen_background(path, width, height, scale):
    """A picture cropped to cover the whole screen (OpenCanopy centres it unscaled)."""
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(f"Could not read an image from {Path(path).name}")

    def cover(w, h):
        big = image.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
        return themes.png_bytes(big.copy((big.width() - w) // 2, (big.height() - h) // 2, w, h))

    w, h = width // scale, height // scale
    return themes.write_icns(cover(w, h), cover(w * 2, h * 2))


class ThemeDraft:
    def __init__(self, source, variant):
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-draft-")
        self.folder = Path(self._temp.name) / "theme"
        themes.copy_theme(source, self.folder)
        self.variant = variant
        self.original = self._read()
        self.history = []

    def _read(self):
        return {p.name: p.read_bytes() for p in self.folder.iterdir() if p.is_file()}

    def _path(self, name):
        return self.folder / f"{name}.icns"

    def get(self, name):
        path = self._path(name)
        return path.read_bytes() if path.is_file() else None

    def _write(self, name, data):
        if data is None:
            self._path(name).unlink(missing_ok=True)
        else:
            self._path(name).write_bytes(data)

    def set_many(self, icons, record=True):
        """Replace (or with None, remove) several icons as one undo step."""
        old = {name: self.get(name) for name, data in icons.items() if self.get(name) != data}
        if record and old:
            self.history.append(old)
        for name in old:
            self._write(name, icons[name])

    def set(self, name, data, record=True):
        self.set_many({name: data}, record)

    def remember(self, names):
        """Start one undo step for changes that follow with record=False (slider drags)."""
        self.history.append({name: self.get(name) for name in names})

    def undo(self):
        if not self.history:
            return False
        for name, data in self.history.pop().items():
            self._write(name, data)
        return True

    def revert(self, name):
        self.set(name, self.original.get(f"{name}.icns"))

    def changes(self):
        """({file name: new bytes}, [removed file names]) compared with the source."""
        now = self._read()
        written = {n: d for n, d in now.items() if self.original.get(n) != d}
        return written, sorted(set(self.original) - set(now))

    @property
    def dirty(self):
        written, removed = self.changes()
        return bool(written or removed)

    def saved(self):
        self.original = self._read()
        self.history.clear()

    def write_to(self, target):
        shutil.copytree(self.folder, target, dirs_exist_ok=True)
