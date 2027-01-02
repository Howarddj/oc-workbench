"""Update the OpenCore files on an EFI while keeping the user's own setup.

Only OpenCore's own programs are replaced. Themes, ACPI tables, kexts, third-party
drivers and every existing setting stay; config.plist only gains new settings and
loses ones the new version no longer knows.
"""
import copy
import datetime
import hashlib
import json
import os
import plistlib
import shutil
import ssl
import subprocess
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import plistio, system, workspace

API = "https://api.github.com/repos/acidanthera/OpenCorePkg/releases/latest"
TAG_API = "https://api.github.com/repos/acidanthera/OpenCorePkg/releases/tags/"
CA_FILES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
            "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem")
FREE_FORM = {"DeviceProperties/Add", "DeviceProperties/Delete", "NVRAM/Add", "NVRAM/Delete",
             "NVRAM/LegacySchema"}
LOADER_MARKS = (b"BS: Failed to", "EFI\\OC\\OpenCore.efi".encode("utf-16-le"))
EFIVARS = Path("/sys/firmware/efi/efivars")


@dataclass
class Release:
    version: str
    url: str
    sha256: str
    size: int


def ssl_context():
    context = ssl.create_default_context()
    cafile = next((c for c in CA_FILES if os.path.isfile(c)), None)
    if cafile:                  # the bundled Python may look for certificates elsewhere
        context.load_verify_locations(cafile)
    if system.WINDOWS or system.MACOS:      # a fresh Windows may not have GitHub's root yet
        try:
            import certifi
            context.load_verify_locations(certifi.where())
        except ImportError:
            pass
    return context


