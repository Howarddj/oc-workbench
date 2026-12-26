"""Find what OpenCanopy would reject in a theme, and repair what can be repaired.

The rules follow Platform/OpenCanopy (Images.c and GuiApp.c) in OpenCore 1.0.8.
"""
import struct
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from . import themes

ERROR, WARNING, INFO = "error", "warning", "info"
PNG = b"\x89PNG\r\n\x1a\n"
MIN_CURSOR = 4                  # BOOT_CURSOR_OFFSET
PICTURES = (".png", ".jpg", ".jpeg", ".svg", ".bmp", ".webp", ".gif")


@dataclass
class Finding:
    level: str
    name: str                   # icon the finding is about, or ""
    message: str
    fix: str = ""               # what "Fix" would do; empty when it cannot be fixed


def _records(data):
    """Like OpenCanopy: strict about the sizes in the file."""
    if len(data) < 16 or data[:4] != b"icns":
        raise ValueError("is not an .icns file (renaming a picture does not convert it)")
    if struct.unpack(">I", data[4:8])[0] != len(data):
        raise ValueError("is damaged: the size in its header does not match the file")
    records, offset = {}, 8
    while offset < len(data) - 8:
        kind, size = struct.unpack(">4sI", data[offset:offset + 8])
        if size < 12 or offset + size > len(data):
            raise ValueError("is damaged: it has a broken image record")
        records[kind.decode("latin-1")] = data[offset + 8:offset + size]
        offset += size
    return records


def _fits(icon, scale, width, height):
    want_w, want_h = icon.width * scale, icon.height * scale
    if icon.exact:
        return (width, height) == (want_w, want_h)
    return 0 < width <= want_w and 0 < height <= want_h


def check_icon(name, data):
    """Findings for one icon file."""
    icon = themes.ICON_BY_NAME[name]
    # An optional entry icon that is wrong is skipped; a required one stops the whole theme.
    level = ERROR if icon.required else WARNING
    result = "the graphical picker will not load" if icon.required else "it will not be shown"
    try:
        records = _records(data)
    except ValueError as error:
        return [Finding(level, name, f"{name}.icns {error}; {result}.", "Convert it again")]
    found = []
    for kind, scale in (("ic07", 1), ("ic13", 2)):
        if kind not in records:
            if scale == 1 and {"it32", "t8mk"} <= records.keys():
                continue
            found.append(Finding(level, name, f"{name} has no {scale}x image ({kind}); on a {scale}x "
                                              f"screen {result}.", "Create it from the other size"))
            continue
        payload = records[kind]
        image = QImage.fromData(payload) if payload.startswith(PNG) else QImage()
        if image.isNull():
            found.append(Finding(level, name, f"{name} {scale}x is not a readable PNG; {result}.",
                                 "Convert it again"))
        elif name != "Background" and not _fits(icon, scale, image.width(), image.height()):
            need = "exactly" if icon.exact else "at most"
            found.append(Finding(level, name, f"{name} {scale}x is {image.width()}×{image.height()}, "
                                              f"must be {need} {icon.width * scale}×{icon.height * scale}.",
                                 "Resize it"))
        elif name == "Cursor" and min(image.width(), image.height()) < MIN_CURSOR * scale:
            found.append(Finding(ERROR, name, f"Cursor {scale}x is too small.", "Resize it"))
    return found


def _width(folder, name):
    path = folder / f"{name}.icns"
    try:
        return themes.icns_image(path.read_bytes(), scale=1).width() if path.is_file() else 0
    except ValueError:
        return 0


