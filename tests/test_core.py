import copy
import hashlib
import io
import os
import plistlib
import subprocess
import zipfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage  # noqa: E402

from ocwb import checker, plistio, schema, snapshot, system, themes, updater, workspace  # noqa: E402
from ocwb.document import Document  # noqa: E402
import sys

needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")



def sample():
    return copy.deepcopy(schema.sample())


def test_roundtrip_keeps_values_order_and_bytes():
    raw = (schema.DATA / "Sample.plist").read_bytes()
    root = plistio.loads(raw)
    again = plistio.loads(plistio.dumps(root))
    assert again == root
    assert list(again["Misc"]["Boot"]) == list(root["Misc"]["Boot"])
    assert plistio.dumps(again) == plistio.dumps(root)
    assert plistlib.loads(plistio.dumps({"a": -1, "b": 2**64 - 1, "c": 1.5, "d": "<&>\r"}))["d"] == "<&>\r"


def test_bad_text_rejected():
    with pytest.raises(ValueError):
        plistio.dumps({"a": "\x00"})


def test_document_edit_undo():
    doc = Document(sample())
    path = ("Misc", "Boot", "Timeout")
    doc.set(path, 9)
    assert doc.dirty
    doc.undo()
    assert not doc.dirty and doc.get(path) != 9
    order = list(doc.get(("Misc", "Boot")))
    doc.rename(("Misc", "Boot", order[0]), "Renamed")
    assert list(doc.get(("Misc", "Boot")))[0] == "Renamed"
    added = doc.add(("Kernel", "Add"), None, schema.template_for(("Kernel", "Add")))
    doc.duplicate(added)
    doc.move(added, -1)
    doc.delete(added)
    while doc.undo():
        pass
    assert not doc.dirty
    # bool and int compare equal in Python but are different plist types
    doc.set(("Misc", "Boot", "Timeout"), 1)
    doc.set(("Misc", "Boot", "Timeout"), True)
    assert doc.get(("Misc", "Boot", "Timeout")) is True


def test_missing_keys():
    root = sample()
    assert schema.missing_keys(root) == []
    del root["Misc"]["Boot"]["Timeout"]
    del root["Kernel"]["Add"][0]["Arch"]
    assert schema.missing_keys(root) == [("Kernel", "Add", 0, "Arch"), ("Misc", "Boot", "Timeout")]


def test_snapshot(tmp_path):
    oc = tmp_path / "OC"
    def kext(name, identifier, needs=()):
        base = oc / "Kexts" / name / "Contents"
        (base / "MacOS").mkdir(parents=True)
        stem = name.split("/")[-1][:-5]
        (base / "MacOS" / stem).write_bytes(b"x")
        (base / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": identifier, "CFBundleExecutable": stem,
            "OSBundleLibraries": {n: "1" for n in needs}}))
    kext("AAA.kext", "plugin", ["lilu"])
    kext("Lilu.kext", "lilu")
    (oc / "Drivers").mkdir()
    (oc / "Drivers" / "OpenRuntime.efi").write_bytes(b"x")
    root = sample()
    new, changes = snapshot.snapshot(root, oc)
    assert [k["BundlePath"] for k in new["Kernel"]["Add"]] == ["Lilu.kext", "AAA.kext"]
    assert new["Kernel"]["Add"][1]["ExecutablePath"] == "Contents/MacOS/AAA"
    assert [d["Path"] for d in new["UEFI"]["Drivers"]] == ["OpenRuntime.efi"]
    assert new["ACPI"]["Add"] == [] and changes
    assert root == sample()
    assert snapshot.snapshot(new, oc)[1] == []


def png(path, w, h):
    image = QImage(w, h, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(path))


def test_icons_get_required_sizes(tmp_path):
    png(tmp_path / "in.png", 600, 300)
    for name in ("Apple", "Selector", "Cursor", "Left", "Selected"):
        (tmp_path / f"{name}.icns").write_bytes(themes.icns_from_file(tmp_path / "in.png", name))
    problems = themes.check_theme(tmp_path)
    assert all(p.startswith("Missing required") for p in problems), problems


