"""OpenCanopy themes: Resources/Image/<Vendor>/<Set>/*.icns"""
import shutil
import struct
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter


@dataclass(frozen=True)
class Icon:
    name: str
    width: int          # 1x size, exact or maximum
    height: int
    exact: bool
    required: bool
    about: str


def _entry(name, about, required=False):
    return Icon(name, 128, 128, True, required, about)


# Sizes and mandatory set from OpenCanopy (GuiApp.c / Configuration.pdf), OpenCore 1.0.8.
ICONS = [
    _entry("HardDrive", "Generic OS", True), _entry("ExtHardDrive", "External generic OS", True),
    _entry("Apple", "macOS"), _entry("ExtApple", "External macOS"),
    _entry("AppleRecv", "macOS Recovery"), _entry("ExtAppleRecv", "External Recovery"),
    _entry("AppleTM", "Time Machine"), _entry("ExtAppleTM", "External Time Machine"),
    _entry("Windows", "Windows"), _entry("ExtWindows", "External Windows"),
    _entry("Other", "Custom entry"), _entry("ExtOther", "External custom entry"),
    _entry("OpticalDrive", "Optical disc"), _entry("SdCard", "SD card"),
    _entry("Tool", "Tool"), _entry("Shell", "UEFI Shell"), _entry("ResetNVRAM", "Reset NVRAM"),
    Icon("Selected", 144, 144, True, True, "Highlight behind selection"),
    Icon("Selector", 144, 40, False, True, "Selection marker"),
    Icon("SetDefault", 144, 40, False, True, "Set-default marker (same width as Selector)"),
    Icon("Left", 40, 40, True, True, "Scroll left"),
    Icon("Right", 40, 40, True, True, "Scroll right"),
    Icon("Cursor", 144, 144, False, True, "Mouse pointer"),
    Icon("ShutDown", 128, 128, False, True, "Shut down button"),
    Icon("Restart", 128, 128, False, True, "Restart button"),
    Icon("BtnFocus", 144, 144, False, True, "Button focus ring"),
    Icon("Password", 288, 30, False, True, "Password box"),
    Icon("Dot", 10, 10, False, True, "Password dot"),
    Icon("Enter", 75, 30, False, True, "Password enter"),
    Icon("Lock", 144, 144, False, True, "Password lock"),
    Icon("Background", 0, 0, False, False, "Centred background picture"),
]
ICON_BY_NAME = {i.name: i for i in ICONS}

# Colour presets for NVRAM DefaultBackgroundColor (RGB).
APPLE_BLACK, APPLE_GRAY = (0, 0, 0), (0xBF, 0xBF, 0xBF)
BG_GUID = "4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14"
BG_NAME = "DefaultBackgroundColor"


# ---- ICNS ----
def read_icns(data):
    """{record type: payload} for a .icns file."""
    if len(data) < 8 or data[:4] != b"icns":
        raise ValueError("Not an .icns file.")
    records, offset = {}, 8
    while offset + 8 <= len(data):
        kind, size = struct.unpack(">4sI", data[offset:offset + 8])
        if size < 8 or offset + size > len(data):
            raise ValueError("Damaged .icns file.")
        records[kind.decode("latin-1")] = data[offset + 8:offset + size]
        offset += size
    return records


def write_icns(png_1x, png_2x):
    """OpenCanopy reads ic07 at 1x scaling and ic13 at 2x."""
    body = b"".join(struct.pack(">4sI", kind, len(png) + 8) + png
                    for kind, png in ((b"ic07", png_1x), (b"ic13", png_2x)))
    return struct.pack(">4sI", b"icns", len(body) + 8) + body


def icns_image(data, scale=2):
    records = read_icns(data)
    order = ("ic13", "ic07") if scale == 2 else ("ic07", "ic13")
    for kind in order:
        if kind in records:
            image = QImage.fromData(records[kind])
            if not image.isNull():
                return image
    return QImage()


def png_bytes(image):
    array = QByteArray()
    buffer = QBuffer(array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.convertToFormat(QImage.Format.Format_RGBA8888).save(buffer, "PNG")
    return bytes(array.data())


def _scaled(image, width, height):
    return image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)


