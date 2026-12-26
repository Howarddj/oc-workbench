"""What OpenCore expects: help text, allowed values, bit flags, new-entry templates."""
import copy
import json
import plistlib
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("data")


@lru_cache(None)
def sample():
    with open(DATA / "Sample.plist", "rb") as f:
        return plistlib.load(f)


@lru_cache(None)
def docs():
    return json.loads((DATA / "docs.json").read_text(encoding="utf-8"))


def pattern(path):
    """Path with array indexes removed, e.g. ('Kernel','Add',3,'Arch') -> 'Kernel/Add/Arch'."""
    return "/".join(p for p in path if isinstance(p, str))


def help_for(path):
    """(entry, matched_pattern) for this key or its nearest documented parent."""
    parts = [p for p in path if isinstance(p, str)]
    while parts:
        key = "/".join(parts)
        if key in docs():
            return docs()[key], key
        parts.pop()
    return None, ""


ARCH = ["Any", "i386", "x86_64"]
ENUMS = {
    "Booter/Patch/Arch": ARCH,
    "Kernel/Add/Arch": ARCH,
    "Kernel/Block/Arch": ARCH,
    "Kernel/Force/Arch": ARCH,
    "Kernel/Patch/Arch": ARCH,
    "Kernel/Block/Strategy": ["Disable", "Exclude"],
    "Kernel/Scheme/KernelArch": ["Auto", "i386", "i386-user32", "x86_64"],
    "Kernel/Scheme/KernelCache": ["Auto", "Cacheless", "Mkext", "Prelinked"],
    "Misc/Boot/HibernateMode": ["None", "Auto", "RTC", "NVRAM"],
    "Misc/Boot/LauncherOption": ["Disabled", "Full", "Short", "System"],
    "Misc/Boot/PickerMode": ["Builtin", "External", "Apple"],
    "Misc/Security/DmgLoading": ["Disabled", "Signed", "Any"],
    "Misc/Security/Vault": ["Optional", "Basic", "Secure"],
    "Misc/Security/SecureBootModel": [
        "Default", "Disabled", "j137", "j680", "j132", "j174", "j140k", "j780", "j213",
        "j140a", "j152f", "j160", "j230k", "j214k", "j223", "j215", "j185", "j185f",
        "x86legacy"],
    "PlatformInfo/UpdateSMBIOSMode": ["TryOverwrite", "Create", "Overwrite", "Custom"],
    "PlatformInfo/Generic/SystemMemoryStatus": ["Auto", "Upgradable", "Soldered"],
    "UEFI/Input/KeySupportMode": ["Auto", "V1", "V2", "AMI"],
    "UEFI/Output/ConsoleMode": ["", "Max"],
    "UEFI/Output/GopPassThrough": ["Enabled", "Disabled", "Apple"],
    "UEFI/Output/InitialMode": ["Auto", "Text", "Graphics"],
    "UEFI/Output/Resolution": ["", "Max", "1920x1080", "2560x1440", "3840x2160"],
    "UEFI/Output/TextRenderer": [
        "BuiltinGraphics", "BuiltinText", "SystemGraphics", "SystemText", "SystemGeneric"],
    "UEFI/Audio/PlayChime": ["Auto", "Enabled", "Disabled"],
    "UEFI/AppleInput/AppleEvent": ["Auto", "Builtin", "OEM"],
}

_DEVICES = ["SATA", "SASEX", "SCSI", "NVMe", "ATAPI", "USB", "FireWire", "SD card", "PCI"]
FLAGS = {
    "Misc/Boot/PickerAttributes": {
        0x1: "Use volume icons", 0x2: "Use .disk_label files", 0x4: "Generic label images",
        0x8: "Hide themed icons", 0x10: "Mouse / trackpad control", 0x20: "Show debug display",
        0x40: "Minimal UI", 0x80: "Flavour icons", 0x100: "Reversed UI order",
        0x200: "Reduce motion"},
    "Misc/Security/ScanPolicy": {
        0x1: "File system lock", 0x2: "Device lock", 0x100: "Allow APFS", 0x200: "Allow HFS",
        0x400: "Allow ESP", 0x800: "Allow NTFS", 0x1000: "Allow Linux root",
        0x2000: "Allow Linux data", 0x4000: "Allow XBOOTLDR",
        **{1 << (16 + i): f"Allow {n}" for i, n in enumerate(_DEVICES)}},
    "Misc/Security/ExposeSensitiveData": {
        1: "Expose boot path", 2: "Expose version", 4: "Expose OEM info", 8: "Expose board ID"},
    "Misc/Debug/Target": {
        1: "Enable logging", 2: "Onscreen output", 4: "Data Hub", 8: "Serial port",
        0x10: "UEFI variable", 0x20: "Non-volatile UEFI variable", 0x40: "File on ESP"},
}

_TEMPLATE_OVERRIDES = {
    "Kernel/Add": {"BundlePath": "", "Comment": "", "Enabled": True, "ExecutablePath": "",
                   "MinKernel": "", "PlistPath": "Contents/Info.plist"},
    "ACPI/Add": {"Comment": "", "Enabled": True, "Path": ""},
    "UEFI/Drivers": {"Comment": "", "Enabled": True, "Path": ""},
    "Misc/Tools": {"Comment": "", "Enabled": True, "Flavour": "Auto", "Name": "", "Path": ""},
    "Misc/Entries": {"Comment": "", "Enabled": True, "Name": "", "Path": ""},
}


def template_for(path):
    """A blank entry suitable for the array at path, or None."""
    key = pattern(path)
    node = sample()
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    if not isinstance(node, list) or not node or not isinstance(node[0], dict):
        return None
    entry = copy.deepcopy(node[0])
    for name, value in entry.items():
        if isinstance(value, bool):
            entry[name] = False
        elif name in ("Arch", "Strategy", "Flavour", "Type"):
            continue
        elif isinstance(value, (str, bytes)):
            entry[name] = type(value)()
        elif isinstance(value, int):
            entry[name] = 0
    entry.update(_TEMPLATE_OVERRIDES.get(key, {}))
    return entry


def missing_keys(root):
    """Paths present in Sample.plist's structure but absent from root (arrays checked per item)."""
    found = []

    def walk(reference, node, path):
        for key, ref in reference.items():
            if key.startswith("#"):
                continue
            here = path + (key,)
            if key not in node:
                found.append(here)
                continue
            child = node[key]
            # Free-form maps: their contents are user data, not schema.
            if pattern(here) in ("DeviceProperties/Add", "DeviceProperties/Delete", "NVRAM/Add",
                                 "NVRAM/Delete", "NVRAM/LegacySchema"):
                continue
            if isinstance(ref, dict) and isinstance(child, dict):
                walk(ref, child, here)
            elif isinstance(ref, list) and isinstance(child, list) and ref and isinstance(ref[0], dict):
                for i, item in enumerate(child):
                    if isinstance(item, dict):
                        walk(ref[0], item, here + (i,))

    walk(sample(), root, ())
    return found


def default_for(path):
    """A neutral value of the right type for a missing key."""
    node = sample()
    for part in path:
        node = node[0] if isinstance(part, int) else node[part]
    if isinstance(node, dict):
        return {k: default_for(path + (k,)) for k in node if not k.startswith("#")} \
            if pattern(path) not in ("DeviceProperties/Add", "NVRAM/Add") else {}
    if isinstance(node, list):
        return []
    if pattern(path) in ENUMS or isinstance(node, (bool, int)):
        return copy.deepcopy(node)
    return type(node)()
