"""OC Workbench updating itself from its GitHub releases."""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import __version__, system, updater

API = "https://api.github.com/repos/Howarddj/oc-workbench/releases?per_page=15"
DOWNLOADS = "https://github.com/Howarddj/oc-workbench/releases/download/"
PACKAGES = ("pacman", "deb", "rpm")


@dataclass
class Update:
    version: str
    newer: bool
    notes: str
    asset: str
    url: str
    sha256: str
    size: int


def parse_version(text):
    match = re.match(r"^v?(\d+)\.(\d+)(?:\.(\d+))?$", (text or "").strip())
    return tuple(int(x or 0) for x in match.groups()) if match else None


def program():
    """The file (or, on macOS, the .app bundle) that has to be replaced or reinstalled."""
    path = os.environ.get("APPIMAGE") or os.path.realpath(sys.executable)
    if system.MACOS and ".app/Contents/MacOS/" in path:
        return path[:path.index(".app/Contents/MacOS/") + 4]
    return path


def architecture():
    machine = platform.machine()
    if system.WINDOWS:
        return {"AMD64": "x86_64", "ARM64": "arm64"}.get(machine, machine)
    return machine


def _owns(command, path):
    if not shutil.which(command[0]):
        return False
    try:
        return system.run([*command, path], timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def kind():
    """How this copy was installed: source, windows, macos, appimage, pacman, deb, rpm or portable."""
    if not getattr(sys, "frozen", False):
        return "source"
    if system.WINDOWS:
        return "windows"
    if system.MACOS:
        return "macos"
    if os.environ.get("APPIMAGE"):
        return "appimage"
    path = program()
    if path.startswith("/usr/"):
        for name, command in (("pacman", ["pacman", "-Qo"]), ("deb", ["dpkg", "-S"]), ("rpm", ["rpm", "-qf"])):
            if _owns(command, path):
                return name
    return "portable"


def asset_name(version, how, machine=None):
    arch = machine or architecture()
    return {"windows": f"oc-workbench-{version}-windows-{arch}.exe",
            "macos": f"oc-workbench-{version}-macos-{arch}.zip",
            "appimage": f"oc-workbench-{version}-{arch}.AppImage",
            "pacman": f"oc-workbench-{version}-1-{arch}.pkg.tar.zst",
            "rpm": f"oc-workbench-{version}-1.{arch}.rpm",
            "deb": f"oc-workbench_{version}_{ {'x86_64': 'amd64', 'aarch64': 'arm64'}.get(arch, arch)}.deb",
            "portable": f"oc-workbench-{version}-{arch}.tar.gz",
            "source": f"oc-workbench-{version}-{arch}.tar.gz"}[how]


def pick(releases, how, current=__version__):
    """The newest release that already has the file for this install (builds take a few minutes)."""
    best = None
    for release in releases:
        number = parse_version(release.get("tag_name"))
        if release.get("draft") or release.get("prerelease") or not number:
            continue
        version = release["tag_name"].lstrip("v")
        name = asset_name(version, how)
        asset = next((a for a in release.get("assets", []) if a.get("name") == name), None)
        if asset and (best is None or number > best[0]):
            best = (number, version, release.get("body") or "", asset)
    if not best:
        raise ValueError("No release has a download for this system yet.")
    number, version, notes, asset = best
    digest = asset.get("digest") or ""
    url = asset["browser_download_url"]
    if not url.startswith(DOWNLOADS):
        raise ValueError("The download address is not this project's.")
    return Update(version, number > parse_version(current), notes, asset["name"], url,
                  digest[7:] if digest.startswith("sha256:") else "", asset.get("size", 0))


def check(how=None):
    with updater._open(API) as response:
        return pick(json.load(response), how or kind())


def download(update, folder, progress=None):
    if not update.sha256:
        raise ValueError("GitHub gave no checksum for this download, so it cannot be verified.")
    target = Path(folder) / update.asset
    check_sum, done = hashlib.sha256(), 0
    with updater._open(update.url) as response, open(target, "wb") as out:
        while chunk := response.read(1 << 16):
            check_sum.update(chunk)
            out.write(chunk)
            done += len(chunk)
            if done > 400 * 1024 * 1024:
                raise ValueError("The download is far larger than expected.")
            if progress:
                progress(done, update.size)
    if check_sum.hexdigest() != update.sha256:
        target.unlink()
        raise ValueError("The download does not match its checksum and was deleted.")
    return target


# Root takes its own copy and checks it again, so what it installs is what was verified.
_VERIFY = ('d=$(mktemp -d); trap \'rm -rf -- "$d"\' EXIT; cp -- "$1" "$d/$3"\n'
           'echo "$2  $d/$3" | sha256sum -c --quiet -; chmod 755 "$d"; chmod 644 "$d/$3"\n')
_INSTALL = {
    "pacman": 'pacman -U --noconfirm -- "$d/$3" >&2',
    "deb": 'apt-get install -y "$d/$3" >&2',
    "rpm": ('if command -v zypper >/dev/null; then zypper --non-interactive --no-gpg-checks install "$d/$3" >&2\n'
            'elif command -v dnf >/dev/null; then dnf install -y "$d/$3" >&2\n'
            'else rpm -U "$d/$3" >&2; fi'),
}


def _replace(source, target):
    """Put a new program file where the old one is."""
    target = Path(target)
    if os.access(target.parent, os.W_OK):
        new = target.with_name(f".{target.name}.new")
        shutil.copyfile(source, new)
        os.chmod(new, 0o755)
        os.replace(new, target)
    else:
        system.run_root('install -m755 -- "$1" "$2.new"; mv -f -- "$2.new" "$2"', source, target)


def _replace_exe(source, target):
    """Windows will not overwrite a running program, but it lets it be renamed."""
    target = Path(target)
    new, old = target.with_name(target.name + ".new"), target.with_name(target.name + ".old")
    shutil.copyfile(source, new)
    old.unlink(missing_ok=True)
    os.replace(target, old)
    try:
        os.replace(new, target)
    except OSError:
        os.replace(old, target)
        raise


def _replace_bundle(archive, target):
    """Unpack the new .app beside nothing, then swap it for the old one."""
    target = Path(target)
    with tempfile.TemporaryDirectory() as folder:
        # ditto keeps the links and permissions inside the bundle; zipfile would not.
        if system.run(["ditto", "-x", "-k", str(archive), folder], timeout=300).returncode:
            raise ValueError("The download could not be unpacked.")
        bundles = list(Path(folder).glob("*.app"))
        if len(bundles) != 1:
            raise ValueError("The download does not contain the app.")
        swap = ('rm -rf -- "$2.new" "$2.old"; cp -R "$1" "$2.new"; mv -- "$2" "$2.old"; '
                'mv -- "$2.new" "$2" || { mv -- "$2.old" "$2"; exit 1; }; rm -rf -- "$2.old"')
        if os.access(target.parent, os.W_OK) and os.access(target, os.W_OK):
            result = system.run(["/bin/sh", "-c", "set -e\n" + swap, "ocwb", str(bundles[0]), str(target)],
                                timeout=300)
            if result.returncode:
                raise OSError(result.stderr.strip())
        else:
            system.run_root(swap, bundles[0], target)


def clean_up():
    """Windows: remove the previous program left behind by an update."""
    if system.WINDOWS and getattr(sys, "frozen", False):
        try:
            Path(program() + ".old").unlink(missing_ok=True)
        except OSError:
            pass


def install(update, path, how, target=None):
    """Install a verified download. Returns the program to start afterwards."""
    target = target or program()
    if how in PACKAGES:
        system.run_root(_VERIFY + _INSTALL[how], path, update.sha256, update.asset)
    elif how == "windows":
        _replace_exe(path, target)
    elif how == "macos":
        _replace_bundle(path, target)
    elif how == "appimage":
        _replace(path, target)
    elif how == "portable":
        with tempfile.TemporaryDirectory() as folder, tarfile.open(path) as archive:
            member = archive.getmember(f"oc-workbench-{update.version}/oc-workbench")
            if not member.isfile():
                raise ValueError("The archive does not contain the program.")
            binary = Path(folder) / "oc-workbench"
            with archive.extractfile(member) as data, open(binary, "wb") as out:
                shutil.copyfileobj(data, out)
            _replace(binary, target)
    else:
        raise ValueError("This copy runs from source. Update it with git pull.")
    return target


def restart(path, arguments=()):
    env = system.host_env()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"      # a fresh program, not a child of this one
    for name in ("APPIMAGE", "APPDIR", "ARGV0"):
        env.pop(name, None)
    command = ["open", "-n", str(path), "--args", *arguments] if str(path).endswith(".app") \
        else [str(path), *arguments]
    subprocess.Popen(command, env=env, start_new_session=True, close_fds=True)