def _fit(image, icon, scale):
    """Resize to what OpenCanopy accepts, keeping the aspect ratio."""
    if icon.name == "Background":
        if scale == 2:
            return image
        return _scaled(image, max(1, image.width() // 2), max(1, image.height() // 2))
    width, height = icon.width * scale, icon.height * scale
    if icon.exact:
        inner = image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        canvas = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.drawImage((width - inner.width()) // 2, (height - inner.height()) // 2, inner)
        painter.end()
        return canvas
    # "up to" icons: treat the source as the 2x artwork, only ever shrink.
    ratio = min(1.0, icon.width * 2 / image.width(), icon.height * 2 / image.height()) * scale / 2
    return _scaled(image, max(1, round(image.width() * ratio)), max(1, round(image.height() * ratio)))


def icns_from_file(path, icon_name):
    """Turn a PNG/JPEG/SVG/… (or a ready .icns) into .icns bytes for this icon slot."""
    path = Path(path)
    if path.suffix.lower() == ".icns":
        data = path.read_bytes()
        records = read_icns(data)
        if "ic07" not in records and "ic13" not in records:
            raise ValueError("This .icns has no 128 px (ic07/ic13) images, which OpenCanopy needs. "
                             "Choose a PNG instead.")
        return data
    image = QImage(str(path))
    if image.isNull():
        raise ValueError(f"Could not read an image from {path.name}")
    icon = ICON_BY_NAME[icon_name]
    return write_icns(png_bytes(_fit(image, icon, 1)), png_bytes(_fit(image, icon, 2)))


# ---- theme folders ----
def image_dir(oc_dir):
    return Path(oc_dir) / "Resources" / "Image"


def is_theme(folder):
    return any(p.suffix.lower() == ".icns" and not p.name.startswith(".") for p in folder.iterdir())


def list_themes(oc_dir):
    """PickerVariant names ('Vendor\\Set') installed in this OC folder."""
    base = image_dir(oc_dir)
    if not base.is_dir():
        return []
    found = [p for p in base.rglob("*") if p.is_dir() and is_theme(p)]
    return sorted((p.relative_to(base).as_posix().replace("/", "\\") for p in found), key=str.lower)


def theme_dir(oc_dir, variant):
    return image_dir(oc_dir).joinpath(*variant.split("\\"))


def resolve_variant(variant):
    if variant in ("Auto", "Default", ""):
        return "Acidanthera\\GoldenGate"
    return variant


def valid_variant(name):
    parts = name.split("\\")
    bad = set('<>:"/|?*')
    return all(p and p not in (".", "..") and not (set(p) & bad) and p.isascii() for p in parts)


def check_theme(folder):
    """Problems that would stop OpenCanopy from loading this theme."""
    folder = Path(folder)
    files = {p.stem: p for p in folder.glob("*.icns")}
    problems = [f"Missing required icon: {i.name}" for i in ICONS if i.required and i.name not in files]
    widths = {}
    for name, path in files.items():
        icon = ICON_BY_NAME.get(name)
        if icon is None:
            continue
        try:
            records = read_icns(path.read_bytes())
        except ValueError as error:
            problems.append(f"{name}: {error}")
            continue
        for kind, scale in (("ic07", 1), ("ic13", 2)):
            if kind not in records:
                problems.append(f"{name}: no {scale}x image ({kind})")
                continue
            image = QImage.fromData(records[kind])
            if scale == 1:
                widths[name] = image.width()
            if name == "Background":
                continue
            width, height = icon.width * scale, icon.height * scale
            wrong = ((image.width(), image.height()) != (width, height) if icon.exact
                     else image.width() > width or image.height() > height or image.isNull())
            if wrong:
                need = "exactly" if icon.exact else "at most"
                problems.append(f"{name} {scale}x is {image.width()}×{image.height()}, "
                                f"must be {need} {width}×{height}")
    if "Selector" in widths and "SetDefault" in widths and widths["Selector"] != widths["SetDefault"]:
        problems.append("Selector and SetDefault must be the same width")
    return problems


def safe_extract(archive, destination):
    """Unzip theme files only, refusing paths that escape the destination."""
    total = 0
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            path = PurePosixPath(info.filename.replace("\\", "/"))
            if info.is_dir() or "__MACOSX" in path.parts or path.name.startswith("."):
                continue
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("The archive contains unsafe paths.")
            if path.suffix.lower() not in (".icns", ".lbl", ".l2x", ".fnt", ".png", ".wav", ".mp3"):
                continue
            total += info.file_size
            if total > 200 * 1024 * 1024:
                raise ValueError("The archive is too large to be a theme.")
            target = Path(destination).joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))


def find_themes_in(source):
    """[(folder, suggested 'Vendor\\Set')] inside an extracted or chosen folder."""
    source = Path(source)
    folders = [p for p in [source, *source.rglob("*")] if p.is_dir() and is_theme(p)]
    result = []
    for folder in folders:
        parts = list(folder.relative_to(source).parts) or [source.name]
        lowered = [p.lower() for p in parts]
        if "image" in lowered:
            parts = parts[len(lowered) - lowered[::-1].index("image"):]
        if len(parts) < 2:
            parent = folder.parent.name if folder != source else source.parent.name
            vendor = "Custom" if folder != source or parent.lower() in ("image", "downloads", "tmp") else parent
            parts = [vendor, parts[-1]]
        result.append((folder, "\\".join(parts[-2:])))
    return result


class ImportSource:
    """A theme folder or .zip, unpacked to a temporary folder if needed."""

    def __init__(self, path):
        self.path = Path(path)
        self._temp = None

    def __enter__(self):
        if self.path.is_dir():
            return self.path
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-theme-")
        root = Path(self._temp.name) / self.path.stem
        root.mkdir()
        safe_extract(self.path, root)
        return root

    def __exit__(self, *exc):
        if self._temp:
            self._temp.cleanup()


def export_zip(folder, target, variant):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(Path(folder).iterdir()):
            if path.is_file() and not path.name.startswith("."):
                zf.write(path, f"Resources/Image/{variant.replace(chr(92), '/')}/{path.name}")


def resources_in(folder):
    """The Resources folder inside a chosen folder (e.g. an OcBinaryData checkout)."""
    folder = Path(folder)
    for candidate in (folder, folder / "Resources"):
        if (candidate / "Image").is_dir() or (candidate / "Font").is_dir():
            return candidate
    raise ValueError("That folder has no Resources/Image or Resources/Font inside it.")


def copy_theme(source, target):
    target.mkdir(parents=True, exist_ok=True)
    for path in Path(source).iterdir():
        if path.is_file() and not path.name.startswith("."):
            shutil.copyfile(path, target / path.name)


# ---- config changes needed to show a theme ----
def apply_to_config(root, variant):
    """Set up config for this theme. Returns descriptions of what changed."""
    changes = []

    def put(node, key, value, label):
        if node.get(key) != value:
            node[key] = value
            changes.append(f"{label} → {value}")

    boot = root.setdefault("Misc", {}).setdefault("Boot", {})
    put(boot, "PickerVariant", variant, "PickerVariant")
    put(boot, "PickerMode", "External", "PickerMode")
    drivers = root.setdefault("UEFI", {}).setdefault("Drivers", [])
    canopy = [d for d in drivers if isinstance(d, dict) and d.get("Path", "").lower() == "opencanopy.efi"]
    if not canopy:
        drivers.append({"Arguments": "", "Comment": "Graphical picker", "Enabled": True,
                        "LoadEarly": False, "Path": "OpenCanopy.efi"})
        changes.append("Add the OpenCanopy.efi driver")
    elif not any(d.get("Enabled") for d in canopy):
        canopy[0]["Enabled"] = True
        changes.append("Enable the OpenCanopy.efi driver")
    return changes


def missing_runtime(oc_dir):
    """Files OpenCanopy needs besides the theme."""
    oc_dir = Path(oc_dir)
    missing = []
    if not (oc_dir / "Drivers" / "OpenCanopy.efi").is_file():
        missing.append("Drivers/OpenCanopy.efi (from the OpenCore release you use)")
    for folder in ("Font", "Label"):
        path = oc_dir / "Resources" / folder
        if not path.is_dir() or not any(path.iterdir()):
            missing.append(f"Resources/{folder} (from OcBinaryData; use “Import Resources”)")
    return missing


def background_color(root):
    try:
        data = root["NVRAM"]["Add"][BG_GUID][BG_NAME]
        return (data[2], data[1], data[0])
    except (KeyError, IndexError, TypeError):
        return None


def set_background_color(root, rgb):
    """Write the BGRx value and list it under NVRAM Delete so it replaces the stored one."""
    nvram = root.setdefault("NVRAM", {})
    red, green, blue = rgb
    nvram.setdefault("Add", {}).setdefault(BG_GUID, {})[BG_NAME] = bytes((blue, green, red, 0))
    names = nvram.setdefault("Delete", {}).setdefault(BG_GUID, [])
    if BG_NAME not in names:
        names.append(BG_NAME)
