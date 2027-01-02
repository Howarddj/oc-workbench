"""Windows and macOS behaviour that can be checked anywhere."""
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from ocwb import appupdate, system, vm
from ocwb.efi import custom

needs_sh = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")


def test_parse_diskutil():
    listing = {"AllDisksAndPartitions": [{"DeviceIdentifier": "disk0", "Partitions": [
        {"DeviceIdentifier": "disk0s1", "Content": "EFI", "VolumeName": "EFI", "Size": 209715200},
        {"DeviceIdentifier": "disk0s2", "Content": "Apple_APFS", "Size": 10**12}]}]}
    assert system.parse_diskutil(listing) == [
        {"device": "/dev/disk0s1", "label": "EFI", "size": "210M", "mountpoint": None}]


def test_parse_get_partition():
    one = '{"DiskNumber":0,"PartitionNumber":1,"Size":104857600,"Letter":"","Disk":"Samsung"}'
    assert system.parse_get_partition(one)[0]["device"] == "0:1"
    assert system.parse_get_partition(one)[0]["mountpoint"] is None
    two = f'[{one},{one.replace(chr(34) + chr(34), chr(34) + "S" + chr(34))}]'
    assert system.parse_get_partition(two)[1]["mountpoint"] == "S:\\"
    assert system.parse_get_partition("") == []


def test_parse_ioreg():
    text = '+-o Keyboard\n  |   "idProduct" = 51588\n  |   "idVendor" = 1165\n+-o Hub\n  "idVendor" = 5\n'
    assert custom.parse_ioreg(text) == [(1165, 51588)]


@needs_sh
def test_mac_command_runs_the_script(tmp_path):
    source = tmp_path / "a file's name"
    source.write_text("x")
    # "command cp -X" is macOS only, so check the quoting with a script that does not copy.
    command = system.mac_command('printf %s "$1" > "$2"', [source, tmp_path / "out"])
    assert subprocess.run(shlex.split(command)).returncode == 0
    assert (tmp_path / "out").read_text() == str(source)


def test_desktop_asset_names():
    assert appupdate.asset_name("1.7.0", "windows", "x86_64") == "oc-workbench-1.7.0-windows-x86_64.exe"
    assert appupdate.asset_name("1.7.0", "macos", "arm64") == "oc-workbench-1.7.0-macos-arm64.zip"


def test_replace_exe(tmp_path):
    old, new = tmp_path / "app.exe", tmp_path / "download.exe"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    appupdate._replace_exe(new, old)
    assert old.read_bytes() == b"new"
    assert (tmp_path / "app.exe.old").read_bytes() == b"old"


def test_blank_variables_match_edk2():
    store = vm.blank_variables()
    assert len(store) == 0x84000 and store[0x28:0x2C] == b"_FVH"
    template = Path("/usr/share/OVMF/OVMF_VARS_4M.fd")
    if template.is_file():
        assert store == template.read_bytes()
