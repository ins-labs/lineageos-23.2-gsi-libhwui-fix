#!/usr/bin/env bash
# Flip one byte in /system/lib64/libhwui.so inside an ext4 GSI image, so that
# Android 16's hwui stops asking the kernel for F_SEAL_FUTURE_WRITE on the
# memfd it uses to parcel bitmaps. Kernels older than 6.7 refuse that seal
# (kernel bugzilla 217238), and Android 16 QPR's hwui creates the memfd itself
# instead of going through libcutils/ashmem, so the old safety probe no longer
# covers this path. Symptom on a 4.9 kernel: Settings crashes when an immutable
# bitmap is parceled (for example assigning a user profile photo).
#
# The instruction patched here is `mov w8, #0x16` (F_SEAL_GROW|F_SEAL_SHRINK|
# F_SEAL_FUTURE_WRITE). Its imm16 low byte is 0x02 and becomes 0x00, which makes
# it `mov w8, #6` (F_SEAL_GROW|F_SEAL_SHRINK), a seal a 4.9 kernel accepts.
# Nothing else changes.
#
# Usage:  ./patch-libhwui-seal.sh system.img
#         ./patch-libhwui-seal.sh --derive system.img
# Needs:  debugfs (e2fsprogs), sha256sum, od, python3. Runs as an ordinary user,
#         no mount. The image is patched in place; keep a copy of the original.
#
# Two modes:
#
#   default   The v2026.05.24 build this patch was written for. The library must
#             hash to ORIG_SHA and the target offset is the constant below.
#   --derive  Any build of the same GSI. The target is located in the image's own
#             library by its instruction sequence (scripts/libhwui-seal-target.py),
#             which has to match exactly once, and the before/after hashes are
#             taken from this image instead of being compared with constants.
#             The count of bare `mov w8, #0x16` instructions has to stay inside a
#             band around the 46 this library has, so a library that is not this
#             library at all stops the run instead of being patched.
#             Prints `derived: KEY=value` lines for the build log.
#
# Both modes finish by re-reading the instruction from the patched image and
# checking it is `mov w8, #6` followed by the untouched `mov w9, #6`, so a write
# to the wrong place cannot pass as success.

set -euo pipefail

DERIVE=0
if [ "${1:-}" = "--derive" ]; then
  DERIVE=1
  shift
fi

IMG=${1:?usage: $0 [--derive] <system.img>}
LIB_PATH=/system/lib64/libhwui.so
ORIG_SHA=40524b354fe4c14e42a2580dda763d0a9616d7f18f50f247d2e4404830e4ca58
PATCHED_SHA=14129cc56abdfc300ecfd264a393fdb277a67b26dbffb6818694d913b6b6a544
TARGET=$((0x5ba21d))
# The ext4 block size is read from the image itself below; this is only the
# fallback for an image whose superblock will not report one.
BLOCK_SIZE_DEFAULT=4096
# `mov w8, #0x16` appears 46 times in the v2026.05.24 library. The band is wide
# on purpose: it only has to catch a library that is a different animal.
BARE_MIN=20
BARE_MAX=100
# after the patch: `mov w8, #6` then the untouched `mov w9, #6`
PATCHED_BYTES=c8008052c9008052

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The ext4 block size is read first, because everything below it (the library
# dump, the block map, the write) is positioned with it: an image that reports
# an impossible one has to stop here rather than be patched at a guessed offset.
# bmap speaks in filesystem blocks, so the physical offset depends on the
# image's own block size. Reading it from the superblock instead of assuming
# 4096 is what lets this patch a build formatted with 1024 or 16384.
BLOCK_SIZE=$(debugfs -R "stats" "$IMG" 2>/dev/null \
  | sed -n 's/^Block size:[[:space:]]*\([0-9][0-9]*\).*$/\1/p' | head -n 1)
case "${BLOCK_SIZE:-}" in
  ''|*[!0-9]*)
    BLOCK_SIZE=$BLOCK_SIZE_DEFAULT
    echo "warning: could not read the ext4 block size from $IMG; assuming $BLOCK_SIZE" >&2
    ;;
  *)
    if [ "$BLOCK_SIZE" -lt 1024 ] || [ "$BLOCK_SIZE" -gt 65536 ] \
      || [ $((BLOCK_SIZE & (BLOCK_SIZE - 1))) -ne 0 ]; then
      # a readable but impossible block size is not something to guess past:
      # 4096 here would send the write to the wrong block and the readback
      # would fail on an image that is fine
      echo "refusing to patch: $IMG reports an ext4 block size of $BLOCK_SIZE," >&2
      echo "which is not a plausible ext4 block size, so the physical offset" >&2
      echo "cannot be computed from it." >&2
      exit 1
    else
      echo "image ext4 block size: $BLOCK_SIZE (read from the superblock)"
    fi
    ;;
