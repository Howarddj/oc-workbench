"""The tools on this EFI: files in OC/Tools and their Misc > Tools entries."""
import copy
from dataclasses import dataclass
from pathlib import Path

ABOUT = {
    "openshell.efi": "Command line before any OS loads. Keep it: it is how you rescue a broken boot.",
    "shell.efi": "Command line before any OS loads. Keep it: it is how you rescue a broken boot.",
    "resetsystem.efi": "Restart, shut down or open the firmware settings from the picker.",
    "controlmsre2.efi": "Checks or unlocks CFG Lock. Intel only.",
    "csrutil.efi": "Changes macOS SIP settings.",
    "keytester.efi": "For when keys do not work in the picker.",
    "rtcrw.efi": "Reads and writes CMOS memory and the clock.",
    "mmapdump.efi": "Diagnostic: shows the memory map.",
    "listpartitions.efi": "Diagnostic: lists partitions.",
    "tpminfo.efi": "Diagnostic: shows TPM support.",
    "cleannvram.efi": "Old NVRAM reset tool; the ResetNvramEntry driver does this now.",
    "bootkicker.efi": "Apple's boot picker, on real Macs only.",
    "chiptune.efi": "Developer test for sound.",
    "fonttester.efi": "Developer test for console fonts.",
    "gopstop.efi": "Developer test for graphics.",
    "opencontrol.efi": "Unlocks NVRAM protection for other tools.",
    "partmgr.efi": "Your Partition Manager.",
    "bootmgr.efi": "Your Boot Option Manager.",
    "l5prgbsetup.efi": "Your Keyboard RGB setup screen.",
}


@dataclass
class ToolRow:
    path: str           # relative to OC/Tools, with "/"
    name: str
    enabled: bool       # False when disabled or not in config.plist
    listed: bool        # has a Misc > Tools entry
    present: bool       # the file exists
    size: int = 0

    @property
    def state(self):
        if not self.present:
            return "File missing"
        if not self.listed:
            return "Not in config.plist"
        return "Enabled" if self.enabled else "Disabled"

    @property
    def about(self):
        return ABOUT.get(self.path.rsplit("/", 1)[-1].lower(), "")


def _key(path):
    return str(path).replace("\\", "/").lower()


def _entries(root):
    entries = root.get("Misc", {}).get("Tools", [])
    return [e for e in entries if isinstance(e, dict) and e.get("Path")]


def list_tools(root, oc_dir):
    base = Path(oc_dir) / "Tools"
    files = {}
    if base.is_dir():
        for path in base.rglob("*"):
            relative = path.relative_to(base)
            if path.suffix.lower() == ".efi" and path.is_file() and not any(p.startswith(".") for p in relative.parts):
                files[_key(relative.as_posix())] = (relative.as_posix(), path.stat().st_size)
    rows = {}
    for entry in _entries(root):
        key = _key(entry["Path"])
        path, size = files.get(key, (entry["Path"].replace("\\", "/"), 0))
        row = rows.get(key)
        if row:                 # the same file listed twice: enabled if any entry is
            row.enabled = row.enabled or bool(entry.get("Enabled"))
            continue
        rows[key] = ToolRow(path, entry.get("Name") or Path(path).stem, bool(entry.get("Enabled")), True,
                            key in files, size)
    for key, (path, size) in files.items():
        rows.setdefault(key, ToolRow(path, Path(path).stem, False, False, True, size))
    return sorted(rows.values(), key=lambda r: r.name.lower())


def set_enabled(root, paths, enabled):
    """A new config with these tools switched on or off. Enabling an unlisted file adds its entry."""
    result = copy.deepcopy(root)
    wanted = {_key(p): p for p in paths}
    seen = set()
    for entry in _entries(result):
        if _key(entry["Path"]) in wanted:
            entry["Enabled"] = enabled
            seen.add(_key(entry["Path"]))
    if enabled:
        entries = result.setdefault("Misc", {}).setdefault("Tools", [])
        for key, path in wanted.items():
            if key not in seen:
                name = Path(path).stem
                entries.append({"Arguments": "", "Auxiliary": True, "Comment": name, "Enabled": True,
                                "Flavour": "Auto", "FullNvramAccess": False, "Name": name, "Path": path,
                                "RealPath": False, "TextMode": False})
    return result


def delete(root, oc_dir, paths):
    """(new config without these entries, files to delete relative to OC)."""
    result = copy.deepcopy(root)
    wanted = {_key(p) for p in paths}
    tools = result.get("Misc", {}).get("Tools")
    if tools:
        tools[:] = [e for e in tools if not (isinstance(e, dict) and _key(e.get("Path", "")) in wanted)]
    files = [f"Tools/{p}" for p in paths if (Path(oc_dir) / "Tools" / p).is_file()]
    return result, files
