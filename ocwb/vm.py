"""Boot the user's own OpenCore in a QEMU virtual machine with unsaved settings.

The EFI folder is copied to a temporary directory and only that copy is changed.
"""
import copy
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from . import plistio, system

# (code, variables) pairs used by the common distributions.
FIRMWARE = [
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),          # Arch
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.4m.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/edk2-ovmf/x64/OVMF_CODE.fd", "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd"),
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),                  # Debian, Ubuntu
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),              # Fedora
    ("/usr/share/qemu/ovmf-x86_64-code.bin", "/usr/share/qemu/ovmf-x86_64-vars.bin"),        # openSUSE
]
INSTALL_HELP = ("The test run needs QEMU and the OVMF firmware:\n\n"
                "  Arch:            sudo pacman -S qemu-desktop edk2-ovmf\n"
                "  Debian/Ubuntu:   sudo apt install qemu-system-x86 ovmf\n"
                "  Fedora:          sudo dnf install qemu-system-x86 edk2-ovmf\n"
                "  openSUSE:        sudo zypper install qemu-x86 qemu-ovmf-x86_64")
SYSTEMS = [("mac", "System/Library/CoreServices/boot.efi", "macOS (stand-in)", "Apple"),
           ("win", "EFI/Microsoft/Boot/bootmgfw.efi", "Windows (stand-in)", "Windows"),
           ("linux", "EFI/BOOT/BOOTx64.efi", "Linux (stand-in)", "Linux")]
LIMIT = 450 * 1024 * 1024        # QEMU's virtual FAT disk holds about 500 MB


def find_qemu():
    return shutil.which("qemu-system-x86_64")


def find_firmware():
    return next(((c, v) for c, v in FIRMWARE if os.path.isfile(c) and os.path.isfile(v)), None)


def test_config(root, resolution=None):
    """A copy of the config that can start inside a VM, and what was changed."""
    root, changes = copy.deepcopy(root), []

    def force(section, sub, key, value, why):
        node = root.setdefault(section, {}).setdefault(sub, {})
        if node.get(key) != value:
            node[key] = value
            changes.append(f"{section} → {sub} → {key} = {value} ({why})")

    force("Misc", "Security", "Vault", "Optional", "an edited copy cannot match your vault signature")
    force("Misc", "Security", "ScanPolicy", 0, "so the virtual disks are listed")
    force("Misc", "Security", "SecureBootModel", "Disabled", "Apple Secure Boot cannot start in a VM")
    force("Misc", "Boot", "ShowPicker", True, "so the picker appears")
    force("Misc", "Boot", "Timeout", 0, "so it waits for you")
    debug = root["Misc"].setdefault("Debug", {})
    target = int(debug.get("Target", 0)) | 0x09          # logging on, serial port
    force("Misc", "Debug", "Target", target, "to collect the log")
    if resolution:
        force("UEFI", "Output", "Resolution", "%dx%d" % resolution, "the screen size you picked")
    return root, changes


def _copy(source, target, skip_audio):
    total = 0
    for folder, dirs, files in os.walk(source):
        relative = Path(folder).relative_to(source)
        if skip_audio and relative.parts[:1] == ("Resources",):
            dirs[:] = [d for d in dirs if d != "Audio"]
        for name in files:
            if name.startswith(".") or name.startswith("opencore-") and name.endswith(".txt"):
                continue
            path = Path(folder) / name
            total += path.stat().st_size
            if total > LIMIT:
                raise ValueError("The OpenCore folder is too large for the virtual disk.")
            (target / relative).mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target / relative / name)


def build_disks(work, oc_dir, root, theme=None, resolution=None):
    """work/esp: a copy of EFI/OC + EFI/BOOT. work/mac, win, linux: stand-in systems.

    theme is (PickerVariant, folder) to try unsaved theme changes.
    Returns a list of notes about what differs from the real machine.
    """
    work, oc_dir = Path(work), Path(oc_dir)
    if not (oc_dir / "OpenCore.efi").is_file():
        raise FileNotFoundError(f"{oc_dir} has no OpenCore.efi, so there is nothing to boot.")
    loader = next((p for p in (oc_dir.parent / "BOOT" / "BOOTx64.efi",
                               oc_dir.parent / "Boot" / "bootx64.efi") if p.is_file()), None)
    if loader is None:
        raise FileNotFoundError("EFI/BOOT/BOOTx64.efi was not found next to the OC folder. "
                                "Open the whole EFI folder or partition.")
    config, notes = test_config(root, resolution)
    esp = work / "esp" / "EFI"
    boot = config.get("Misc", {}).get("Boot", {})
    _copy(oc_dir, esp / "OC", not boot.get("PickerAudioAssist"))
    (esp / "BOOT").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(loader, esp / "BOOT" / "BOOTx64.efi")
    (esp / "OC" / "config.plist").write_bytes(plistio.dumps(config))
    if theme:
        variant, folder = theme
        shutil.copytree(folder, esp / "OC" / "Resources" / "Image" / Path(*variant.split("\\")),
                        dirs_exist_ok=True)

    # Empty stand-ins: enough for OpenCore to list them, nothing that would boot.
    stand_in = loader.read_bytes()
    for disk, relative, name, flavour in SYSTEMS:
        path = work / disk / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(stand_in)
        (path.parent / ".contentDetails").write_text(name)
        (path.parent / ".contentFlavour").write_text(flavour)
    return notes


