"""Boot the user's own OpenCore in a QEMU virtual machine with unsaved settings.

The EFI folder is copied to a temporary directory and only that copy is changed.
"""
import copy
import json
import os
import platform
import queue
import shutil
import subprocess
import tempfile
import threading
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


if system.MACOS:
    INSTALL_HELP = ("The test run needs QEMU. Install Homebrew (brew.sh), then run:\n\n"
                    "  brew install qemu")
elif system.WINDOWS:
    INSTALL_HELP = ("The test run needs QEMU. Install it from qemu.org/download, or run:\n\n"
                    "  winget install SoftwareFreedomConservancy.QEMU")


def find_qemu():
    found = shutil.which("qemu-system-x86_64")
    if found:
        return found
    # Apps started from Finder or Explorer often have a short PATH.
    if system.WINDOWS:
        places = [Path(os.environ.get(v) or "C:/Program Files") / "qemu" / "qemu-system-x86_64.exe"
                  for v in ("ProgramFiles", "ProgramW6432")]
    else:
        places = [Path(p) / "qemu-system-x86_64" for p in ("/opt/homebrew/bin", "/usr/local/bin",
                                                           "/opt/local/bin")]
    return next((str(p) for p in places if p.is_file()), None)


def blank_variables():
    """An empty UEFI variable store for the 4 MB OVMF build, the same as edk2's OVMF_VARS_4M.fd."""
    store = bytearray(b"\xff" * 0x84000)
    header = bytes.fromhex(            # firmware volume header, then the variable store header
        "000000000000000000000000000000008d2bf1ff96768b4ca9852747075b4f50"
        "00400800000000005f465648fffe04004800afb8000000028400000000100000"
        "0000000000000000782cf3aa7b949a43a1802e144ec37792b8ff03005afe0000"
        "00000000")
    store[:len(header)] = header
    working = bytes.fromhex(           # fault tolerant write: working block header
        "2b29589e687c7d49a0ce6500fd9f1b952caf2c64feffffffe00f000000000000")
    store[0x41000:0x41000 + len(working)] = working
    return bytes(store)


def find_firmware(qemu=None):
    """(code, variables): OVMF from the distribution, or the copy that ships with QEMU.

    variables is None when QEMU ships no template, as on Windows.
    """
    pairs = list(FIRMWARE)
    if qemu:
        folder = Path(os.path.realpath(qemu)).parent
        pairs += [(str(s / "edk2-x86_64-code.fd"), str(s / "edk2-i386-vars.fd"))
                  for s in (folder / "share", folder.parent / "share" / "qemu")]
    found = next(((c, v) for c, v in pairs if os.path.isfile(c) and os.path.isfile(v)), None)
    if found:
        return found
    # Only the 4 MB build matches blank_variables().
    return next(((c, None) for c, _ in pairs if c.endswith("edk2-x86_64-code.fd")
                 and os.path.isfile(c) and os.path.getsize(c) == 0x37C000), None)


def acceleration():
    """(QEMU arguments, hardware accelerated)."""
    if system.LINUX and os.access("/dev/kvm", os.R_OK | os.W_OK):
        return ["-accel", "kvm", "-cpu", "host"], True
    if system.MACOS and platform.machine() == "x86_64":
        return ["-accel", "hvf", "-cpu", "host"], True
    return ["-accel", "tcg", "-cpu", "max"], False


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
    """One running QEMU, controlled with QMP over its standard input and output."""

    def __init__(self, oc_dir, root, theme=None, resolution=None):
        qemu = find_qemu()
        firmware = qemu and find_firmware(qemu)
        if not qemu or not firmware:
            raise FileNotFoundError(INSTALL_HELP)
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-vm-")
        work = Path(self._temp.name)
        self.replies, self.connected, self.process = queue.Queue(), False, None
        try:
            self.notes = build_disks(work, oc_dir, root, theme, resolution)
            if firmware[1]:
                shutil.copyfile(firmware[1], work / "vars.fd")
            else:
                (work / "vars.fd").write_bytes(blank_variables())
            shutil.copyfile(firmware[0], work / "code.fd")
            self.serial = work / "serial.log"
            self.errors = work / "qemu.log"
            self.shot = work / "screen.ppm"
            width, height = resolution or (1920, 1080)
            args = [
                qemu, "-machine", "q35", "-m", "1024", "-smp", "2", "-display", "none",
                "-nodefaults", "-no-user-config", "-nic", "none",
                "-drive", "if=pflash,format=raw,readonly=on,file=code.fd",
                "-drive", "if=pflash,format=raw,file=vars.fd",
                "-device", f"VGA,xres={width},yres={height},vgamem_mb=64",
                "-device", "qemu-xhci", "-device", "usb-kbd",
                "-drive", "if=none,id=esp,format=raw,file=fat:rw:esp",
                "-device", "ide-hd,drive=esp,bus=ide.0,bootindex=1",
                "-serial", "file:serial.log",
                "-qmp", "stdio",      # pipes: works everywhere, and nobody else can connect
            ]
            for port, (disk, *_) in enumerate(SYSTEMS, 1):
                args += ["-drive", f"if=none,id={disk},format=raw,file=fat:rw:{disk}",
                         "-device", f"ide-hd,drive={disk},bus=ide.{port}"]
            accel, self.accelerated = acceleration()
            args += accel
            with open(self.errors, "wb") as log:
                self.process = subprocess.Popen(args, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                stderr=log, env=system.host_env(), **system.no_window())
            threading.Thread(target=self._pump, args=(self.process.stdout,), daemon=True).start()
        except Exception:
            self.close()
            raise

    @property
    def running(self):
        return self.process is not None and self.process.poll() is None

    def _pump(self, stream):
        """Read QEMU's replies in the background, so waiting for one can time out."""
        try:
            for line in stream:
                self.replies.put(line)
        except (OSError, ValueError):
            pass
        self.replies.put(b"")

    def _connect(self):
        if self.connected:
            return True
        try:
            self._read(0.05)            # greeting
        except TimeoutError:
            return False
        self.command("qmp_capabilities")
        self.connected = True
        return True

    def _read(self, timeout=5):
        try:
            line = self.replies.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("The virtual machine is not answering.") from None
        if not line:
            raise OSError("The virtual machine closed the connection.")
        return json.loads(line)

    def command(self, name, **arguments):
        message = {"execute": name}
        if arguments:
            message["arguments"] = arguments
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()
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
        if self.running:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process:
            for stream in (self.process.stdin, self.process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
        self._temp.cleanup()