def test_theme_apply_and_colour():
    root = sample()
    themes.apply_to_config(root, "Acidanthera\\Syrah")
    assert root["Misc"]["Boot"]["PickerMode"] == "External"
    assert [d for d in root["UEFI"]["Drivers"] if d["Path"] == "OpenCanopy.efi"][0]["Enabled"]
    assert themes.apply_to_config(root, "Acidanthera\\Syrah") == []
    themes.set_background_color(root, (1, 2, 3))
    assert themes.background_color(root) == (1, 2, 3)
    assert root["NVRAM"]["Add"][themes.BG_GUID][themes.BG_NAME] == bytes((3, 2, 1, 0))


def test_unsafe_zip_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "bad.zip", "w") as zf:
        zf.writestr("../x.icns", "x")
    with pytest.raises(ValueError):
        themes.safe_extract(tmp_path / "bad.zip", tmp_path / "out")


def test_workspace_save_and_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    oc = tmp_path / "esp" / "EFI" / "OC"
    oc.mkdir(parents=True)
    (oc / "config.plist").write_bytes(plistio.dumps(sample()))
    ws = workspace.Workspace(tmp_path / "esp")
    assert ws.oc_dir == oc and not ws.privileged
    backup = ws.save_config(plistio.dumps({"a": 1}))
    assert plistlib.loads(backup.read_bytes())["Misc"]
    assert plistlib.loads(ws.read_config()) == {"a": 1}
    ws.put_file("Resources/Image/A/B/x.icns", b"1")
    assert ws.remove("Resources/Image/A/B").is_dir()
    assert not (oc / "Resources/Image/A/B").exists()
    assert not list(oc.glob(".ocwb*"))


@needs_sh
def test_privileged_scripts(tmp_path, monkeypatch):
    """Run the exact root shell scripts, without root, through the same code path."""
    import subprocess

    from ocwb import system

    def fake_root(script, *args):
        subprocess.run(["/bin/sh", "-c", "set -e\n" + script, "ocwb", *map(str, args)], check=True)

    real_find = workspace.find_config
    calls = []

    def first_call_denied(path):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError
        return real_find(path)

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(system, "run_root", fake_root)
    monkeypatch.setattr(workspace, "find_config", first_call_denied)
    oc = tmp_path / "my esp; $(x)" / "EFI" / "OC"
    oc.mkdir(parents=True)
    (oc / "config.plist").write_bytes(plistio.dumps(sample()))
    (oc.parent / "BOOT").mkdir()
    (oc.parent / "BOOT" / "BOOTx64.efi").write_bytes(b"loader")
    ws = workspace.Workspace(oc.parent.parent)
    assert (ws.oc_dir.parent / "BOOT" / "BOOTx64.efi").read_bytes() == b"loader"
    assert ws.privileged and ws.real_dir == oc
    ws.save_config(plistio.dumps({"a": 2}))
    assert plistlib.loads((oc / "config.plist").read_bytes()) == {"a": 2}
    assert plistlib.loads(ws.read_config()) == {"a": 2}
    source = tmp_path / "theme"
    source.mkdir()
    (source / "Apple.icns").write_bytes(b"1")
    ws.put_tree(source, "Resources/Image/A/B")
    assert (oc / "Resources/Image/A/B/Apple.icns").is_file()
    assert (ws.oc_dir / "Resources/Image/A/B/Apple.icns").is_file()
    ws.remove("Resources/Image/A/B")
    assert not (oc / "Resources/Image/A/B").exists()
    assert not (ws.oc_dir / "Resources/Image/A/B").exists()