def check(folder, root=None, oc_dir=None):
    """All findings for a theme folder, errors first. root and oc_dir add setup checks."""
    folder = Path(folder)
    found = []
    pictures = {p.stem.lower(): p for p in folder.iterdir()
                if p.suffix.lower() in PICTURES and not p.name.startswith(".")}
    for icon in themes.ICONS:
        path = folder / f"{icon.name}.icns"
        picture = pictures.get(icon.name.lower())
        if path.is_file():
            found += check_icon(icon.name, path.read_bytes())
        elif picture:
            found.append(Finding(ERROR if icon.required else WARNING, icon.name,
                                 f"{picture.name} is ignored: OpenCore only reads .icns files.",
                                 "Convert it to .icns"))
        elif icon.required:
            found.append(Finding(ERROR, icon.name, f"Required icon {icon.name} is missing; the "
                                                   "graphical picker will not load.", "Add it"))
    selector, default = _width(folder, "Selector"), _width(folder, "SetDefault")
    if selector and default and selector != default:
        found.append(Finding(ERROR, "SetDefault", f"SetDefault is {default} px wide and Selector is "
                             f"{selector} px; they must match.", "Match the Selector width"))

    if root is not None:
        boot = root.get("Misc", {}).get("Boot", {})
        if boot.get("PickerMode") != "External":
            found.append(Finding(WARNING, "", "config.plist: PickerMode is not External, so no theme "
                                              "is shown. Use Apply Theme."))
        drivers = root.get("UEFI", {}).get("Drivers", [])
        if not any(isinstance(d, dict) and d.get("Enabled") and d.get("Path", "").lower() == "opencanopy.efi"
                   for d in drivers):
            found.append(Finding(WARNING, "", "config.plist: the OpenCanopy.efi driver is not enabled."))
    if oc_dir is not None:
        for text in themes.missing_runtime(oc_dir):
            found.append(Finding(ERROR, "", f"Missing on the EFI: {text}"))
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    return sorted(found, key=lambda f: order[f.level])


def icns_from_image(image, name):
    icon = themes.ICON_BY_NAME[name]
    return themes.write_icns(themes.png_bytes(themes._fit(image, icon, 1)),
                             themes.png_bytes(themes._fit(image, icon, 2)))


def _salvage(data):
    """The best picture inside a broken file, as 2x artwork. None if nothing is readable."""
    offset = data.rfind(PNG)
    candidates = []
    while offset >= 0:
        image = QImage.fromData(data[offset:])
        if not image.isNull():
            candidates.append(image)
        offset = data.rfind(PNG, 0, offset)
    if candidates:
        double = max(candidates, key=lambda i: i.width() * i.height())
    else:
        double = QImage.fromData(data)          # a picture merely renamed to .icns
    if double.isNull():
        return None
    try:
        records = _records(data)
    except ValueError:
        return double
    if "ic13" not in records:                   # only 1x art: double it
        double = double.scaled(double.width() * 2, double.height() * 2,
                               Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    return double


def repair(folder, finding, donor=None):
    """New .icns bytes that resolve a finding, or None if there is nothing to build from."""
    folder, name = Path(folder), finding.name
    if not name:
        return None
    path = folder / f"{name}.icns"
    if finding.fix == "Match the Selector width":
        image = themes.icns_image(path.read_bytes())
        width = _width(folder, "Selector") * 2
        image = image.scaled(width, image.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        return icns_from_image(image, name)
    if path.is_file():
        image = _salvage(path.read_bytes())
        if image is not None:
            return icns_from_image(image, name)
    for picture in folder.iterdir():
        if picture.stem.lower() == name.lower() and picture.suffix.lower() in PICTURES:
            return themes.icns_from_file(picture, name)
    sources = [folder / "HardDrive.icns"] if name == "ExtHardDrive" else []
    if donor:
        sources.insert(0, Path(donor) / f"{name}.icns")
    for source in sources:
        if source.is_file() and not any(f.level == ERROR for f in check_icon(name, source.read_bytes())):
            return source.read_bytes()
    return None


# ---- converting loose pictures ----
ALIASES = {"mac": "Apple", "macos": "Apple", "osx": "Apple", "win": "Windows", "linux": "Other",
           "recovery": "AppleRecv", "timemachine": "AppleTM", "disk": "HardDrive", "hdd": "HardDrive",
           "drive": "HardDrive", "external": "ExtHardDrive", "uefishell": "Shell", "nvram": "ResetNVRAM",
           "reset": "ResetNVRAM", "wallpaper": "Background", "bg": "Background", "pointer": "Cursor",
           "shutdown": "ShutDown", "reboot": "Restart"}


def guess_slot(path):
    """The icon a file name suggests, or ''."""
    key = "".join(c for c in Path(path).stem.lower() if c.isalnum())
    for icon in themes.ICONS:
        if icon.name.lower() == key:
            return icon.name
    return ALIASES.get(key, "")
