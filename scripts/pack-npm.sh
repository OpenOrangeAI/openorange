#!/usr/bin/env bash
set -euo pipefail

mkdir -p npm/dist
cp zipapp/oo npm/dist/oo.pyz
version=$(node -p "require('./npm/package.json').version")
archive="openorange-$version.tgz"
# The scoped package packs as openorangeai-openorange-<version>.tgz.
# Keep the GitHub download name stable across the registry rename.
(
  cd npm
  packed=$(npm pack --offline --ignore-scripts --silent)
  mv "$packed" "$archive"
  shasum -a 256 "$archive" > "$archive.sha256"
)

# Verify the actual release tarball, including npm's bin links and bundled CLI.
prefix=$(mktemp -d)
trap 'rm -rf "$prefix"' EXIT
npm install --global --prefix "$prefix" --offline --ignore-scripts "./npm/$archive"
cmp zipapp/oo "$prefix/lib/node_modules/@openorangeai/openorange/dist/oo.pyz"
reported=$("$prefix/bin/oo" --version)
test "$reported" = "oo $version"
test "$("$prefix/bin/openorange" --version)" = "$reported"
"$prefix/bin/oo" skill list >/dev/null
