"""Render the OpenCanopy boot picker as OpenCore would lay it out.

Positions follow Platform/OpenCanopy (Views/BootPicker.c, Views/Common.c), OpenCore 1.0.8.
The boot entries found on real disks cannot be known here, so example ones are used.
"""
import struct
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from . import checker, themes

ATTR_VOLUME_ICON, ATTR_GENERIC_LABEL, ATTR_POINTER = 0x1, 0x4, 0x10
ATTR_MINIMAL, ATTR_FLAVOUR, ATTR_REVERSED = 0x40, 0x80, 0x100


@dataclass
class Entry:
    name: str
    kind: str                # apple, recovery, windows, other, tool, system, linux
    flavour: str
    auxiliary: bool = False
    external: bool = False


EXAMPLES = {
    "macOS": Entry("macOS", "apple", "Apple"),
    "Windows": Entry("Windows", "windows", "Windows"),
    "Linux": Entry("Linux", "linux", "Linux"),
    "macOS Recovery": Entry("Recovery", "recovery", "AppleRecv:Apple", auxiliary=True),
    "External drive": Entry("External", "linux", "Auto", external=True),
}


def entries_for(root, examples):
    """Example disk entries followed by what this config itself adds."""
    found = [EXAMPLES[name] for name in EXAMPLES if name in examples]
    misc = root.get("Misc", {})
    for key, kind in (("Entries", "other"), ("Tools", "tool")):
        for item in misc.get(key, []):
            if isinstance(item, dict) and item.get("Enabled"):
                found.append(Entry(str(item.get("Name") or item.get("Comment") or key), kind,
                                   str(item.get("Flavour") or "Auto"), bool(item.get("Auxiliary"))))
    drivers = {str(d.get("Path", "")).lower() for d in root.get("UEFI", {}).get("Drivers", [])
               if isinstance(d, dict) and d.get("Enabled")}
    for driver, name, flavour in (("resetnvramentry.efi", "Reset NVRAM", "ResetNVRAM"),
                                  ("togglesipentry.efi", "Toggle SIP", "Tool"),
                                  ("firmwaresettingsentry.efi", "Firmware Settings", "FirmwareSettings")):
        if driver in drivers:
            found.append(Entry(name, "system", flavour, auxiliary=True))
    return found


def auto_scale(root, height):
    value = root.get("UEFI", {}).get("Output", {}).get("UIScale", 0)
    if value in (1, 2):
        return value
    return 2 if height >= 1800 else 1