def test_picker_behaviour(tmp_path):
    from PySide6.QtGui import QGuiApplication

    from ocwb import picker
    QGuiApplication.instance() or QGuiApplication([])
    png(tmp_path / "in.png", 256, 256)
    for icon in themes.ICONS:
        if icon.name != "Background":
            (tmp_path / f"{icon.name}.icns").write_bytes(
                themes.icns_from_file(tmp_path / "in.png", icon.name))
    root = sample()
    root["Misc"]["Boot"]["HideAuxiliary"] = True
    view = picker.Picker(tmp_path, None, root, 1280, 720)
    assert view.missing_required() == []
    shown = len(view.entries)
    view.show_auxiliary()
    assert len(view.entries) > shown
    view.render()
    view.select(99)
    assert view.selected == len(view.entries) - 1
    view.select(0)
    assert view.render().width() == 1280
    rect = next(r for r, a in view.hits if a == 1)
    view.click(rect.center().x(), rect.center().y())
    assert view.selected == 1
    assert picker.read_label(b"\x01\x00\x02\x00\x01\xd6\x00", QColor("white")).width() == 2
    assert picker.read_label(b"junk", QColor("white")) is None


def test_theme_draft_writes_nothing_until_asked(tmp_path):
    from PySide6.QtGui import QColor, QImage

    from ocwb import draft

    picture = QImage(400, 400, QImage.Format.Format_ARGB32)
    picture.fill(QColor("red"))
    picture.save(str(tmp_path / "in.png"))
    source = tmp_path / "theme"
    source.mkdir()
    icon = themes.icns_from_file(tmp_path / "in.png", "HardDrive")
    (source / "HardDrive.icns").write_bytes(icon)

    work = draft.ThemeDraft(source, "A\\B")
    assert not work.dirty
    blue = draft.adjusted(icon, QColor("blue"), tint_strength=100)
    assert themes.icns_image(blue).pixelColor(10, 10) == QColor("blue")
    assert themes.icns_image(draft.adjusted(icon, opacity=50)).pixelColor(10, 10).alpha() in (127, 128)
    work.set_many({"HardDrive": blue, "Apple": icon})
    assert work.changes()[0].keys() == {"HardDrive.icns", "Apple.icns"}
    assert (source / "HardDrive.icns").read_bytes() == icon and not (source / "Apple.icns").exists()
    assert work.undo() and not work.dirty
    work.set("HardDrive", None)
    assert work.changes() == ({}, ["HardDrive.icns"])
    work.revert("HardDrive")
    assert not work.dirty

    background = draft.screen_background(tmp_path / "in.png", 1280, 720, 1)
    image = themes.icns_image(background, scale=1)
    assert (image.width(), image.height()) == (1280, 720)


def test_vm_disks_change_only_the_copy(tmp_path):
    from ocwb import vm

    oc = tmp_path / "EFI" / "OC"
    (oc / "Resources" / "Audio").mkdir(parents=True)
    (oc / "Resources" / "Audio" / "a.wav").write_bytes(b"x")
    (oc / "OpenCore.efi").write_bytes(b"core")
    root = sample()
    root["Misc"]["Security"]["Vault"] = "Secure"
    original = plistio.dumps(root)
    (oc / "config.plist").write_bytes(original)

    with pytest.raises(FileNotFoundError, match="BOOTx64"):
        vm.build_disks(tmp_path / "work0", oc, root)
    (tmp_path / "EFI" / "BOOT").mkdir()
    (tmp_path / "EFI" / "BOOT" / "BOOTx64.efi").write_bytes(b"loader")
    draft_dir = tmp_path / "draft"
    draft_dir.mkdir()
    (draft_dir / "Apple.icns").write_bytes(b"new")

    work = tmp_path / "work"
    notes = vm.build_disks(work, oc, root, ("A\\B", draft_dir), (1280, 720))
    copy = work / "esp" / "EFI" / "OC"
    tested = plistlib.loads((copy / "config.plist").read_bytes())
    assert tested["Misc"]["Security"]["Vault"] == "Optional"
    assert tested["UEFI"]["Output"]["Resolution"] == "1280x720"
    assert (copy / "Resources" / "Image" / "A" / "B" / "Apple.icns").read_bytes() == b"new"
    assert not (copy / "Resources" / "Audio").exists()
    assert (work / "win" / "EFI" / "Microsoft" / "Boot" / "bootmgfw.efi").is_file()
    assert any("Vault" in n for n in notes)
    assert (oc / "config.plist").read_bytes() == original
    assert root["Misc"]["Security"]["Vault"] == "Secure"
    assert not (oc / "Resources" / "Image").exists()