class Machine:
    """One running QEMU, controlled over its QMP socket."""

    def __init__(self, oc_dir, root, theme=None, resolution=None):
        qemu, firmware = find_qemu(), find_firmware()
        if not qemu or not firmware:
            raise FileNotFoundError(INSTALL_HELP)
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-vm-")
        work = Path(self._temp.name)
        self.sock, self.buffer, self.process = None, b"", None
        try:
            self.notes = build_disks(work, oc_dir, root, theme, resolution)
            shutil.copyfile(firmware[1], work / "vars.fd")
            self.serial = work / "serial.log"
            self.errors = work / "qemu.log"
            self.shot = work / "screen.ppm"
            self.address = str(work / "qmp.sock")
            width, height = resolution or (1920, 1080)
            args = [
                qemu, "-machine", "q35", "-m", "1024", "-smp", "2", "-display", "none",
                "-nodefaults", "-no-user-config", "-nic", "none",
                "-drive", f"if=pflash,format=raw,readonly=on,file={firmware[0]}",
                "-drive", f"if=pflash,format=raw,file={work / 'vars.fd'}",
                "-device", f"VGA,xres={width},yres={height},vgamem_mb=64",
                "-device", "qemu-xhci", "-device", "usb-kbd",
                "-drive", f"if=none,id=esp,format=raw,file=fat:rw:{work / 'esp'}",
                "-device", "ide-hd,drive=esp,bus=ide.0,bootindex=1",
                "-serial", f"file:{self.serial}",
                "-qmp", f"unix:{self.address},server=on,wait=off",
            ]
            for port, (disk, *_) in enumerate(SYSTEMS, 1):
                args += ["-drive", f"if=none,id={disk},format=raw,file=fat:rw:{work / disk}",
                         "-device", f"ide-hd,drive={disk},bus=ide.{port}"]
            if os.access("/dev/kvm", os.R_OK | os.W_OK):
                args += ["-accel", "kvm", "-cpu", "host"]
                self.accelerated = True
            else:
                args += ["-accel", "tcg", "-cpu", "max"]
                self.accelerated = False
            with open(self.errors, "wb") as log:
                self.process = subprocess.Popen(args, stdout=log, stderr=log, env=system.host_env())
        except Exception:
            self.close()
            raise

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def _connect(self):
        if self.sock:
            return True
        if not os.path.exists(self.address):
            return False
        sock = socket.socket(socket.AF_UNIX)
        sock.settimeout(2)
        try:
            sock.connect(self.address)
        except OSError:
            sock.close()
            return False
        self.sock = sock
        self._read()                    # greeting
        self.command("qmp_capabilities")
        return True

    def _read(self):
        while b"\n" not in self.buffer:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("The virtual machine closed the connection.")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def command(self, name, **arguments):
        message = {"execute": name}
        if arguments:
            message["arguments"] = arguments
        self.sock.sendall(json.dumps(message).encode() + b"\n")
        while True:
            reply = self._read()
            if "error" in reply:
                raise OSError(reply["error"].get("desc", "QEMU refused the command."))
            if "return" in reply:
                return reply["return"]

    def screen(self):
        """Path of a fresh screenshot, or None while the machine is starting."""
        if not self.running or not self._connect():
            return None
        self.command("screendump", filename=str(self.shot))
        return self.shot

    def key(self, qcode):
        if self.running and self._connect():
            self.command("send-key", keys=[{"type": "qcode", "data": qcode}])

    def reset(self):
        if self.running and self._connect():
            self.command("system_reset")

    def log(self):
        parts = []
        for path in (self.errors, self.serial, *sorted((Path(self._temp.name) / "esp").glob("opencore-*.txt"))):
            if path.is_file():
                parts.append(path.read_bytes().decode("utf-8", "replace"))
        text = "\n".join(parts)
        return "".join(c for c in text if c in "\n\t" or c >= " ")[-60000:]

    def close(self):
        if self.sock:
            self.sock.close()
            self.sock = None
        if self.running:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self._temp.cleanup()
