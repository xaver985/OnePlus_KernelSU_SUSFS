#!/usr/bin/env bash
set -euo pipefail
echo "::group::Collect Build stats"
IMG="${VERIFIED_IMAGE:?Missing verified kernel image}"

if [ -f "$COMMON_KERNEL_FOLDER/build.log" ]; then
  WARNINGS_COUNT="$(grep -ciE '\bwarning:' "$COMMON_KERNEL_FOLDER/build.log" || true)"
  [ -n "$WARNINGS_COUNT" ] || WARNINGS_COUNT="0"
else
  WARNINGS_COUNT="0"
fi

if [ ! -f "$IMG" ]; then
  echo "::error::Kernel Image not found at: $IMG"
  exit 1
fi

if ! file -b "$IMG" | grep -qi 'ARM64'; then
  echo "::error::Image is not ARM64 format"
  file "$IMG"
  exit 1
fi

IMG_SIZE=$(stat -c %s "$IMG")
MIN_SIZE=6102400
if [ "$IMG_SIZE" -lt "$MIN_SIZE" ]; then
  echo "::error::Image size too small: $(numfmt --to=iec-i --suffix=B "$IMG_SIZE")"
  exit 1
fi

IMG_SHA256=$(sha256sum "$IMG" | awk '{print $1}')
if [[ "$IMG_SHA256" != "${VERIFIED_SHA256:?Missing verified image digest}" ]]; then
  echo "::error::Kernel Image changed after configuration validation"
  exit 1
fi
BUILD_TIME="${BUILD_TIME:-0}"

KERNEL_UNAME=$(strings "$IMG" | grep -E 'Linux version.*#' | tail -n1)
echo "Kernel Uname: $KERNEL_UNAME"
echo "KERNEL_UNAME=$KERNEL_UNAME" >> "$GITHUB_ENV"

printf 'warnings_count=%s\n' "$WARNINGS_COUNT" >> "$GITHUB_OUTPUT"
printf 'image_path=%s\n' "$IMG" >> "$GITHUB_OUTPUT"
printf 'image_sha256=%s\n' "$IMG_SHA256" >> "$GITHUB_OUTPUT"
printf 'build_time=%s\n' "$BUILD_TIME" >> "$GITHUB_OUTPUT"

echo "✅ Validation passed:"
echo "   - Warnings: $WARNINGS_COUNT"
echo "   - Image size: $(numfmt --to=iec-i --suffix=B "$IMG_SIZE")"
echo "   - SHA256: $IMG_SHA256"
echo "   - Build time: ${BUILD_TIME}s"
echo "::endgroup::"
