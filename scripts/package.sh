#!/usr/bin/env bash
# Builds what a GitHub release needs, in dist/: ng-VERSION-macos-arm64.tar.gz and its SHA256SUMS.
# install.sh downloads exactly these two files.
set -euo pipefail
cd "$(dirname "$0")/.."

version="$(sed -nE 's/^    version: "([^"]+)"$/\1/p' package.blood)"
toolchain="$(dirname "$(realpath "$(command -v blood)")")"
name="ng-$version-macos-arm64"

rm -rf "dist/$name" "dist/$name.tar.gz" dist/SHA256SUMS
mkdir -p "dist/$name/licenses"
blood build ng.main -o "dist/$name/ng"
if [ "$("dist/$name/ng" --version)" != "ng $version" ]; then
    echo "package.blood says $version, but the program says $("dist/$name/ng" --version)" >&2
    exit 1
fi
git ls-files -z LICENSE README.md CHANGELOG.md BENCHMARKS.md docs skills | xargs -0 tar -cf - | tar -xf - -C "dist/$name"
# ng contains parts of Blood's library, and Blood's own licenses ask for these texts to travel along.
cp "$toolchain/LICENSE" "dist/$name/licenses/BLOOD-LICENSE"
cp "$toolchain/THIRD-PARTY-NOTICES.md" "$toolchain/UNICODE-LICENSE.txt" "dist/$name/licenses/"

# Without these options the archive would carry the builder's user name and macOS file attributes.
COPYFILE_DISABLE=1 tar --uid 0 --gid 0 --uname "" --gname "" --no-xattrs --no-mac-metadata -czf "dist/$name.tar.gz" -C dist "$name"
(cd dist && shasum -a 256 "$name.tar.gz" >SHA256SUMS)
rm -rf "dist/$name"
cat dist/SHA256SUMS
