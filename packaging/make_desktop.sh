#!/bin/sh
# Turn the Windows or macOS build into the release download, in dist/release/.
set -e
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' ocwb/__init__.py)
rm -rf dist/release
mkdir -p dist/release
cd dist
case "$(uname -s)" in
    Darwin)
        arch=$(uname -m)
        name=oc-workbench-$version-macos-$arch.zip
        ditto -c -k --keepParent "OC Workbench.app" "release/$name"
        cd release; shasum -a 256 "$name" > "SHA256SUMS-macos-$arch" ;;
    *)
        name=oc-workbench-$version-windows-x86_64.exe
        cp oc-workbench.exe "release/$name"
        cd release; sha256sum "$name" > SHA256SUMS-windows-x86_64 ;;
esac
ls -l
