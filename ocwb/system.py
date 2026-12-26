"""Talking to the host system: clean environment, privileges, EFI partitions."""
import json
import os
import shutil
import subprocess
import sys


def host_env():
    """Environment for host programs, without the libraries bundled into our binary."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        for name in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            env.pop(name, None)
    return env


def run(args, timeout=60):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=host_env())


def run_root(script, *args):
    """Run a fixed shell script as root through polkit. Values are passed as $1, $2, ..."""
    pkexec = shutil.which("pkexec")
    if not pkexec:
        raise PermissionError(
            "This folder needs administrator rights and pkexec (polkit) is not installed.\n"
            "Mount the EFI partition so your user can write to it, then open it again.")
    result = run([pkexec, "/bin/sh", "-c", "set -e\n" + script, "ocwb", *map(str, args)], timeout=300)
    if result.returncode in (126, 127):
        raise PermissionError("Administrator authorisation was cancelled or refused.")
    if result.returncode:
        raise OSError(result.stderr.strip() or "The administrator command failed.")


ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


def efi_partitions():
    """EFI-like partitions: [{device, label, size, mountpoint}]."""
    if not shutil.which("lsblk"):
        return []
    result = run(["lsblk", "-J", "-o", "PATH,FSTYPE,LABEL,SIZE,PARTTYPE,MOUNTPOINT"])
    if result.returncode:
        return []
    found = []

    def walk(nodes):
        for node in nodes:
            is_esp = (node.get("parttype") or "").lower() in (ESP_TYPE, "0xef")
            if node.get("fstype") == "vfat" or is_esp:
                found.append({"device": node.get("path"), "label": node.get("label") or "",
                              "size": node.get("size") or "", "mountpoint": node.get("mountpoint")})
            walk(node.get("children", []))

    walk(json.loads(result.stdout).get("blockdevices", []))
    return found


def mount(device):
    """Mount with udisks (polkit asks for permission if needed); returns the mount point."""
    if not shutil.which("udisksctl"):
        raise OSError("udisksctl is not installed. Mount the partition yourself, then use Open.")
    result = run(["udisksctl", "mount", "-b", device], timeout=300)
    if result.returncode:
        raise OSError(result.stderr.strip())
    for part in efi_partitions():
        if part["device"] == device and part["mountpoint"]:
            return part["mountpoint"]
    raise OSError("The partition was mounted but its location could not be found.")
