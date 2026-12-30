"""Swap between OpenCore's own boot picker and the modded OpenCanopy.

Only OpenCanopy.efi differs. OpenCore itself always comes from Acidanthera; the
modded picker comes from the fork's releases, built for one OpenCore version each.
"""
import json
import urllib.error
from pathlib import Path

from . import updater

REPO = "Howarddj/OpenCorePkg"
STANDARD, MODDED = "standard", "modded"
DRIVER = "OC/Drivers/OpenCanopy.efi"
# A menu entry only the modded picker has.
MARK = "Verbose safe mode".encode("utf-16-le")


def is_modded(path):
    return MARK in Path(path).read_bytes()


def driver(oc_dir):
    """The installed OpenCanopy.efi, or None."""
    drivers = updater._child(Path(oc_dir), "Drivers")
    return updater._child(drivers, "OpenCanopy.efi") if drivers else None


def installed(oc_dir):
    """STANDARD, MODDED, or None without a graphical picker."""
    path = driver(oc_dir)
    return (MODDED if is_modded(path) else STANDARD) if path else None


def is_in_use(oc_dir):
    """True when this EFI has the modded picker. False if it cannot be read."""
    try:
        return installed(oc_dir) == MODDED
    except OSError:
        return False


def parse_release(info, version, debug=False):
    name = f"OpenCanopy-{version}-{'DEBUG' if debug else 'RELEASE'}.efi"
    for asset in info.get("assets", []):
        if asset.get("name") == name:
            digest = asset.get("digest") or ""
            if not digest.startswith("sha256:"):
                raise ValueError("GitHub gave no checksum for the modded picker, so it cannot be verified.")
            url = asset["browser_download_url"]
            if not url.lower().startswith(f"https://github.com/{REPO}/releases/download/".lower()):
                raise ValueError("The modded picker's download address is not the expected repository.")
            return updater.Release(version, url, digest[7:], asset["size"])
    raise ValueError(_missing(version))


def _missing(version):
    return (f"There is no modded picker for OpenCore {version} yet. Nothing was changed. Check the "
            f"Actions tab of github.com/{REPO}, or choose the standard picker.")


def download(version, debug, folder):
    """Fetch and check the modded OpenCanopy.efi for one OpenCore version."""
    try:
        with updater._open(f"https://api.github.com/repos/{REPO}/releases/tags/canopy-{version}") as response:
            release = parse_release(json.load(response), version, debug)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise ValueError(_missing(version)) from error
        raise
    target = updater.download(release, folder, name="OpenCanopy.efi")
    if not is_modded(target):
        target.unlink()
        raise ValueError("The downloaded picker does not contain the changes, so it was not used.")
    return target


def official_package(ws, version, folder, progress=None):
    """Acidanthera's release matching the OpenCore on this EFI: (package, version, debug).

    Comparing OpenCore.efi proves both the version and whether it is RELEASE or DEBUG.
    """
    core = updater.digest(ws.oc_dir / "OpenCore.efi")
    for debug in (False, True):
        release = updater.latest_release(debug, version or None)
        sub = Path(folder) / ("DEBUG" if debug else "RELEASE")
        sub.mkdir(parents=True, exist_ok=True)
        package = updater.unpack(updater.download(release, sub, progress), sub / "package")
        arch = updater.machine_of(ws.oc_dir / "OpenCore.efi")
        if updater.digest(package / arch / "EFI" / "OC" / "OpenCore.efi") == core:
            return package, release.version, debug
    raise ValueError(f"OpenCore.efi on this EFI is not the official {release.version} build, so the "
                     "picker's version cannot be matched. Use Check for Updates first.")


def switch_plan(ws, target, folder, progress=None):
    """A plan that replaces OpenCanopy.efi and nothing else."""
    old = driver(ws.oc_dir)
    if not old or not (ws.oc_dir / "OpenCore.efi").is_file():
        raise ValueError("This EFI has no OpenCore with OpenCanopy.efi to switch.")
    if updater.machine_of(ws.oc_dir / "OpenCore.efi") != "X64" and target == MODDED:
        raise ValueError("The modded picker is only built for 64-bit (X64) OpenCore.")
    known, _ = updater.installed_version(ws.oc_dir)
    package, version, debug = official_package(ws, known, folder, progress)
    if target == MODDED:
        new = download(version, debug, folder)
    else:
        new = package / updater.machine_of(old) / "EFI" / "OC" / "Drivers" / "OpenCanopy.efi"
    plan = updater.Plan(version, package, config_name=ws.name, switch=target)
    if updater.digest(new) != updater.digest(old):
        plan.files.append((f"OC/{old.relative_to(ws.oc_dir).as_posix()}", new, old))
    plan.old_config = ws.read_config()
    plan.warnings = updater.boot_warnings(updater.plistio.loads(plan.old_config))
    return plan
