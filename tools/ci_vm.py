"""Build check: QEMU starts on this system, answers over its pipes and gives a screenshot."""
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ocwb import plistio, updater, vm

URL = "https://github.com/acidanthera/OpenCorePkg/releases/download/1.0.8/OpenCore-1.0.8-RELEASE.zip"

qemu = vm.find_qemu()
print(f"QEMU: {qemu}, firmware: {qemu and vm.find_firmware(qemu)}")
if sys.platform == "win32":      # show where the installer really put the files
    for found in Path("C:/Program Files/qemu").glob("**/*"):
        if found.name.startswith(("edk2-", "qemu-system-x86_64")):
            print(" ", found)

with tempfile.TemporaryDirectory() as temp:
    efi = Path(temp) / "EFI"
    if len(sys.argv) > 1:               # an EFI folder you already have
        shutil.copytree(sys.argv[1], efi)
        root = plistio.loads((efi / "OC" / "config.plist").read_bytes())
    else:
        with updater._open(URL) as response:      # a plain download: no API rate limit
            archive = Path(temp) / "oc.zip"
            archive.write_bytes(response.read())
        package = updater.unpack(archive, Path(temp) / "oc")
        shutil.copytree(package / "X64" / "EFI", efi)
        root = plistio.loads((package / "Docs" / "Sample.plist").read_bytes())
    machine = vm.Machine(efi / "OC", root)
    try:
        shot, booted = None, False
        for _ in range(240):        # slow without hardware acceleration
            time.sleep(1)
            shot = machine.screen()
            # OpenCore switches to the screen size asked for; QEMU's placeholder is 640x480.
            if machine.running and shot and shot.is_file() and shot.stat().st_size > 2_000_000:
                booted = True
                break
        if not booted:
            sys.exit("The virtual machine did not reach a picture:\n" + machine.log()[-3000:])
        print(f"QEMU booted, accelerated={machine.accelerated}, screenshot {shot.stat().st_size} bytes")
        if len(sys.argv) > 2:
            time.sleep(15)
            shutil.copyfile(machine.screen(), sys.argv[2])
        machine.key("down")
        machine.reset()
    finally:
        machine.close()
