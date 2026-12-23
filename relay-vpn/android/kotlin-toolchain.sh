#!/usr/bin/env bash
# Extract a verified compiler and its matching JVM standard library into the caller's temporary directory.
set -euo pipefail
cd -- "$(dirname -- "$0")"
work=${1:?Pass a temporary output directory}
version=1.9.25
digest=6ab72d6144e71cbbc380b770c2ad380972548c63ab6ed4c79f11c88f2967332e
archive="build/kotlin-compiler-$version.zip"
mkdir -p build
if [[ ! -f "$archive" ]]; then
    download=$(mktemp build/.kotlin.XXXXXX)
    trap 'rm -f -- "$download"' EXIT
    curl --fail --silent --show-error --location --retry 3 --proto '=https' \
        "https://github.com/JetBrains/kotlin/releases/download/v$version/kotlin-compiler-$version.zip" -o "$download"
    echo "$digest  $download" | sha256sum -c -
    mv -- "$download" "$archive"
fi
echo "$digest  $archive" | sha256sum -c -
unzip -q "$archive" -d "$work"
