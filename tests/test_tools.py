import hashlib
import io
import os
import plistlib
import subprocess
import tarfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ocwb import appupdate, plistio, schema, system, updater, workspace  # noqa: E402
from ocwb.efi import custom, installed  # noqa: E402
import sys

needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")



def make_efi(tmp_path):
    oc = tmp_path / "esp" / "EFI" / "OC"
    (oc / "Tools").mkdir(parents=True)
    (oc / "Drivers").mkdir()
    root = schema.sample()
    root["Misc"]["Tools"] = installed.set_enabled({"Misc": {"Tools": []}}, ["OpenShell.efi", "Gone.efi"],
                                                  True)["Misc"]["Tools"]
    (oc / "config.plist").write_bytes(plistio.dumps(root))
    (oc / "OpenCore.efi").write_bytes(b"core")
    (oc / "Tools" / "OpenShell.efi").write_bytes(b"shell")
    (oc / "Tools" / "Extra.efi").write_bytes(b"extra")
    return oc, root


def test_installed_tools(tmp_path):
    oc, root = make_efi(tmp_path)
    rows = {r.path: r for r in installed.list_tools(root, oc)}
    assert rows["OpenShell.efi"].state == "Enabled"
    assert rows["Extra.efi"].state == "Not in config.plist"
    assert rows["Gone.efi"].state == "File missing"
    off = installed.set_enabled(root, ["openshell.efi"], False)
    assert off["Misc"]["Tools"][0]["Enabled"] is False and root["Misc"]["Tools"][0]["Enabled"] is True
    added = installed.set_enabled(root, ["Extra.efi"], True)["Misc"]["Tools"][-1]
    assert added["Path"] == "Extra.efi"
    assert set(added) == set(schema.sample()["Misc"]["Tools"][0])
    new, files = installed.delete(root, oc, ["OpenShell.efi", "Gone.efi"])
    assert new["Misc"]["Tools"] == [] and files == ["Tools/OpenShell.efi"]


@needs_sh
@pytest.mark.parametrize("as_root", [False, True])
def test_apply_changes(tmp_path, monkeypatch, as_root):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    oc, _ = make_efi(tmp_path)
    ws = workspace.Workspace(oc)
    calls = []
    if as_root:
        def run_root(script, *args):
            calls.append(script)
            subprocess.run(["/bin/sh", "-euc", script, "sh", *map(str, args)], check=True)
        monkeypatch.setattr(system, "run_root", run_root)
        monkeypatch.setattr(ws, "_needs_root", lambda: True)
    source = tmp_path / "new"
    (source / "Tools").mkdir(parents=True)
    (source / "Tools" / "My Tool.efi").write_bytes(b"mine")
    kept = ws.apply_changes(source, ["Tools/My Tool.efi"], ["Tools/Extra.efi"])
    assert (oc / "Tools" / "My Tool.efi").read_bytes() == b"mine"
    assert not (oc / "Tools" / "Extra.efi").exists()
    assert (kept / "Tools" / "Extra.efi").read_bytes() == b"extra"
    assert len(calls) == int(as_root)
    with pytest.raises(ValueError):
        ws.apply_changes(source, [], ["../x"])


def test_custom_install_and_remove(tmp_path, monkeypatch):
    oc, _ = make_efi(tmp_path)
    before = (oc / "config.plist").read_bytes()
    releases = []
    for tool in custom.TOOLS:
        release = custom.Release(tool, "v1")
        for f in tool.files:
            release.urls[f.asset] = f.asset
            release.sha[f.asset] = hashlib.sha256(f.asset.encode()).hexdigest()
        releases.append(release)
    monkeypatch.setattr(custom, "http_get", lambda url, accept=None: url.encode())
    esp = custom.Esp(str(tmp_path / "esp"), "")
    custom.install(esp, releases, log=lambda _: None, boot={"animate": "off", "profile": None})
    root = plistlib.loads((oc / "config.plist").read_bytes())
    assert {"PartMgr.efi", "BootMgr.efi", "L5pRgbSetup.efi"} <= {t["Path"] for t in root["Misc"]["Tools"]}
    assert (oc / "Drivers" / "L5pRgbDxe.efi").is_file()
    assert custom.boot_options(str(oc / "config.plist"))[0] is False
    custom.remove(esp, [t.key for t in custom.TOOLS], log=lambda _: None)
    assert not (oc / "Tools" / "PartMgr.efi").exists()
    assert plistlib.loads((oc / "config.plist").read_bytes()) == plistlib.loads(before)


def release(tag, *names, **changes):
    assets = []
    for name in names:
        asset = {"name": name, "size": 3, "digest": "sha256:" + "a" * 64,
                 "browser_download_url": f"{appupdate.DOWNLOADS}{tag}/{name}"}
        asset.update(changes)
        assets.append(asset)
    return {"tag_name": tag, "assets": assets, "body": "notes"}


def test_app_update_pick():
    name = lambda v: appupdate.asset_name(v, "pacman")
    found = appupdate.pick([release("v1.5.0", name("1.5.0")), release("v1.10.0"),
                            release("v1.6.0", name("1.6.0"))], "pacman", "1.4.0")
    assert found.version == "1.6.0" and found.newer       # 1.10.0 has no files yet
    assert not appupdate.pick([release("v1.4.0", name("1.4.0"))], "pacman", "1.4.0").newer
    with pytest.raises(ValueError):
        appupdate.pick([release("v2.0.0", name("2.0.0"), browser_download_url="https://x/y")], "pacman")
    assert appupdate.asset_name("1.4.0", "deb", "x86_64") == "oc-workbench_1.4.0_amd64.deb"


def test_app_update_portable(tmp_path, monkeypatch):
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("oc-workbench-9.0.0/oc-workbench")
        info.size = 3
        tar.addfile(info, io.BytesIO(b"new"))
    data = archive.read_bytes()
    update = appupdate.Update("9.0.0", True, "", "a.tar.gz", "u", hashlib.sha256(data).hexdigest(), len(data))
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(data))
    (tmp_path / "dl").mkdir()
    path = appupdate.download(update, tmp_path / "dl")
    target = tmp_path / "oc-workbench"
    target.write_bytes(b"old")
    appupdate.install(update, path, "portable", target)
    assert target.read_bytes() == b"new" and os.access(target, os.X_OK)
    update.sha256 = "0" * 64
    with pytest.raises(ValueError, match="checksum"):
        appupdate.download(update, tmp_path / "dl")


@linux_only
def test_app_update_package_is_checked_as_root(tmp_path, monkeypatch):
    package = tmp_path / "p.pkg.tar.zst"
    package.write_bytes(b"pkg")
    log = tmp_path / "log"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "pacman").write_text(f'#!/bin/sh\necho "$@" > {log}\n')
    (fake / "pacman").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake}:{os.environ['PATH']}")
    monkeypatch.setattr(system, "run_root", lambda script, *args: subprocess.run(
        ["/bin/sh", "-c", "set -e\n" + script, "ocwb", *map(str, args)], check=True))
    good = hashlib.sha256(b"pkg").hexdigest()
    update = appupdate.Update("9", True, "", package.name, "u", good, 3)
    appupdate.install(update, package, "pacman", "/usr/bin/oc-workbench")
    assert log.read_text().startswith("-U --noconfirm")
    log.unlink()
    update.sha256 = "0" * 64
    with pytest.raises(subprocess.CalledProcessError):
        appupdate.install(update, package, "pacman", "/usr/bin/oc-workbench")
    assert not log.exists()
