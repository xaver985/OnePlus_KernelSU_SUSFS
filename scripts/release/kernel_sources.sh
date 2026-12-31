#!/usr/bin/env bash
set -euo pipefail
cd downloaded-artifacts
shopt -s nullglob
kernels=(*-AnyKernel3.zip)
expected=$(jq -er 'select(type == "array") | length' matrix.json)
if [[ ${#kernels[@]} == 0 || ${#kernels[@]} != "$expected" ]]; then
  echo "::error::Expected $expected kernel ZIPs, found ${#kernels[@]}"
  exit 1
fi

if [[ "$1" == match ]]; then
  # List once for the whole matrix. Only accept one unexpired match in this run.
  sources=$(gh api --paginate "repos/$GH_REPO/actions/runs/$GITHUB_RUN_ID/artifacts?per_page=100" \
    --jq '.artifacts[] | select(.expired == false) | [.name, .id] | @tsv')
  for kernel in "${kernels[@]}"; do
    name="${kernel%-AnyKernel3.zip}-Source"
    id=$(awk -F '\t' -v name="$name" '$1 == name { print $2 }' <<< "$sources")
    if [[ ! "$id" =~ ^[0-9]+$ ]]; then
      echo "::error::Missing or ambiguous source artifact for $kernel"
      exit 1
    fi
    printf '%s\n' "$id" > "$kernel.id"
  done
elif [[ "$1" == upload ]]; then
  for kernel in "${kernels[@]}"; do
    id=$(< "$kernel.id")
    [[ "$id" =~ ^[0-9]+$ ]] || exit 1
    source="${kernel%-AnyKernel3.zip}-Source.tar.gz"
    tmp=$(mktemp -d)
    trap 'rm -rf -- "$tmp"' EXIT
    gh api "repos/$GH_REPO/actions/artifacts/$id/zip" > "$tmp/artifact.zip"
    unzip -p "$tmp/artifact.zip" "$source" > "$tmp/$source"
    unzip -p "$tmp/artifact.zip" SHA256SUMS > "$tmp/SHA256SUMS"
    # Recompute both lines with known basenames. Never open paths from SHA256SUMS.
    sha256sum -- "$kernel" > "$tmp/expected"
    (cd "$tmp" && sha256sum -- "$source") >> "$tmp/expected"
    if [[ ! -s "$tmp/$source" ]] || ! cmp -s "$tmp/expected" "$tmp/SHA256SUMS"; then
      echo "::error::Source or kernel checksum mismatch for $kernel"
      exit 1
    fi
    gh release upload "$2" "$tmp/$source"
    rm -rf -- "$tmp"
  done
else
  exit 2
fi
