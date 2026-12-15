#!/usr/bin/env bash
set -euo pipefail

mkdir -p npm/dist
cp zipapp/oo npm/dist/oo.pyz
version=$(node -p "require('./npm/package.json').version")
archive="openorange-$version.tgz"
(cd npm && npm pack --offline --ignore-scripts && shasum -a 256 "$archive" > "$archive.sha256")

# Verify the actual release tarball, including npm's bin links and bundled CLI.
prefix=$(mktemp -d)
trap 'rm -rf "$prefix"' EXIT
npm install --global --prefix "$prefix" --offline --ignore-scripts "./npm/$archive"
cmp zipapp/oo "$prefix/lib/node_modules/openorange/dist/oo.pyz"
reported=$("$prefix/bin/oo" --version)
test "$reported" = "oo $version"
"$prefix/bin/oo" skill list >/dev/null