def _picture(w, h):
    image = QImage(w, h, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    return image


def test_checker_finds_and_repairs(tmp_path):
    for name in ("Selector", "HardDrive"):
        (tmp_path / f"{name}.icns").write_bytes(checker.icns_from_image(_picture(300, 300), name))
    big = themes.png_bytes(_picture(300, 200))
    (tmp_path / "Apple.icns").write_bytes(big)                                 # renamed picture
    (tmp_path / "Tool.icns").write_bytes(themes.write_icns(big, big))          # wrong size
    (tmp_path / "Windows.icns").write_bytes(themes.write_icns(big, big)[:-9])  # cut short
    _picture(64, 64).save(str(tmp_path / "Shell.png"))                         # not converted
    wide = themes.png_bytes(_picture(50, 50))
    (tmp_path / "SetDefault.icns").write_bytes(themes.write_icns(wide, wide))
    found = {f.name: f for f in checker.check(tmp_path)}
    assert {"Apple", "Tool", "Windows", "Shell", "SetDefault"} <= found.keys()
    assert found["Apple"].level == "warning" and found["SetDefault"].level == "error"
    for _ in range(3):
        for finding in checker.check(tmp_path):
            data = checker.repair(tmp_path, finding)
            if data:
                (tmp_path / f"{finding.name}.icns").write_bytes(data)
    left = {f.name for f in checker.check(tmp_path)}
    assert not left & {"Apple", "Tool", "Windows", "Shell", "SetDefault"}


def test_slot_guessing():
    assert checker.guess_slot("x/macOS.png") == "Apple"
    assert checker.guess_slot("reset-nvram.jpg") == "ResetNVRAM"
    assert checker.guess_slot("holiday.jpg") == ""


def _pe(tag):
    head = bytearray(256)
    head[:2], head[0x3C], head[0x80:0x86] = b"MZ", 0x80, b"PE\0\0\x64\x86"
    return bytes(head) + tag


def _release_info(**changes):
    asset = {"name": "OpenCore-9.9.9-RELEASE.zip", "size": 5, "digest": "sha256:ab",
             "browser_download_url": "https://github.com/acidanthera/OpenCorePkg/releases/download/9.9.9/x.zip"}
    asset.update(changes)
    return {"tag_name": "9.9.9", "assets": [asset]}


def test_release_must_be_verifiable():
    assert updater.parse_release(_release_info()).sha256 == "ab"
    for bad in ({"digest": None}, {"browser_download_url": "https://example.com/x.zip"}, {"name": "other"}):
        with pytest.raises(ValueError):
            updater.parse_release(_release_info(**bad))


def test_unsafe_release_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "bad.zip", "w") as z:
        z.writestr("../x", "x")
    with pytest.raises(ValueError, match="unsafe"):
        updater.unpack(tmp_path / "bad.zip", tmp_path / "out")


def test_migrate_keeps_the_users_values():
    root = sample()
    root["Misc"]["Boot"]["Timeout"] = 42
    root["DeviceProperties"]["Add"] = {"PciRoot(0x0)": {"mine": b"\x01"}}
    root["NVRAM"]["Add"] = {"some-guid": {"boot-args": "-v"}}
    root["PlatformInfo"]["Custom"] = {"Keep": True}
    root["UEFI"]["Output"]["Gone"] = 1
    del root["UEFI"]["Output"]["UIScale"]
    new, added, removed = updater.migrate(root, sample())
    assert added == ["UEFI/Output/UIScale"] and removed == ["UEFI/Output/Gone"]
    assert new["Misc"]["Boot"]["Timeout"] == 42
    for section in ("DeviceProperties", "NVRAM", "PlatformInfo"):
        assert new[section] == root[section]
    assert "Gone" in root["UEFI"]["Output"]            # the input is not changed


