#!/bin/bash
# Turn dist/oc-workbench into release files in dist/release/.
# Each format is built when its tool is available: dpkg-deb, rpmbuild, bsdtar+zstd, appimagetool.
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
bin=$root/dist/oc-workbench
[ -x "$bin" ] || { echo "Run packaging/build.sh first."; exit 1; }
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ocwb/__init__.py)
arch=$(uname -m)
case $arch in
  x86_64) debarch=amd64; glibc=2.28 ;;
  aarch64) debarch=arm64; glibc=2.39 ;;   # Qt's ARM builds need a newer system
  *) echo "Unsupported architecture $arch"; exit 1 ;;
esac
out=$root/dist/release
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
rm -rf "$out"; mkdir -p "$out"
url=https://github.com/Howarddj/oc-workbench
summary="OpenCore config.plist and theme editor"

# Shared /usr tree
tree=$work/tree
install -Dm755 "$bin" "$tree/usr/bin/oc-workbench"
install -Dm644 packaging/oc-workbench.desktop "$tree/usr/share/applications/oc-workbench.desktop"
install -Dm644 packaging/oc-workbench.svg "$tree/usr/share/icons/hicolor/scalable/apps/oc-workbench.svg"
install -Dm644 ocwb/data/OpenCore-LICENSE.txt "$tree/usr/share/licenses/oc-workbench/OpenCore-LICENSE.txt"

# 1. Portable tarball
portable=$work/portable/oc-workbench-$version
mkdir -p "$portable/packaging"
cp "$bin" install.sh README.md "$portable/"
cp packaging/oc-workbench.desktop packaging/oc-workbench.svg "$portable/packaging/"
tar -C "$work/portable" -czf "$out/oc-workbench-$version-$arch.tar.gz" "oc-workbench-$version"

# 2. Debian / Ubuntu / Mint / Pop!_OS
if command -v dpkg-deb >/dev/null; then
  deb=$work/deb; cp -a "$tree" "$deb"; mkdir -p "$deb/DEBIAN"
  cat > "$deb/DEBIAN/control" <<EOF
Package: oc-workbench
Version: $version
Architecture: $debarch
Maintainer: Howarddj <Howarddj@users.noreply.github.com>
Installed-Size: $(du -sk "$deb/usr" | cut -f1)
Depends: libc6 (>= $glibc), libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-image0, libxcb-render-util0, libxcb-shape0, libxcb-xkb1, libxkbcommon0, libxkbcommon-x11-0, libwayland-client0, libwayland-cursor0, libegl1, libgl1, libfontconfig1, libfreetype6, libglib2.0-0 | libglib2.0-0t64, libdbus-1-3, libzstd1
Recommends: pkexec | policykit-1, udisks2, libglib2.0-bin
Suggests: qemu-system-x86, ovmf
Section: utils
Priority: optional
Homepage: $url
Description: $summary
 Edit every OpenCore setting, manage OpenCanopy themes and preview the boot picker.
EOF
  dpkg-deb --root-owner-group --build "$deb" "$out/oc-workbench_${version}_${debarch}.deb" >/dev/null
fi

# 3. Fedora / openSUSE / RHEL
if command -v rpmbuild >/dev/null; then
  requires=""
  for lib in xcb-cursor.so.0 xcb-icccm.so.4 xcb-keysyms.so.1 xcb-image.so.0 xcb-render-util.so.0 \
             xkbcommon.so.0 xkbcommon-x11.so.0 wayland-client.so.0 wayland-cursor.so.0 \
             EGL.so.1 GL.so.1 fontconfig.so.1; do
    requires+="Requires: lib$lib()(64bit)"$'\n'
  done
  cat > "$work/oc-workbench.spec" <<EOF
# The program carries its own data appended to the executable: never strip it.
%global __os_install_post %{nil}
%global debug_package %{nil}
%global _build_id_links none
Name: oc-workbench
Version: $version
Release: 1
Summary: $summary
License: BSD-3-Clause AND LGPL-3.0-only
URL: $url
AutoReqProv: no
Suggests: qemu-system-x86
Suggests: edk2-ovmf
$requires
%description
Edit every OpenCore setting, manage OpenCanopy themes and preview the boot picker.

%install
cp -a "$tree/." "%{buildroot}/"

%files
/usr/bin/oc-workbench
/usr/share/applications/oc-workbench.desktop
/usr/share/icons/hicolor/scalable/apps/oc-workbench.svg
%license /usr/share/licenses/oc-workbench/OpenCore-LICENSE.txt
EOF
  rpmbuild -bb --nodeps --define "_topdir $work/rpm" --define "_rpmdir $out" \
    --define "_rpmfilename %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}.rpm" "$work/oc-workbench.spec" >"$work/rpm.log" 2>&1 \
    || { cat "$work/rpm.log"; exit 1; }
fi

# 4. Arch / Manjaro / EndeavourOS
if command -v bsdtar >/dev/null && command -v zstd >/dev/null; then
  pkg=$work/arch; cp -a "$tree" "$pkg"
  {
    printf 'pkgname = oc-workbench\npkgbase = oc-workbench\npkgver = %s-1\n' "$version"
    printf 'pkgdesc = %s\nurl = %s\n' "$summary" "$url"
    printf 'builddate = %s\npackager = Howarddj\n' "$(date +%s)"
    printf 'size = %s\narch = %s\nlicense = BSD-3-Clause\nlicense = LGPL-3.0-only\n' "$(du -sb "$pkg/usr" | cut -f1)" "$arch"
    printf 'depend = %s\n' xcb-util-cursor xcb-util-wm xcb-util-keysyms xcb-util-image \
      xcb-util-renderutil libxkbcommon-x11 libglvnd fontconfig freetype2 glib2 dbus wayland zstd
    printf 'optdepend = %s\n' 'polkit: edit root-only EFI partitions' 'udisks2: mount EFI partitions' \
      'qemu-desktop: test run in a virtual machine' 'edk2-ovmf: firmware for the test run'
  } > "$pkg/.PKGINFO"
  (cd "$pkg"
   bsdtar --uid 0 --gid 0 -czf .MTREE --format=mtree \
     --options='!all,use-set,type,uid,gid,mode,time,size,sha256' .PKGINFO usr
   bsdtar --uid 0 --gid 0 --uname root --gname root -cf - .MTREE .PKGINFO usr \
     | zstd -q -19 -o "$out/oc-workbench-$version-1-$arch.pkg.tar.zst")
fi

# 5. AppImage
if command -v appimagetool >/dev/null; then
  app=$work/AppDir; cp -a "$tree" "$app"
  cp packaging/oc-workbench.desktop packaging/oc-workbench.svg "$app/"
  ln -s usr/bin/oc-workbench "$app/AppRun"
  ARCH=$arch APPIMAGE_EXTRACT_AND_RUN=1 appimagetool "$app" "$out/oc-workbench-$version-$arch.AppImage"
else
  echo "appimagetool not found: skipping the AppImage (the GitHub workflow builds it)."
fi

(cd "$out" && sha256sum -- * > SHA256SUMS)
ls -lh "$out"
