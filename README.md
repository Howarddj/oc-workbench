# OC Workbench

Edit OpenCore's `config.plist` and OpenCanopy themes on Linux, Windows and macOS.
Settings help and templates match **OpenCore 1.0.8**.

## Install
Pick the file for your distro from the Releases page (or the workflow's artifacts).

| Distro | File | Install |
|---|---|---|
| Arch, Manjaro, EndeavourOS | `.pkg.tar.zst` | `sudo pacman -U oc-workbench-*.pkg.tar.zst` |
| Debian, Ubuntu, Mint | `.deb` | `sudo apt install ./oc-workbench_*.deb` |
| Fedora | `.rpm` | `sudo dnf install ./oc-workbench-*.rpm` |
| openSUSE | `.rpm` | `sudo zypper install ./oc-workbench-*.rpm` |
| Any | `.AppImage` | `chmod +x *.AppImage && ./oc-workbench-*.AppImage` |
| Any | `.tar.gz` | unpack, then `./install.sh` (your user only, no root; `--uninstall` removes it) |

x86_64 needs glibc 2.28 or newer. aarch64 needs glibc 2.39 or newer.
There is no Flatpak: its sandbox gets in the way of mounting and writing EFI partitions.

### Windows and macOS

| System | File | Install |
|---|---|---|
| Windows 10 and 11 (x86_64) | `-windows-x86_64.exe` | just run it |
| macOS 12 or newer, Apple silicon | `-macos-arm64.zip` | unpack, move *OC Workbench* to Applications |
| macOS 12 or newer, Intel | `-macos-x86_64.zip` | the same |

The builds are not code-signed. The first time, Windows SmartScreen needs **More info → Run anyway**, and
macOS needs **System Settings → Privacy & Security → Open Anyway**.

**EFI partitions:** *Open → Find EFI Partitions* on Windows restarts the app as administrator and gives the
partition a drive letter until you quit. On macOS you are asked for your password to mount and to write.

**Test run:** install QEMU (`winget install SoftwareFreedomConservancy.QEMU`, or `brew install qemu`). It
brings its own firmware. It is slower than on Linux except on Intel Macs. The l5prgbd service is Linux only.

## Build
    packaging/build.sh           # the program, in dist/oc-workbench (needs uv)
    packaging/make_packages.sh   # Linux packages, in dist/release/
    packaging/make_desktop.sh    # Windows .exe or macOS .zip, in dist/release/

Pushing to `main` builds every system on GitHub. Pushing a tag such as `v1.3.0`
also publishes a release.

If it does not start on an X11 session, install the one library desktops sometimes lack:

| Distro | Command |
|---|---|
| Arch | `sudo pacman -S xcb-util-cursor` |
| Ubuntu / Debian | `sudo apt install libxcb-cursor0` |
| Fedora | `sudo dnf install xcb-util-cursor` |
| openSUSE | `sudo zypper install libxcb-cursor0` |

**Alpine / musl, NixOS, ARM:** the prebuilt program is not for these. Run from source with your
distro's PySide6 (Arch: `pacman -S pyside6`) using `./run.sh`, or build with `packaging/build.sh`.

## Using it
* **Open** → *Find EFI Partitions* mounts and opens your ESP. If it is root-only you are asked for
  your password to read it and again when writing.
* **Edit**: tick booleans in the list, edit other values on the right. Right-click for add, rename,
  duplicate, move, copy/paste XML. *Ctrl+F* searches names and values.
* **Snapshot** syncs ACPI, Kexts, Drivers and Tools entries with the files present. You see the
  list of changes before they are applied.
* **Validate** runs `ocvalidate` from your OpenCore release (you are asked for it the first time).
* **Themes**: import, apply, duplicate, export, delete, set the background colour.

  **Preview Boot Screen** draws the theme the way the picker lays it out. **Preview a Theme File**
  does the same for a `.zip` before you import it.
* **Theme Studio**: open a theme `.zip`, or read the themes on your EFI partition. Replace or drop
  in icons, tint, brighten or fade them, set a background picture or colour, and watch the preview
  update. Nothing is written until you press *Save to EFI*, *Install into EFI* or *Export .zip*.
* **Convert Images** (☰ menu or the studio): turn PNG, JPEG, SVG and other pictures into `.icns`
  icons and backgrounds with the sizes OpenCanopy accepts.
* **Theme checker**: the studio lists anything OpenCore would reject (missing, damaged, renamed or
  wrongly sized icons) and can fix most of it. Fixes wait for *Save*, like other edits.
* **Update OpenCore**: see below.
* **Test Run** (*F6*, or *Test in Virtual Machine* in the studio): boots your own OpenCore with
  your unsaved settings and theme in QEMU, inside the app.

## Updating OpenCore
*Update OpenCore* looks up Acidanthera's latest release, checks the download against GitHub's
SHA-256 and shows exactly what will change. You can also pick a release `.zip` you downloaded
(only use official ones: its `ocvalidate` is run on your computer).

* Replaced: `OpenCore.efi`, OpenCore's `BOOTx64.efi`, and drivers and tools that ship with it.
* Kept: themes, ACPI, kexts, other drivers and tools, and your settings. Kexts are not updated.
* `config.plist` only gains new settings (with the values from `Sample.plist`, so read the list)
  and loses obsolete ones. `ocvalidate` then checks it.
* **Boot picker**: choose *Standard* or *Modded* (the tools drawer and boot options menu from\n  [Howarddj/OpenCorePkg](https://github.com/Howarddj/OpenCorePkg)). *Switch Picker Only* replaces just\n  `OpenCanopy.efi`. Updates keep your choice, and wait if the modded build for a new version is missing.\n* *Test in VM* boots the updated copy first. *Install* backs up what it replaces, and
  *Roll Back* restores it. Rolling back needs a running system, so keep a bootable USB too.

## Installed tools

The **Installed Tools** tab lists what is in `EFI/OC/Tools` and what `Misc → Tools` points to. You can
disable a tool (it leaves the boot picker), enable it again, or delete its file and entry. Deleted files
and the previous config.plist are kept in the backup folder (see *Good to know*).

## Custom EFI tools

The **Custom EFI Tools** tab installs, updates and removes Partition Manager, Keyboard RGB and Boot
Option Manager from their GitHub releases, checking SHA-256 sums. It was taken from
[opencore-tools-installer](https://github.com/Howarddj/opencore-tools-installer).

## Updating OC Workbench

The app looks for a new release when it starts (turn that off in the menu), or use
☰ → **Check for App Updates…**. It verifies the download's SHA-256 and updates the way it was installed:
pacman, apt, dnf/zypper, AppImage a plain binary, the Windows `.exe` or the macOS app. A copy run from source is updated with `git pull`.

## Modded boot picker

When the EFI's `OpenCanopy.efi` is the modded one from
[Howarddj/OpenCorePkg](https://github.com/Howarddj/OpenCorePkg), the theme previews draw its layout: drives
in the middle, tools in a drawer at the lower right and the boot options menu. Theme Studio has a
**Boot picker** box to compare it with the standard layout. The test run always boots the picker that is
on the EFI.

## Test run
It needs QEMU and the OVMF firmware:

| Distro | Command |
|---|---|
| Arch | `sudo pacman -S qemu-desktop edk2-ovmf` |
| Ubuntu / Debian | `sudo apt install qemu-system-x86 ovmf` |
| Fedora | `sudo dnf install qemu-system-x86 edk2-ovmf` |
| openSUSE | `sudo zypper install qemu-x86 qemu-ovmf-x86_64` |

It works on a temporary copy and changes these settings there so it can start in a VM: `Vault`,
`ScanPolicy`, `SecureBootModel`, `ShowPicker`, `Timeout`, the log `Target` and, unless you choose
*As configured*, `Resolution`. It shows the picker, theme, drivers and tools for real. It cannot
test ACPI patches, kexts, device properties or whether macOS boots on your hardware. The systems
in the list are empty stand-ins. It needs an x86_64 computer to be quick.

* The **☰** menu has Light / Dark / Follow System.

## Good to know
* **Keep a bootable USB with a working EFI before changing the one you boot from.**
* Every save backs up the previous config to `backups` in the backup folder (last 50):
  `~/.local/state/oc-workbench` on Linux, `%LOCALAPPDATA%\oc-workbench` on Windows and
  `~/Library/Application Support/oc-workbench` on macOS.
* XML comments (`<!-- -->`) are not kept. `#WARNING` keys and `Comment` fields are.
* Imports and deletions on the Themes page are written immediately; config changes wait for **Save**.
* A vaulted EFI must be re-signed after any change.

## Licences
OpenCore sample and documentation text: BSD-3-Clause, Acidanthera (`ocwb/data/OpenCore-LICENSE.txt`).
Qt for Python: LGPLv3.