def test_update_apply_and_roll_back(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    oc = tmp_path / "esp" / "EFI" / "OC"
    old = {"BOOT/BOOTx64.efi": _pe(b"BS: Failed to old"), "OC/OpenCore.efi": _pe(b"old"),
           "OC/Drivers/OpenRuntime.efi": _pe(b"old"), "OC/Drivers/HfsPlus.efi": _pe(b"mine"),
           "OC/ACPI/SSDT.aml": b"aml", "OC/Resources/Image/a.icns": b"icon"}
    for name, data in old.items():
        path = oc.parent / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (oc / "config.plist").write_bytes(plistio.dumps(sample()))
    package = tmp_path / "package"
    for name, data in {"X64/EFI/BOOT/BOOTx64.efi": _pe(b"BS: Failed to new"),
                       "X64/EFI/OC/OpenCore.efi": _pe(b"new"),
                       "X64/EFI/OC/Drivers/OpenRuntime.efi": _pe(b"new")}.items():
        (package / name).parent.mkdir(parents=True, exist_ok=True)
        (package / name).write_bytes(data)
    (package / "Docs").mkdir()
    (package / "Docs" / "Sample.plist").write_bytes(plistio.dumps(sample()))

    def files():
        return {p.relative_to(oc.parent).as_posix(): p.read_bytes() for p in oc.parent.rglob("*") if p.is_file()}

    before = files()
    ws = workspace.Workspace(oc)
    plan = updater.make_plan(package, ws, "9.9.9")
    assert [r for r, *_ in plan.files] == ["OC/OpenCore.efi", "BOOT/BOOTx64.efi", "OC/Drivers/OpenRuntime.efi"]
    assert files() == before                                          # planning writes nothing
    updater.apply(plan, ws)
    after = files()
    assert {k for k in after if after[k] != before[k]} == {r for r, *_ in plan.files}
    assert updater.installed_version(oc)[0] == "9.9.9"
    updater.roll_back(ws)
    assert files() == before
    with pytest.raises(ValueError, match="no update"):
        updater.roll_back(ws)
    (oc / "config.plist").write_bytes(before["OC/config.plist"] + b"\n")
    with pytest.raises(ValueError, match="changed"):
        updater.apply(plan, ws)


@needs_sh
def test_install_tree_as_root(tmp_path, monkeypatch):
    oc = tmp_path / "esp" / "EFI" / "OC"
    oc.mkdir(parents=True)
    (oc / "config.plist").write_bytes(b"old")
    tree = tmp_path / "tree"
    (tree / "OC").mkdir(parents=True)
    (tree / "BOOT").mkdir()
    (tree / "OC" / "OpenCore.efi").write_bytes(b"core")
    (tree / "BOOT" / "BOOTx64.efi").write_bytes(b"boot")
    calls = []

    def as_root(script, *args):
        calls.append(script)
        subprocess.run(["/bin/sh", "-euc", script, "sh", *map(str, args)], check=True)

    ws = workspace.Workspace(oc)
    monkeypatch.setattr(system, "run_root", as_root)
    monkeypatch.setattr(ws, "_needs_root", lambda: True)
    ws.install_tree(tree)
    assert len(calls) == 1
    assert (oc / "OpenCore.efi").read_bytes() == b"core"
    assert (oc.parent / "BOOT" / "BOOTx64.efi").read_bytes() == b"boot"


def test_download_is_checked(tmp_path, monkeypatch):
    data = b"release"
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(data))
    good = updater.Release("9.9.9", "u", hashlib.sha256(data).hexdigest(), len(data))
    assert updater.download(good, tmp_path).read_bytes() == data
    with pytest.raises(ValueError, match="checksum"):
        updater.download(updater.Release("9.9.8", "u", "0" * 64, len(data)), tmp_path)
    assert not (tmp_path / "OpenCore-9.9.8.zip").exists()