class BitmapFont:
    """OpenCore's Resources/Font (AngelCode binary BMF)."""

    def __init__(self, folder, scale):
        data = (folder / f"Font_{scale}x.bin").read_bytes()
        self.sheet = QImage(str(folder / f"Font_{scale}x.png"))
        if data[:3] != b"BMF" or self.sheet.isNull():
            raise ValueError("unsupported font")
        if not self.sheet.hasAlphaChannel():
            # OpenCore's font sheet is a greyscale coverage mask: use brightness as alpha.
            self.sheet = self.sheet.convertToFormat(QImage.Format.Format_Grayscale8)
            if not self.sheet.reinterpretAsFormat(QImage.Format.Format_Alpha8):
                raise ValueError("unsupported font")
        self.chars, offset = {}, 4
        while offset + 5 <= len(data):
            block, size = struct.unpack_from("<BI", data, offset)
            offset += 5
            if block == 4:
                for start in range(offset, offset + size - 19, 20):
                    c = struct.unpack_from("<IHHHHhhhBB", data, start)
                    self.chars[c[0]] = c[1:8]
            offset += size

    def render(self, text, color, height):
        glyphs = [self.chars.get(ord(c)) or self.chars.get(ord("?")) for c in text]
        glyphs = [g for g in glyphs if g]
        width = sum(g[6] for g in glyphs) + 2
        image = QImage(max(1, width), height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        x = 0
        for gx, gy, gw, gh, xoffset, yoffset, advance in glyphs:
            painter.drawImage(x + xoffset, yoffset, self.sheet.copy(gx, gy, gw, gh))
            x += advance
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(image.rect(), color)
        painter.end()
        return image


def read_label(data, color):
    """A .lbl/.l2x file: type byte, big-endian width and height, then palette indexes."""
    if len(data) < 5:
        return None
    _, width, height = struct.unpack_from(">BHH", data)
    if not width or not height or len(data) != 5 + width * height:
        return None
    # OpenCanopy's palette: these indexes are grey levels, anything else is level 0.
    levels = {0x00: 255, 0xf6: 238, 0xf7: 221, 0x2a: 204, 0xf8: 187, 0xf9: 170, 0x55: 153,
              0xfa: 136, 0xfb: 119, 0x80: 102, 0xfc: 85, 0xfd: 68, 0xab: 51, 0xfe: 34, 0xff: 17}
    table = bytes(255 - levels.get(i, 0) for i in range(256))
    alpha = data[5:].translate(table)
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    for y in range(height):
        for x in range(width):
            image.setPixelColor(x, y, QColor(color.red(), color.green(), color.blue(),
                                             alpha[y * width + x]))
    return image


class Picker:
    """State and drawing for one theme at one screen size."""

    def __init__(self, theme_dir, resources_dir, root, width=1920, height=1080, scale=1,
                 examples=("macOS", "Windows", "Linux", "macOS Recovery")):
        self.theme = Path(theme_dir) if theme_dir else None
        self.resources = Path(resources_dir) if resources_dir else None
        self.root, self.width, self.height, self.scale = root, width, height, scale
        boot = root.get("Misc", {}).get("Boot", {})
        self.attributes = int(boot.get("PickerAttributes", 0))
        self.hide_auxiliary = bool(boot.get("HideAuxiliary", False))
        self.color = QColor(*(themes.background_color(root) or themes.APPLE_BLACK))
        light = self.color.red() * 299 + self.color.green() * 587 + self.color.blue() * 114 >= 186000
        self.ink = QColor("black" if light else "white")
        self.all_entries = entries_for(root, examples)
        self.selected = 0
        self.first = 0
        self.cursor = (width // 2, height // 2)
        self.hits = []           # (QRect, action) from the last render
        self._cache, self._labels = {}, {}
        self.font = None
        if self.resources:
            try:
                self.font = BitmapFont(self.resources / "Font", scale)
            except (OSError, ValueError, struct.error):
                pass

    # ---- artwork ----
    def icon(self, name):
        if name not in self._cache:
            image = None
            path = self.theme / f"{name}.icns" if self.theme else None
            if path and path.is_file():
                try:
                    # Show only what OpenCanopy itself would accept.
                    records = checker._records(path.read_bytes())
                    record = records.get("ic13" if self.scale == 2 else "ic07")
                    loaded = QImage.fromData(record) if record else QImage()
                    spec = themes.ICON_BY_NAME.get(name)
                    fits = name == "Background" or not spec or \
                        checker._fits(spec, self.scale, loaded.width(), loaded.height())
                    image = None if loaded.isNull() or not fits else loaded
                except (OSError, ValueError):
                    pass
            self._cache[name] = image
        return self._cache[name]

    def missing_required(self):
        return [i.name for i in themes.ICONS if i.required and self.icon(i.name) is None]

    def entry_icon(self, entry):
        ext = "Ext" if entry.external else ""
        for name in entry.flavour.split(":"):
            built_in = name in themes.ICON_BY_NAME
            if name and name != "Auto" and (built_in or self.attributes & ATTR_FLAVOUR):
                image = (self.icon(ext + name) if ext else None) or self.icon(name)
                if image is not None:
                    return image
        fallback = {"other": "Other", "tool": "Tool", "system": "Tool"}.get(entry.kind)
        for name in (fallback, "HardDrive"):
            if name:
                image = (self.icon(ext + name) if ext else None) or self.icon(name)
                if image is not None:
                    return image
        return None

    def label(self, entry):
        key = (entry.name, entry.kind)
        if key in self._labels:
            return self._labels[key]
        image = None
        if self.attributes & ATTR_GENERIC_LABEL and self.resources:
            name = {"apple": "Apple", "recovery": "AppleRecv", "windows": "Windows",
                    "other": "Other", "tool": "Tool", "linux": "EFIBoot"}.get(entry.kind)
            if entry.kind == "system":
                name = entry.flavour
            path = self.resources / "Label" / f"{name}.{'l2x' if self.scale == 2 else 'lbl'}"
            if path.is_file():
                image = read_label(path.read_bytes(), self.ink)
        if image is None and self.font:
            image = self.font.render(entry.name, self.ink, 12 * self.scale)
        if image is None:
            font = QFont()
            font.setPixelSize(11 * self.scale)
            image = QImage(128 * self.scale, 14 * self.scale, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.setFont(font)
            painter.setPen(self.ink)
            painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, entry.name)
            painter.end()
        self._labels[key] = image
        return image

    # ---- behaviour ----
    @property
    def entries(self):
        return [e for e in self.all_entries if not (self.hide_auxiliary and e.auxiliary)]

    def select(self, index):
        self.selected = max(0, min(index, len(self.entries) - 1))

    def show_auxiliary(self):
        self.hide_auxiliary = False

    def click(self, x, y):
        for rect, action in reversed(self.hits):
            if rect.contains(x, y):
                if action == "left":
                    self.select(self.selected - 1)
                elif action == "right":
                    self.select(self.selected + 1)
                elif isinstance(action, int):
                    self.select(action)
                return action
        return None

    # ---- drawing ----
    def render(self):
        s, W, H = self.scale, self.width, self.height
        screen = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
        screen.fill(self.color)
        painter = QPainter(screen)
        self.hits = []

        def draw(image, x, y, action=None):
            if image is None:
                return
            painter.drawImage(int(x), int(y), image)
            if action is not None:
                self.hits.append((QRect(int(x), int(y), image.width(), image.height()), action))

        background = self.icon("Background")
        if background is not None:
            draw(background, (W - background.width()) // 2, (H - background.height()) // 2)

        entries = self.entries
        self.select(self.selected)
        step, arrow = 152 * s, 40 * s
        maximum = W - 2 * arrow - 4 * 40
        visible_width = maximum - (maximum + 8 * s) % step
        visible = max(1, (visible_width + 8 * s) // step)
        left = (W - visible_width) // 2
        top = (H - 168 * s) // 2
        total = len(entries) * step - 8 * s
        if total <= visible_width:
            self.first = 0
            start = left + (visible_width - total) // 2
        else:
            self.first = min(max(self.first, self.selected - visible + 1), self.selected)
            self.first = max(0, min(self.first, len(entries) - visible))
            start = left - self.first * step
            if self.first > 0:
                draw(self.icon("Left"), 40, (H - arrow) // 2, "left")
            if self.first + visible < len(entries):
                draw(self.icon("Right"), W - arrow - 40, (H - arrow) // 2, "right")

        painter.save()
        painter.setClipRect(QRect(left, 0, visible_width, H))
        for index, entry in enumerate(entries):
            x, y = start + index * step + 8 * s, top + 8 * s
            if index == self.selected:
                selected, button = self.icon("Selected"), self.icon("Selector")
                if selected is not None:
                    draw(selected, x - 8 * s, top)
                    if button is not None:
                        draw(button, x - 8 * s + (selected.width() - button.width()) // 2,
                             top + selected.height() + 19 * s)
            image = self.entry_icon(entry)
            draw(image, x, y)
            self.hits.append((QRect(x, y, 128 * s, 152 * s), index))
            label = self.label(entry)
            offset = max(0, (128 * s - label.width()) // 2)
            painter.drawImage(QRect(x + offset, y + 152 * s - label.height(),
                                    min(label.width(), 128 * s), label.height()),
                              label, QRect(0, 0, min(label.width(), 128 * s), label.height()))
        painter.restore()

        if not self.attributes & ATTR_MINIMAL:
            focus = self.icon("BtnFocus")
            buttons = [self.icon("ShutDown"), self.icon("Restart")]
            names = ["shutdown", "restart"]
            if self.attributes & ATTR_REVERSED:
                buttons.reverse()
                names.reverse()
            sizes = [(max(b.width(), focus.width()) if focus else b.width(),
                      max(b.height(), focus.height()) if focus else b.height()) if b else (0, 0)
                     for b in buttons]
            row = sizes[0][0] + sizes[1][0] + 36 * s
            row_height = max(sizes[0][1], sizes[1][1])
            x = (W - row) // 2
            y = H - row_height - 36 * s
            for image, name, (w, h) in zip(buttons, names, sizes):
                if image is not None:
                    draw(image, x + (w - image.width()) // 2, y + (h - image.height()) // 2, name)
                x += w + 36 * s

        if self.attributes & ATTR_POINTER:
            draw(self.icon("Cursor"), self.cursor[0] - 4 * s, self.cursor[1] - 4 * s)
        painter.end()
        return screen
