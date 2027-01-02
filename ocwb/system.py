"""Talking to the host system: clean environment, privileges, EFI partitions.

Linux asks for a password with pkexec and macOS with its own prompt, per action. Windows has no
such thing for a single command, so there the app restarts itself as administrator.
"""
import atexit
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")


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


def no_window():
    """subprocess arguments that stop console windows flashing up on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def run(args, timeout=60):
    return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout,
                          stdin=subprocess.DEVNULL, env=host_env(), **no_window())


def windows_program(name):
    """The full path of a Windows tool. As administrator, never take one from beside our .exe."""
    folder = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    if name == "powershell":
        folder = os.path.join(folder, "WindowsPowerShell", "v1.0")
    return os.path.join(folder, name + ".exe")


def is_admin():
    if WINDOWS:
        import ctypes
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return os.geteuid() == 0


def restart_as_admin(arguments=()):
    """Windows: start an elevated copy of this app. False if the prompt was refused."""
    import ctypes
    arguments = list(arguments)
    if not getattr(sys, "frozen", False):
        arguments = ["-m", "ocwb", *arguments]
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, subprocess.list2cmdline(arguments), os.getcwd(), 1)
    return result > 32


def run_root(script, *args):
    """Run a fixed shell script as root. Values are passed as $1, $2, ..."""
    if WINDOWS:
        raise PermissionError("Administrator rights are needed. Use Open \u2192 EFI Partition, or start "
                              "OC Workbench with “Run as administrator”.")
    if MACOS:
        return _run_root_mac(script, *args)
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


def mac_command(script, args):
    """The one command line macOS runs as root. cp -X keeps ._ files off the FAT partition."""
    script = 'set -e\ncp() { command cp -X "$@"; }\n' + script
    return shlex.join(["/bin/sh", "-c", script, "ocwb", *map(str, args)])


def _run_root_mac(script, *args):
    result = run(["osascript", "-e", "on run argv",
                  "-e", "do shell script (item 1 of argv) with administrator privileges",
                  "-e", "end run", mac_command(script, args)], timeout=300)
    if result.returncode:
        if "-128" in result.stderr:
            raise PermissionError("Administrator authorisation was cancelled.")
        raise OSError(result.stderr.strip() or "The administrator command failed.")


# ---- EFI partitions ----
ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


def efi_partitions():
    """EFI-like partitions: [{device, label, size, mountpoint}]."""
    if WINDOWS:
        return _windows_partitions()
    if MACOS:
        return _mac_partitions()
    return _linux_partitions()


def mount(device):
    """Make a partition from efi_partitions() readable; returns its folder."""
    if WINDOWS:
        return _windows_mount(device)
    if MACOS:
        return _mac_mount(device)
    return _linux_mount(device)


def _linux_partitions():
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


def _linux_mount(device):
    """Mount with udisks (polkit asks for permission if needed)."""
    if not shutil.which("udisksctl"):
        raise OSError("udisksctl is not installed. Mount the partition yourself, then use Open.")
    result = run(["udisksctl", "mount", "-b", device], timeout=300)
    if result.returncode:
        raise OSError(result.stderr.strip())
    for part in _linux_partitions():
        if part["device"] == device and part["mountpoint"]:
            return part["mountpoint"]
    raise OSError("The partition was mounted but its location could not be found.")


def _size(count):
    return f"{count / 1e9:.1f}G" if count >= 1e9 else f"{round(count / 1e6)}M"


def _diskutil(*args):
    result = subprocess.run(["diskutil", *args], capture_output=True, timeout=60)
    return plistlib.loads(result.stdout) if result.returncode == 0 else {}


def parse_diskutil(listing):
    """EFI partitions in `diskutil list -plist` output."""
    found = []
    for disk in listing.get("AllDisksAndPartitions", []):
        for part in disk.get("Partitions", []):
            if part.get("Content") in ("EFI", ESP_TYPE.upper(), "DOS_FAT_32", "Windows_FAT_32"):
                found.append({"device": f"/dev/{part['DeviceIdentifier']}",
                              "label": part.get("VolumeName") or "", "size": _size(part.get("Size", 0)),
                              "mountpoint": part.get("MountPoint") or None})
    return found


def _mac_partitions():
    return parse_diskutil(_diskutil("list", "-plist"))


def _mac_mount(device):
    if not is_admin():
        run_root('diskutil mount "$1" >/dev/null', device)
    else:
        run(["diskutil", "mount", device])
    point = _diskutil("info", "-plist", device).get("MountPoint")
    if not point:
        raise OSError(f"{device} could not be mounted.")
    return point


_LETTERS = {}           # letters this run assigned: {letter: (disk, partition)}


def _need_admin():
    if not is_admin():
        raise PermissionError("Windows only shows EFI partitions to an administrator.")


def _powershell(script):
    return run([windows_program("powershell"), "-NoProfile", "-NonInteractive", "-Command", script], timeout=120)


def parse_get_partition(text):
    """EFI partitions in the JSON that _windows_partitions asks PowerShell for."""
    parts = json.loads(text) if text.strip() else []
    found = []
    for part in [parts] if isinstance(parts, dict) else parts:
        letter = (part.get("Letter") or "").strip("\0 ")
        found.append({"device": f"{part['DiskNumber']}:{part['PartitionNumber']}",
                      "label": f"{part.get('Disk') or 'Disk'} (disk {part['DiskNumber']}, "
                               f"partition {part['PartitionNumber']})",
                      "size": _size(part.get("Size") or 0),
                      "mountpoint": f"{letter}:\\" if letter else None})
    return found


def _windows_partitions():
    _need_admin()
    result = _powershell(
        "Get-Partition | Where-Object { $_.GptType -eq '{" + ESP_TYPE + "}' } | Select-Object DiskNumber,"
        "PartitionNumber,Size,@{n='Letter';e={([string]$_.DriveLetter).Trim([char]0)}},"
        "@{n='Disk';e={(Get-Disk -Number $_.DiskNumber).FriendlyName}} | ConvertTo-Json -Compress")
    if result.returncode:
        raise OSError(result.stderr.strip() or "The disks could not be listed.")
    return parse_get_partition(result.stdout)


def _diskpart(lines):
    handle, path = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(handle, "w") as f:
        f.write("\n".join(lines) + "\n")
    try:
        return run([windows_program("diskpart"), "/s", path], timeout=120)
    finally:
        os.remove(path)


def _windows_mount(device):
    _need_admin()
    disk, part = (int(x) for x in device.split(":"))
    letter = next((x for x in "STUVWXYQPONMLKJ" if not os.path.exists(f"{x}:\\")), None)
    if not letter:
        raise OSError("There is no free drive letter.")
    _diskpart([f"select disk {disk}", f"select partition {part}", f"assign letter={letter} noerr"])
    for _ in range(20):
        if os.path.exists(f"{letter}:\\"):
            _LETTERS[letter] = (disk, part)
            return f"{letter}:\\"
        time.sleep(0.25)
    raise OSError("Windows did not give the partition a drive letter.")


@atexit.register
def release_letters():
    """Take away the drive letters this run added."""
    for letter, (disk, part) in list(_LETTERS.items()):
        try:
            _diskpart([f"select disk {disk}", f"select partition {part}", f"remove letter={letter} noerr"])
        except (OSError, subprocess.SubprocessError):
            continue
        del _LETTERS[letter]