def _open(url):
    request = urllib.request.Request(url, headers={"User-Agent": "oc-workbench",
                                                   "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(request, timeout=30, context=ssl_context())


def parse_release(info, debug=False):
    suffix = "-DEBUG.zip" if debug else "-RELEASE.zip"
    for asset in info.get("assets", []):
        if asset.get("name", "").endswith(suffix):
            digest = asset.get("digest") or ""
            if not digest.startswith("sha256:"):
                raise ValueError("GitHub gave no checksum for this download, so it cannot be verified.")
            url = asset["browser_download_url"]
            if not url.startswith("https://github.com/acidanthera/OpenCorePkg/releases/download/"):
                raise ValueError("The download address is not Acidanthera's.")
            return Release(info["tag_name"], url, digest[7:], asset["size"])
    raise ValueError("The latest release has no matching download.")


def latest_release(debug=False, version=None):
    """The newest release, or the given version's."""
    with _open(TAG_API + version if version else API) as response:
        return parse_release(json.load(response), debug)


def download(release, folder, progress=None, name=None):
    target = Path(folder) / (name or f"OpenCore-{release.version}.zip")
    check, done = hashlib.sha256(), 0
    with _open(release.url) as response, open(target, "wb") as out:
        while chunk := response.read(1 << 16):
            check.update(chunk)
            out.write(chunk)
            done += len(chunk)
            if done > 200 * 1024 * 1024:
                raise ValueError("The download is far larger than OpenCore.")
            if progress:
                progress(done, release.size)
    if check.hexdigest() != release.sha256:
        target.unlink()
        raise ValueError("The download does not match its checksum and was deleted.")
    return target


def unpack(archive, folder):
    """Extract a release zip, refusing paths that escape. Returns the folder."""
    folder = Path(folder)
    with zipfile.ZipFile(archive) as zf:
        if sum(i.file_size for i in zf.infolist()) > 600 * 1024 * 1024:
            raise ValueError("The archive is too large to be an OpenCore release.")
        for info in zf.infolist():
            path = PurePosixPath(info.filename.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("The archive contains unsafe paths.")
        zf.extractall(folder)
    if not (folder / "Docs" / "Sample.plist").is_file() or not any(folder.glob("*/EFI/OC/OpenCore.efi")):
        raise ValueError("That is not an OpenCore release .zip.")
    return folder


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def machine_of(efi):
    """'X64' or 'IA32', from the PE header."""
    data = Path(efi).read_bytes()[:4096]
    offset = int.from_bytes(data[0x3C:0x40], "little")
    return "IA32" if data[offset + 4:offset + 6] == b"\x4c\x01" else "X64"


def _child(folder, name):
    """Case-insensitive lookup, as on the FAT filesystem of an ESP."""
    if folder.is_dir():
        for path in folder.iterdir():
            if path.name.lower() == name.lower():
                return path
    return None


def find_loader(oc_dir):
    boot = _child(Path(oc_dir).parent, "BOOT")
    return _child(boot, "BOOTx64.efi") if boot else None


# ---- what is installed ----
def _record_file():
    return workspace.state_dir() / "installed.json"


def ocvalidate_name():
    return "ocvalidate.exe" if system.WINDOWS else "ocvalidate" if system.MACOS else "ocvalidate.linux"


def _booted_version():
    """The opencore-version variable of the running system, or ''."""
    if system.MACOS:
        try:
            result = system.run(["nvram", "4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102:opencore-version"], timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return result.stdout.split("\t")[-1].strip().replace("%00", "") if result.returncode == 0 else ""
    for variable in EFIVARS.glob("opencore-version-4d1fda02-*"):
        try:
            return variable.read_bytes()[4:].decode("ascii", "replace").strip("\0")
        except OSError:
            continue
    return ""


def installed_version(oc_dir):
    """(version or '', how we know it)."""
    core = Path(oc_dir) / "OpenCore.efi"
    if core.is_file():
        try:
            known = json.loads(_record_file().read_text()).get(digest(core))
            if known:
                return known, "installed by this app"
        except (OSError, ValueError):
            pass
    parts = _booted_version().split("-")
    if len(parts) > 1 and parts[1].isdigit():
        return ".".join(parts[1]), "reported by the OpenCore this PC booted with"
    return "", "compare the files to find out"


# ---- config ----
def migrate(root, sample):
    """(new config, added setting paths, removed setting paths)."""
    result, added, removed = copy.deepcopy(root), [], []

    def blank(value):
        if isinstance(value, bool):
            return False
        if isinstance(value, (str, bytes, int, dict, list)):
            return type(value)()
        return value

    def walk(reference, node, path, in_list):
        for key, ref in reference.items():
            if key.startswith("#"):
                continue
            here = path + [key]
            if key not in node:
                # A new field inside an entry gets an empty value; a new setting gets the sample's.
                keep = not in_list or key in ("Arch", "Flavour", "Type", "Strategy")
                node[key] = copy.deepcopy(ref) if keep else blank(ref)
                added.append("/".join(here))
                continue
            child = node[key]
            if "/".join(p for p in here if not p.isdigit()) in FREE_FORM:
                continue
            if isinstance(ref, dict) and isinstance(child, dict):
                walk(ref, child, here, in_list)
            elif isinstance(ref, list) and isinstance(child, list) and ref and isinstance(ref[0], dict):
                for i, item in enumerate(child):
                    if isinstance(item, str) and key == "Drivers":       # very old layout
                        entry = {k: blank(v) for k, v in ref[0].items()}
                        entry.update(Path=item.lstrip("#"), Enabled=not item.startswith("#"))
                        child[i] = item = entry
                        added.append("/".join(here + [str(i)]) + " (new driver layout)")
                    if isinstance(item, dict):
                        walk(ref[0], item, here + [str(i)], True)
        # PlatformInfo has valid manual sections that Sample.plist does not list: never remove there.
        if path and path[0] != "PlatformInfo":
            for key in list(node):
                if key not in reference and not key.startswith("#"):
                    del node[key]
                    removed.append("/".join(path + [key]))

    walk(sample, result, [], False)
    return result, added, removed


# ---- planning ----
@dataclass
class Plan:
    version: str
    package: Path
    files: list = field(default_factory=list)       # [(path under EFI/, new file, old file)]
    kept: list = field(default_factory=list)
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    config_name: str = "config.plist"
    config: bytes = b""             # new config, empty when unchanged
    old_config: bytes = b""
    validation: str = ""
    valid: bool = None
    switch: str = ""                # the picker being switched to, when nothing else changes

    @property
    def empty(self):
        return not self.files and not self.config


def boot_warnings(root):
    """Reasons new or replaced files might not start."""
    warnings = []
    if root.get("Misc", {}).get("Security", {}).get("Vault", "Optional") != "Optional":
        warnings.append("Vault is on: sign the updated files again before rebooting, or "
                        "OpenCore will refuse to start.")
    try:
        state = next(EFIVARS.glob("SecureBoot-8be4df61-*")).read_bytes()
        if state[-1] == 1:
            warnings.append("UEFI Secure Boot is on: the new files must be signed with your "
                            "keys before they will start.")
    except (StopIteration, OSError, IndexError):
        pass
    return warnings


def make_plan(package, ws, version, picker=None):
    """picker: an OpenCanopy.efi to install in place of the release's own."""
    oc = ws.oc_dir
    if not (oc / "OpenCore.efi").is_file():
        raise ValueError("This folder has no OpenCore.efi to update.")
    arch = machine_of(oc / "OpenCore.efi")
    source = Path(package) / arch / "EFI"
    plan = Plan(version, Path(package), config_name=ws.name)

    def consider(relative, new, old):
        if digest(new) != digest(old):
            plan.files.append((relative, new, old))

    consider("OC/OpenCore.efi", source / "OC" / "OpenCore.efi", oc / "OpenCore.efi")
    loader = find_loader(oc)
    new_loader = _child(source / "BOOT", "BOOTx64.efi" if arch == "X64" else "BOOTIa32.efi")
    if loader and new_loader:
        if any(mark in loader.read_bytes() for mark in LOADER_MARKS):
            consider(f"BOOT/{loader.name}", new_loader, loader)
        else:
            plan.kept.append(f"EFI/BOOT/{loader.name} (not OpenCore's loader)")
    for folder in ("Drivers", "Tools"):
        current = _child(oc, folder)
        for old in sorted(current.rglob("*") if current else []):
            if old.suffix.lower() != ".efi" or old.name.startswith("."):
                continue
            new = _child(source / "OC" / folder, old.name) if old.parent == current else None
            relative = f"OC/{old.relative_to(oc).as_posix()}"
            if picker and folder == "Drivers" and old.parent == current \
                    and old.name.lower() == "opencanopy.efi":
                consider(relative, Path(picker), old)
            elif new:
                consider(relative, new, old)
            else:
                plan.kept.append(f"{relative} (not part of OpenCore)")

    plan.old_config = ws.read_config()
    root = plistio.loads(plan.old_config)
    with open(Path(package) / "Docs" / "Sample.plist", "rb") as f:
        sample = plistlib.load(f)
    new_root, plan.added, plan.removed = migrate(root, sample)
    if plan.added or plan.removed:
        plan.config = plistio.dumps(new_root)

    plan.warnings += boot_warnings(root)
    if any(r.startswith("OC/Drivers/") for r, *_ in plan.files) and not \
            any(r == "OC/OpenCore.efi" for r, *_ in plan.files):
        plan.warnings.append("OpenCore.efi already matches but some drivers do not.")
    return plan


def validate(plan):
    """Run the release's own ocvalidate on the new config."""
    tool = plan.package / "Utilities" / "ocvalidate" / ocvalidate_name()
    if not tool.is_file():
        plan.validation = "This release has no ocvalidate for this system; the config was not checked."
        return
    tool.chmod(0o755)
    with tempfile.TemporaryDirectory() as folder:
        config = Path(folder) / "config.plist"
        config.write_bytes(plan.config or plan.old_config)
        try:
            run = system.run([str(tool), str(config)])
        except (OSError, subprocess.TimeoutExpired) as error:
            plan.validation = f"ocvalidate could not run: {error}"
            return
    plan.validation = (run.stdout + run.stderr).strip().replace(str(config), plan.config_name)
    plan.valid = run.returncode == 0


def stage(plan, folder):
    """Write the new files as an EFI-shaped tree."""
    folder = Path(folder)
    for relative, new, _ in plan.files:
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(new, folder / relative)
    (folder / "OC").mkdir(parents=True, exist_ok=True)
    if plan.config:
        (folder / "OC" / plan.config_name).write_bytes(plan.config)
    return folder


def preview_copy(plan, ws, folder):
    """A full EFI as it would be after the update, for the test run. Returns its OC folder."""
    efi = Path(folder)
    shutil.copytree(ws.oc_dir, efi / "OC", copy_function=shutil.copyfile)
    loader = find_loader(ws.oc_dir)
    if loader:
        (efi / "BOOT").mkdir()
        shutil.copyfile(loader, efi / "BOOT" / loader.name)
    stage(plan, efi)
    return efi / "OC"


# ---- installing ----
def backups():
    base = workspace.state_dir() / "updates"
    return sorted((p for p in base.glob("*") if (p / "info.json").is_file()), reverse=True)


def apply(plan, ws):
    """Back up what will change, then install. Returns the backup folder."""
    if ws.read_config() != plan.old_config:
        raise ValueError("config.plist changed since the update was prepared. Check again.")
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = workspace.state_dir() / "updates" / stamp
    for relative, _, old in plan.files:
        (backup / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(old, backup / relative)
    (backup / "OC").mkdir(parents=True, exist_ok=True)
    if not plan.switch:         # rolling back a picker switch must not undo later config edits
        (backup / "OC" / plan.config_name).write_bytes(plan.old_config)
    (backup / "info.json").write_text(json.dumps({"target": str(ws.real_dir), "version": plan.version}))
    with tempfile.TemporaryDirectory() as temp:
        staged = stage(plan, temp)
        needed = sum(p.stat().st_size for p in staged.rglob("*") if p.is_file())
        try:
            free = shutil.disk_usage(ws.real_dir).free
        except OSError:
            free = None
        if free is not None and free < needed + (1 << 20):
            raise ValueError("There is not enough free space on the EFI partition.")
        try:
            ws.install_tree(staged)
        except Exception as error:
            raise RuntimeError(f"The update stopped part way: {error}\nUse “Roll Back” to restore "
                               "the previous files.") from error
    core = ws.oc_dir / "OpenCore.efi"
    try:
        record = json.loads(_record_file().read_text())
    except (OSError, ValueError):
        record = {}
    record[digest(core)] = plan.version
    _record_file().write_text(json.dumps(record))
    return backup


def roll_back(ws):
    """Restore the files replaced by the latest update of this EFI."""
    for backup in backups():
        if json.loads((backup / "info.json").read_text())["target"] == str(ws.real_dir):
            ws.install_tree(backup)
            (backup / "info.json").rename(backup / "restored.json")
            return backup
    raise ValueError("There is no update of this EFI to roll back.")
