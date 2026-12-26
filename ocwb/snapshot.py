"""Sync config entries with the files actually present in the OC folder."""
import copy
import plistlib
from pathlib import Path

from . import schema


def _child(folder, name):
    """Case-insensitive child lookup (the ESP is FAT)."""
    if folder is None or not folder.is_dir():
        return None
    for item in folder.iterdir():
        if item.name.lower() == name.lower():
            return item
    return None


def _files(folder, suffix):
    if folder is None:
        return []
    return sorted((p.relative_to(folder).as_posix() for p in folder.rglob("*")
                   if p.suffix.lower() == suffix and not any(x.startswith(".") for x in p.parts[len(folder.parts):])
                   and p.is_file()), key=str.lower)


def _kext_info(kext):
    contents = _child(kext, "Contents")
    plist = _child(contents, "Info.plist") or _child(kext, "Info.plist")
    if plist is None:
        return None
    try:
        with open(plist, "rb") as f:
            info = plistlib.load(f)
    except Exception:
        return None
    executable = ""
    name = info.get("CFBundleExecutable")
    macos = _child(contents, "MacOS")
    found = _child(macos, name) if name else None
    if found is not None:
        executable = found.relative_to(kext).as_posix()
    return {"id": info.get("CFBundleIdentifier", ""),
            "needs": set(info.get("OSBundleLibraries", {})),
            "plist": plist.relative_to(kext).as_posix(),
            "exe": executable}


def _kexts(folder):
    if folder is None:
        return {}
    found = {}
    for path in sorted(folder.rglob("*"), key=lambda p: (len(p.parts), str(p).lower())):
        rel = path.relative_to(folder)
        if path.suffix.lower() == ".kext" and path.is_dir() and not any(x.startswith(".") for x in rel.parts):
            info = _kext_info(path)
            if info:
                found[rel.as_posix()] = info
    return found


def _ordered(entries, kexts):
    """Stable sort that puts each kext after the kexts it depends on."""
    info = [kexts.get(e.get("BundlePath", "")) or {"id": "", "needs": set()} for e in entries]
    owners = {}
    for i, item in enumerate(info):
        if item["id"]:
            owners.setdefault(item["id"], i)
    done, order = set(), []

    def visit(i, stack):
        if i in done or i in stack:
            return
        for need in sorted(info[i]["needs"]):
            if need in owners:
                visit(owners[need], stack | {i})
        done.add(i)
        order.append(entries[i])

    for i in range(len(entries)):
        visit(i, set())
    return order


def snapshot(root, oc_dir):
    """Return (new_root, list_of_change_descriptions). root is not modified."""
    oc_dir = Path(oc_dir)
    new = copy.deepcopy(root)
    changes = []
    kexts = _kexts(_child(oc_dir, "Kexts"))
    jobs = (
        (("ACPI", "Add"), "Path", _files(_child(oc_dir, "ACPI"), ".aml")),
        (("Kernel", "Add"), "BundlePath", list(kexts)),
        (("UEFI", "Drivers"), "Path", _files(_child(oc_dir, "Drivers"), ".efi")),
        (("Misc", "Tools"), "Path", _files(_child(oc_dir, "Tools"), ".efi")),
    )
    for (section, name), field, present in jobs:
        entries = new.setdefault(section, {}).setdefault(name, [])
        lookup = {p.lower(): p for p in present}
        kept, seen = [], set()
        for entry in entries:
            path = entry.get(field, "") if isinstance(entry, dict) else ""
            if path.lower() in lookup:
                seen.add(path.lower())
                if entry[field] != lookup[path.lower()]:
                    changes.append(f"Fix letter case: {path} → {lookup[path.lower()]}")
                    entry[field] = lookup[path.lower()]
                kept.append(entry)
            else:
                changes.append(f"Remove {section} → {name}: {path or '(no path)'} (file not found)")
        for path in present:
            if path.lower() in seen:
                continue
            entry = schema.template_for((section, name))
            entry[field] = path
            entry["Enabled"] = True
            if name == "Kernel" or field == "BundlePath":
                entry["ExecutablePath"] = kexts[path]["exe"]
                entry["PlistPath"] = kexts[path]["plist"]
                entry["Arch"] = "Any"
            elif section == "Misc":
                entry["Name"] = Path(path).stem
                entry["Flavour"] = "Auto"
                entry["Auxiliary"] = True
            elif section == "UEFI":
                entry["LoadEarly"] = False
            kept.append(entry)
            changes.append(f"Add {section} → {name}: {path}")
        if field == "BundlePath":
            ordered = _ordered(kept, kexts)
            if [id(e) for e in ordered] != [id(e) for e in kept]:
                changes.append("Reorder kexts so dependencies load first")
            kept = ordered
        entries[:] = kept
    return new, changes
