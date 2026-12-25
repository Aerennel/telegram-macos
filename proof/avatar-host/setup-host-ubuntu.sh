#!/usr/bin/env bash
# Separate, fork-only disposable standard GitHub-hosted Ubuntu runner. Not for the user's own machine.
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" = true && "${GITHUB_REPOSITORY:-}" = Aerennel/telegram-macos ]] || { echo "Use only in the private CI harness on the public Aerennel fork"; exit 2; }
source /etc/os-release
[[ "$ID" = ubuntu && "$VERSION_ID" = 24.04 ]]
sudo apt-get -qq update
sudo apt-get install -y --no-install-recommends \
 ca-certificates curl git python3 python3-pil clang-18 lld-18 llvm-18 cmake ninja-build meson nasm gperf make perl pkg-config \
 libasound2-dev libpulse-dev libpipewire-0.3-dev libglib2.0-dev libgbm-dev libdrm-dev libegl-dev libgl-dev zlib1g-dev \
 libx11-dev libxcomposite-dev libxdamage-dev libxext-dev libxfixes-dev libxrandr-dev libxtst-dev libx11-xcb-dev \
 libxcb-randr0-dev libxcb-xfixes0-dev libxkbcommon-dev libxkbcommon-x11-dev libfontconfig-dev libfreetype-dev \
 libwayland-dev libssl-dev libudev-dev libdbus-1-dev mesa-vulkan-drivers fonts-dejavu-core xvfb xauth
if ! swift --version 2>/dev/null | grep -q 'Swift version 6.4.4 '; then
 p="$(mktemp -d "$RUNNER_TEMP/avatar-swift.XXXXXX")"
 curl --fail --location --silent --show-error --retry 3 'https://download.swift.org/swift-6.4.4-release/ubuntu2404/swift-6.4.4-RELEASE/swift-6.4.4-RELEASE-ubuntu24.04.tar.gz' -o "$p/swift.tgz"
 echo "d43c5cd756284117b617ffc7a2bfa262073c2777eb13c26ef5f2fc68b6e28ef6  $p/swift.tgz" | sha256sum --check
 tar xzf "$p/swift.tgz" -C "$p" --strip-components=1
 rm -- "$p/swift.tgz" # only this verified CI scratch download
 echo "$p/usr/bin" >>"$GITHUB_PATH"
 "$p/usr/bin/swift" --version
fi
rustup show active-toolchain; df -h "$RUNNER_TEMP"