esac


debugfs -R "dump $LIB_PATH $work/libhwui.so" "$IMG" >/dev/null 2>&1

if [ "$DERIVE" = 1 ]; then
  found=$(python3 "$(dirname "$0")/scripts/libhwui-seal-target.py" "$work/libhwui.so")
  read -r TARGET ORIG_SHA BARE_COUNT <<< "$found"
  case "$TARGET$BARE_COUNT" in
    ''|*[!0-9]*)
      echo "derive failed: the target locator printed %r" >&2
      exit 1
      ;;
  esac
  if [ "$BARE_COUNT" -lt "$BARE_MIN" ] || [ "$BARE_COUNT" -gt "$BARE_MAX" ]; then
    echo "refusing to patch: the library holds $BARE_COUNT 'mov w8, #0x16' instructions," >&2
    echo "outside the $BARE_MIN-$BARE_MAX band this patch expects (v2026.05.24 has 46)." >&2
    echo "this does not look like the library this patch was written for." >&2
    exit 1
  fi
  echo "derived target: $LIB_PATH file offset $TARGET (0x$(printf '%x' "$TARGET"))"
  echo "derived source library sha256: $ORIG_SHA"
  echo "derived 'mov w8, #0x16' occurrences: $BARE_COUNT"
else
  got=$(sha256sum "$work/libhwui.so" | cut -d' ' -f1)
  if [ "$got" != "$ORIG_SHA" ]; then
    echo "refusing to patch: $LIB_PATH hashes to $got" >&2
    echo "expected $ORIG_SHA (LineageOS 23.2 v2026.05.24 vanilla-ext4 arm64)" >&2
    echo "this mode is tied to that one build; use --derive for any other." >&2
    exit 1
  fi

  byte=$(od -An -tx1 -j "$TARGET" -N 1 "$work/libhwui.so" | tr -d ' \n')
  if [ "$byte" != "02" ]; then
    echo "refusing to patch: byte at $TARGET is 0x$byte, expected 0x02" >&2
    exit 1
  fi
fi

fsblock=$((TARGET / BLOCK_SIZE))
inblock=$((TARGET % BLOCK_SIZE))
physblock=$(debugfs -R "bmap $LIB_PATH $fsblock" "$IMG" 2>/dev/null | awk '/^[0-9]+$/{print; exit}')
if [ -z "${physblock:-}" ]; then
  echo "could not map filesystem block $fsblock to a physical block" >&2
  exit 1
fi
phys=$((physblock * BLOCK_SIZE + inblock))
echo "patching $LIB_PATH at $TARGET -> image byte $phys"

dd if=/dev/zero of="$IMG" bs=1 count=1 seek="$phys" conv=notrunc status=none

debugfs -R "dump $LIB_PATH $work/patched.so" "$IMG" >/dev/null 2>&1
got=$(sha256sum "$work/patched.so" | cut -d' ' -f1)

# read the instruction back out of the image, rather than trusting the write
bytes=$(od -An -tx1 -j $((TARGET - 1)) -N 8 "$work/patched.so" | tr -d ' \n')
if [ "$bytes" != "$PATCHED_BYTES" ]; then
  echo "patch failed: the bytes at the target read $bytes, expected $PATCHED_BYTES" >&2
  echo "(expected 'mov w8, #6' followed by the untouched 'mov w9, #6')" >&2
  exit 1
fi
echo "verified at the target: $bytes"

if [ "$DERIVE" = 1 ]; then
  changed=$( (cmp -l "$work/libhwui.so" "$work/patched.so" || true) | wc -l )
  if [ "$changed" != "1" ]; then
    echo "patch failed: the library changed in $changed bytes, expected exactly 1" >&2
    exit 1
  fi
  PATCHED_SHA=$got
  echo "derived: DERIVED_TARGET=0x$(printf '%x' "$TARGET")"
  echo "derived: DERIVED_LIB_SHA_BEFORE=$ORIG_SHA"
  echo "derived: DERIVED_LIB_SHA_AFTER=$PATCHED_SHA"
  echo "ok: $LIB_PATH now hashes to $PATCHED_SHA (one byte changed)"
else
  if [ "$got" != "$PATCHED_SHA" ]; then
    echo "patch failed: patched library hashes to $got, expected $PATCHED_SHA" >&2
    exit 1
  fi
  echo "ok: $LIB_PATH now hashes to $PATCHED_SHA"
fi
