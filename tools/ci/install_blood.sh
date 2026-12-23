#!/usr/bin/env bash
# Installs the pinned Blood compiler and the Clang it links with, for CI only.
#
# Works on the GitHub Ubuntu runners and in the manylinux_2_28 images. Prints the
# directory to put on PATH as its last line.
set -euo pipefail

version=0.0.19
case "$(uname -m)" in
  x86_64)
    host=linux-x86_64
    sha256=1ed9c1a22f26a5de04901a0cd2ac4e5dc86fc74dc1151231d30cc01f88a1b9c8
    ;;
  aarch64)
    host=linux-arm64
    sha256=248d179c4d42c238a05ab8508b5de2c9ee32782290532274e8056393e46d1e90
    ;;
  *)
    echo "Blood has no compiler for $(uname -m)" >&2
    exit 1
    ;;
esac

if command -v dnf >/dev/null 2>&1; then
  dnf install -y clang lld >&2
else
  sudo apt-get update >&2
  sudo apt-get install -y --no-install-recommends clang lld >&2
fi

target="${BLOOD_ROOT:-$HOME/.blood-toolchain}/$version"
archive="$(mktemp)"
trap 'rm -f "$archive"' EXIT
curl --proto '=https' --tlsv1.2 -fsSL --retry 5 --retry-connrefused -o "$archive" \
  "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-$host.tar.gz"
echo "$sha256  $archive" | sha256sum -c - >&2
mkdir -p "$target"
tar -xzf "$archive" -C "$target"
"$target/blood" --version >&2
echo "$target"
