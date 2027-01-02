"""Where the config lives on disk, with backups and privileged writes when needed."""
import datetime
import os
import shutil
import tempfile
from pathlib import Path

from . import system


def state_dir():
    """Where backups are kept."""
    base = os.environ.get("XDG_STATE_HOME")
    if not base and system.WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
    elif not base and system.MACOS:
        base = Path.home() / "Library/Application Support"
    return Path(base or Path.home() / ".local/state") / "oc-workbench"


def find_config(path):
    """Accept a config.plist, an OC folder, an EFI folder or a mounted partition."""
    path = Path(path)
    if path.suffix.lower() == ".plist":
        return path
    for candidate in ("config.plist", "OC/config.plist", "EFI/OC/config.plist"):
        try:
            # os.stat, not Path.is_file(): a permission error must not look like "not there".
            os.stat(path / candidate)
            return path / candidate
        except (FileNotFoundError, NotADirectoryError):
            pass
    raise FileNotFoundError(f"No config.plist found under {path}")


class Workspace:
    """oc_dir is where we read; real_dir is where changes must end up.

    They differ when the ESP is only readable by root: we then work on a copy
    and push each change back as root (pkexec, or the macOS password prompt).
    """

    def __init__(self, path):
        self._temp = None
        path = Path(path).absolute()
        try:
            config = find_config(path)
            config.read_bytes()
            self.real_dir = self.oc_dir = config.parent
            self.name = config.name
            list(self.oc_dir.iterdir())
        except PermissionError:
            self._open_privileged(path)

    def _open_privileged(self, path):
        if system.WINDOWS:
            system.run_root("")         # explains how to get the rights
        self._temp = tempfile.TemporaryDirectory(prefix="ocwb-")
        staged = Path(self._temp.name) / "OC"
        is_file = path.suffix.lower() == ".plist"
        system.run_root(
            'if [ "$4" = 1 ]; then src=$(dirname -- "$1"); else src=$1\n'
            ' for c in "$1/EFI/OC" "$1/OC" "$1"; do [ -f "$c/config.plist" ] && { src=$c; break; }; done; fi\n'
            '[ -f "$src/config.plist" ] || [ "$4" = 1 ] || { echo "No config.plist found there" >&2; exit 3; }\n'
            'cp -R -- "$src" "$2"; printf %s "$src" > "$2.src"; chown -R "$3" "$2" "$2.src"\n'
            # The test run also needs the loader that sits next to the OC folder.
            'boot=$(dirname -- "$src")/BOOT/BOOTx64.efi\n'
            'if [ "$4" != 1 ] && [ -f "$boot" ]; then d=$(dirname -- "$2")/BOOT; mkdir -p -- "$d";'
            ' cp -- "$boot" "$d/"; chown -R "$3" "$d"; fi',
            path, staged, f"{os.getuid()}:{os.getgid()}", int(is_file))
        self.real_dir = Path(Path(f"{staged}.src").read_text())
        self.oc_dir = staged
        self.name = path.name if is_file else "config.plist"
        find_config(staged / self.name)

    @property
    def privileged(self):
        return self.oc_dir != self.real_dir

    @property
    def config_path(self):
        return self.oc_dir / self.name

    @property
    def display_path(self):
        return str(self.real_dir / self.name)

    def read_config(self):
        return self.config_path.read_bytes()

    # ---- writing ----
    def _needs_root(self):
        return self.privileged or not os.access(self.real_dir, os.W_OK)

    def backup_config(self):
        folder = state_dir() / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = folder / f"{stamp}-{self.name}"
        shutil.copy2(self.config_path, target, follow_symlinks=True)
        for old in sorted(folder.glob("*.plist"))[:-50]:
            old.unlink()
        return target

    def save_config(self, data):
        backup = self.backup_config() if self.config_path.exists() else None
        self.put_file(self.name, data)
        return backup

    def put_file(self, relative, data):
        """Atomically write one file inside the OC folder."""
        real = self.real_dir / relative
        if not self._needs_root():
            real.parent.mkdir(parents=True, exist_ok=True)
            handle, temp = tempfile.mkstemp(dir=real.parent, prefix=".ocwb-")
            try:
                with os.fdopen(handle, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp, real)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        else:
            with tempfile.NamedTemporaryFile() as f:
                f.write(data)
                f.flush()
                system.run_root('mkdir -p -- "$(dirname -- "$2")"; cp -- "$1" "$2.ocwb-new"; '
                                'mv -f -- "$2.ocwb-new" "$2"; sync', f.name, real)
        if self.privileged:
            local = self.oc_dir / relative
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)

    def put_tree(self, source, relative):
        """Copy a folder into the OC folder, merging over what is there."""
        source = Path(source)
        real = self.real_dir / relative
        if not self._needs_root():
            shutil.copytree(source, real, dirs_exist_ok=True, copy_function=shutil.copyfile)
        else:
            system.run_root('mkdir -p -- "$2"; cp -R -- "$1/." "$2/"; sync', source, real)
        if self.privileged:
            shutil.copytree(source, self.oc_dir / relative, dirs_exist_ok=True,
                            copy_function=shutil.copyfile)

    def install_tree(self, efi_tree):
        """Copy an EFI-shaped tree (OC/, BOOT/) over this EFI, asking for a password at most once."""
        efi_tree = Path(efi_tree)
        oc, boot = efi_tree / "OC", efi_tree / "BOOT"

        def copy(base):
            if oc.is_dir():
                shutil.copytree(oc, base, dirs_exist_ok=True, copy_function=shutil.copyfile)
            if boot.is_dir():
                shutil.copytree(boot, base.parent / "BOOT", dirs_exist_ok=True,
                                copy_function=shutil.copyfile)

        loader = self.real_dir.parent / "BOOT"
        if not self._needs_root() and (not boot.is_dir() or os.access(loader, os.W_OK)):
            copy(self.real_dir)
        else:
            system.run_root('if [ -d "$1/OC" ]; then cp -R -- "$1/OC/." "$2/"; fi\n'
                            'if [ -d "$1/BOOT" ]; then d=$(dirname -- "$2")/BOOT; mkdir -p -- "$d";'
                            ' cp -R -- "$1/BOOT/." "$d/"; fi; sync', efi_tree, self.real_dir)
        if self.privileged:
            copy(self.oc_dir)

    def apply_changes(self, source, write=(), delete=()):
        """Copy the files named in write from source into the OC folder and remove those in delete.

        Paths are relative to the OC folder. Root-only partitions ask for a password once. Files
        that are removed, and a config.plist that is replaced, are kept in the backup folder.
        """
        source, write, delete = Path(source), list(write), list(delete)
        for relative in write + delete:
            path = Path(relative)
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError(f"Unsafe path: {relative}")
        if not write and not delete:
            return None
        needed = sum((source / r).stat().st_size for r in write)
        try:
            free = shutil.disk_usage(self.real_dir).free
        except OSError:
            free = None
        if free is not None and write and free < needed + (1 << 16):
            raise ValueError("There is not enough free space on the EFI partition.")
        if self.name in write and self.config_path.exists():
            self.backup_config()
        kept = None
        if delete:
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            kept = state_dir() / "removed" / stamp
            for relative in delete:
                if (self.oc_dir / relative).is_file():
                    (kept / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(self.oc_dir / relative, kept / relative)

        def copy(base):
            for relative in write:
                target = base / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                new = target.with_name(target.name + ".ocwb-new")
                shutil.copyfile(source / relative, new)
                os.replace(new, target)
            for relative in delete:
                (base / relative).unlink(missing_ok=True)

        if not self._needs_root():
            copy(self.real_dir)
        else:
            system.run_root(
                'src=$1; dst=$2; n=$3; shift 3\n'
                'while [ "$n" -gt 0 ]; do mkdir -p -- "$(dirname -- "$dst/$1")"\n'
                ' cp -- "$src/$1" "$dst/$1.ocwb-new"; mv -f -- "$dst/$1.ocwb-new" "$dst/$1"\n'
                ' shift; n=$((n-1)); done\n'
                'for f in "$@"; do rm -f -- "$dst/$f"; done; sync',
                source, self.real_dir, len(write), *write, *delete)
        if self.privileged:
            copy(self.oc_dir)
        return kept

    def remove(self, relative):
        """Delete a file or folder, keeping a copy in the backup folder."""
        local = self.oc_dir / relative
        if not local.exists():
            return None
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        keep = state_dir() / "removed" / stamp / local.name
        keep.parent.mkdir(parents=True, exist_ok=True)
        if local.is_dir():
            shutil.copytree(local, keep, copy_function=shutil.copyfile)
        else:
            shutil.copyfile(local, keep)
        if not self._needs_root():
            target = self.real_dir / relative
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        else:
            system.run_root('rm -rf -- "$1"; sync', self.real_dir / relative)
        if self.privileged and local.exists():
            shutil.rmtree(local) if local.is_dir() else local.unlink()
        return keep
