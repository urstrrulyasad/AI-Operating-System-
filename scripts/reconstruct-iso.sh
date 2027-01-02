#!/usr/bin/env bash
set -euo pipefail
# Usage: bash reconstruct-iso.sh [parts_dir=.] [output_iso=./vision-os-amd64.iso]
fail() { echo "[reconstruct] ERROR: $*" >&2; exit 1; }
PARTS_DIR="${1:-.}"
MANIFEST="${PARTS_DIR}/ISO_PARTS_MANIFEST.txt"
PART_SUMS="${PARTS_DIR}/PART_SHA256SUMS"
for file in "$MANIFEST" "$PART_SUMS"; do
  [[ -f "$file" && ! -L "$file" && $(wc -c < "$file") -le 262144 ]] || fail "Missing or invalid metadata: $file"
done

mapfile -t manifest < "$MANIFEST"
mapfile -t sums < "$PART_SUMS"
(( ${#sums[@]} >= 1 && ${#sums[@]} <= 999 && ${#manifest[@]} == ${#sums[@]} + 2 )) || fail "Incomplete part list"
header='^# FULL_ISO_NAME=([a-zA-Z0-9][a-zA-Z0-9._-]*\.iso)$'
[[ ${manifest[0]%$'\r'} =~ $header ]] || fail "Invalid ISO filename"
ISO_NAME="${BASH_REMATCH[1]}"
header='^# FULL_ISO_SHA256=([a-f0-9]{64})$'
[[ ${manifest[1]%$'\r'} =~ $header ]] || fail "Invalid ISO checksum"
EXPECTED_FULL="${BASH_REMATCH[1]}"
OUT_ISO="${2:-./${ISO_NAME}}"
[[ ! -e "$OUT_ISO" && ! -L "$OUT_ISO" ]] || fail "Output already exists: $OUT_ISO"

# Never pass download-controlled paths straight to sha256sum -c or cat.
for i in "${!sums[@]}"; do
  printf -v part '%s.part-%03d' "$ISO_NAME" "$((i+1))"
  [[ ${manifest[i+2]%$'\r'} == "$part" ]] || fail "Missing or out-of-order part: $part"
  row="${sums[i]%$'\r'}"
  hash="${row:0:64}"
  [[ "$hash" =~ ^[a-f0-9]{64}$ && "$row" == "$hash  $part" ]] || fail "Invalid checksum row: $part"
  path="$PARTS_DIR/$part"
  [[ -f "$path" && ! -L "$path" && -s "$path" ]] || fail "Missing or invalid part: $part"
  actual="$(sha256sum < "$path")"
  [[ ${actual:0:64} == "$hash" ]] || fail "Checksum mismatch: $part"
  echo "[reconstruct] Verified $part"
done

TMP_OUT="$(mktemp -- "$OUT_ISO.assembling.XXXXXXXX")"
trap 'rm -f -- "$TMP_OUT"' EXIT
for i in "${!sums[@]}"; do
  cat -- "$PARTS_DIR/${manifest[i+2]%$'\r'}" >> "$TMP_OUT"
done
actual="$(sha256sum < "$TMP_OUT")"
[[ ${actual:0:64} == "$EXPECTED_FULL" ]] || fail "Final ISO SHA-256 mismatch"
mv -nT -- "$TMP_OUT" "$OUT_ISO"
[[ ! -e "$TMP_OUT" ]] || fail "Destination appeared during reconstruction"
echo "[reconstruct] SUCCESS -> $OUT_ISO (sha256=$EXPECTED_FULL)"
