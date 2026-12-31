#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export GITHUB_OUTPUT="$work/output" GITHUB_ENV="$work/env"
export KERNEL_PLATFORM_FOLDER="$work/platform" COMMON_KERNEL_FOLDER="$work/platform/common"
export OP_ANDROID_VERSION=android17 OP_KERNEL_VERSION=6.18
validate="$root/scripts/build/validate_kernel_image.sh"
image="$COMMON_KERNEL_FOLDER/out/arch/arm64/boot/Image"
mkdir -p "$(dirname "$image")"
export VERIFIED_IMAGE="$image" VERIFIED_SHA256

expect_rejected() {
  if env "$@" bash "$validate" > "$work/log" 2>&1; then
    echo "Unexpectedly accepted an unverified Image" >&2
    exit 1
  fi
  [[ ! -s "$GITHUB_OUTPUT" ]]
}

# The directory name contains arm64 even when the file is plain text.
printf 'invalid image\n' > "$image"
VERIFIED_SHA256=$(sha256sum "$image" | cut -d' ' -f1)
expect_rejected
grep -q 'Image is not ARM64' "$work/log"

# The arm64 Image header has its magic at byte 56.
: > "$image"
truncate -s 56 "$image"
printf 'ARM\x64\0\0\0\0Linux version 6.18.21 #1\n' >> "$image"
truncate -s 7M "$image"
VERIFIED_SHA256=$(sha256sum "$image" | cut -d' ' -f1)

# Valid stale outputs must not replace the verified path, even if the
# selected Image disappears or its contents change after verification.
for dir in "$KERNEL_PLATFORM_FOLDER/out/$OP_ANDROID_VERSION-$OP_KERNEL_VERSION/dist" \
           "$KERNEL_PLATFORM_FOLDER/bazel-bin/common/kernel_aarch64"; do
  mkdir -p "$dir"
  cp "$image" "$dir/Image"
done
expect_rejected VERIFIED_IMAGE=
expect_rejected VERIFIED_IMAGE="$work/missing"
expect_rejected VERIFIED_SHA256=
printf 'changed\n' >> "$image"
expect_rejected
grep -q 'Image changed after configuration validation' "$work/log"
truncate -s 7M "$image"
bash "$validate"
grep -Fxq "image_path=$image" "$GITHUB_OUTPUT"
grep -Fxq "image_sha256=$VERIFIED_SHA256" "$GITHUB_OUTPUT"
