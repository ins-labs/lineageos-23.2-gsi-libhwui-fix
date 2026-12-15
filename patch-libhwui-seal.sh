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
# F_SEAL_FUTURE_WRITE) at file offset 0x5ba21c in libhwui.so. Its imm16 low
# byte sits at 0x5ba21d; 0x02 -> 0x00 makes it `mov w8, #6`
# (F_SEAL_GROW|F_SEAL_SHRINK), which a 4.9 kernel accepts. Nothing else changes.
#
# Usage:  ./patch-libhwui-seal.sh system.img
# Needs:  debugfs (e2fsprogs), sha256sum. Runs as an ordinary user, no mount.
# The image is patched in place; keep a copy of the original first.

set -euo pipefail

IMG=${1:?usage: $0 <system.img>}
LIB_PATH=/system/lib64/libhwui.so
ORIG_SHA=40524b354fe4c14e42a2580dda763d0a9616d7f18f50f247d2e4404830e4ca58
PATCHED_SHA=14129cc56abdfc300ecfd264a393fdb277a67b26dbffb6818694d913b6b6a544
TARGET=$((0x5ba21d))
BLOCK_SIZE=4096

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

debugfs -R "dump $LIB_PATH $work/libhwui.so" "$IMG" >/dev/null 2>&1
got=$(sha256sum "$work/libhwui.so" | cut -d' ' -f1)
if [ "$got" != "$ORIG_SHA" ]; then
  echo "refusing to patch: $LIB_PATH hashes to $got" >&2
  echo "expected $ORIG_SHA (LineageOS 23.2 v2026.05.24 vanilla-ext4 arm64)" >&2
  echo "this script is tied to that one build; rebuild the patch for any other." >&2
  exit 1
fi

byte=$(od -An -tx1 -j "$TARGET" -N 1 "$work/libhwui.so" | tr -d ' \n')
if [ "$byte" != "02" ]; then
  echo "refusing to patch: byte at $TARGET is 0x$byte, expected 0x02" >&2
  exit 1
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
if [ "$got" != "$PATCHED_SHA" ]; then
  echo "patch failed: patched library hashes to $got, expected $PATCHED_SHA" >&2
  exit 1
fi
echo "ok: $LIB_PATH now hashes to $PATCHED_SHA"
