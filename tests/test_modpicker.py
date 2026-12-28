import os
import urllib.error

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ocwb import modpicker, plistio, schema, updater, workspace  # noqa: E402

MODDED = b"x" * 64 + modpicker.MARK


def make(tmp_path, monkeypatch, canopy=b"stock"):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(updater, "EFIVARS", tmp_path / "none")
    oc = tmp_path / "esp" / "EFI" / "OC"
    (oc / "Drivers").mkdir(parents=True)
    (oc / "config.plist").write_bytes(plistio.dumps(schema.sample()))
    (oc / "OpenCore.efi").write_bytes(bytes(64) + b"core")
    (oc / "Drivers" / "OpenCanopy.efi").write_bytes(canopy)
    package = tmp_path / "package"
    new = package / "X64" / "EFI" / "OC"
    (new / "Drivers").mkdir(parents=True)
    (new / "OpenCore.efi").write_bytes(bytes(64) + b"core")
    (new / "Drivers" / "OpenCanopy.efi").write_bytes(b"stock")
    (package / "Docs").mkdir()
    (package / "Docs" / "Sample.plist").write_bytes(plistio.dumps(schema.sample()))
    mod = tmp_path / "OpenCanopy.efi"
    mod.write_bytes(MODDED)
    monkeypatch.setattr(modpicker, "official_package", lambda *a: (package, "1.0.8", False))
    monkeypatch.setattr(modpicker, "download", lambda *a: mod)
    return oc, workspace.Workspace(oc), package, mod


def test_switch_both_ways_and_roll_back(tmp_path, monkeypatch):
    oc, ws, *_ = make(tmp_path, monkeypatch)
    efi = oc / "Drivers" / "OpenCanopy.efi"
    assert modpicker.installed(oc) == modpicker.STANDARD
    updater.apply(modpicker.switch_plan(ws, modpicker.MODDED, tmp_path / "w"), ws)
    assert efi.read_bytes() == MODDED and modpicker.installed(oc) == modpicker.MODDED
    edited = plistio.dumps(dict(schema.sample(), Extra="later edit"))
    (oc / "config.plist").write_bytes(edited)
    updater.roll_back(ws)
    assert efi.read_bytes() == b"stock"
    assert (oc / "config.plist").read_bytes() == edited
    efi.write_bytes(MODDED)
    updater.apply(modpicker.switch_plan(ws, modpicker.STANDARD, tmp_path / "w"), ws)
    assert efi.read_bytes() == b"stock"


def test_update_keeps_the_modded_picker(tmp_path, monkeypatch):
    oc, ws, package, mod = make(tmp_path, monkeypatch, MODDED)
    assert not updater.make_plan(package, ws, "1.0.8", mod).files
    assert [r for r, *_ in updater.make_plan(package, ws, "1.0.8").files] == ["OC/Drivers/OpenCanopy.efi"]


def test_missing_build_and_bad_releases(tmp_path, monkeypatch):
    def gone(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
    monkeypatch.setattr(updater, "_open", gone)
    with pytest.raises(ValueError, match="no modded picker for OpenCore 9.9.9"):
        modpicker.download("9.9.9", False, tmp_path)
    asset = {"name": "OpenCanopy-1.0.8-RELEASE.efi", "digest": "sha256:ab", "size": 1,
             "browser_download_url": "https://github.com/Howarddj/OpenCorePkg/releases/download/x/y"}
    assert modpicker.parse_release({"assets": [asset]}, "1.0.8").sha256 == "ab"
    for bad in ({"digest": ""}, {"browser_download_url": "https://example.com/y"}, {"name": "other.efi"}):
        with pytest.raises(ValueError):
            modpicker.parse_release({"assets": [dict(asset, **bad)]}, "1.0.8")
