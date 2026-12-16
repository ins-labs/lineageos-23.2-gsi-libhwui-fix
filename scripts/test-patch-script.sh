#!/usr/bin/env bash
# End-to-end test of patch-libhwui-seal.sh on small ext4 images built here.
#
#   bash scripts/test-patch-script.sh
#
# The patch script maps a file offset inside libhwui.so to a byte of the ext4
# image through the filesystem's own block size. Assuming 4096 is right for the
# image this was written for and wrong for any other, and the failure is quiet:
# the write lands in the wrong block, the readback catches it and the run dies
# on an image it could have patched. So this builds one image with 4096-byte
# blocks and one with 1024-byte blocks, patches both, and checks that the byte
# that changed is the one the locator named.
#
# Needs e2fsprogs (mke2fs, debugfs) and python3; skips with exit 0 if missing.

set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
patch_script="$here/../patch-libhwui-seal.sh"

for tool in mke2fs debugfs python3 sha256sum od cmp; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "FAIL: $tool is not installed, so the image cases cannot run."
    echo "      a skip here is not a pass: the block-size path would go untested."
    exit 1
  fi
done

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# A stand-in library: a real ELF64 AArch64 shared object carrying the sequence
# exactly once, built by the locator's own test fixture so the two cannot drift.
python3 - "$here" "$tmp/libhwui.so" <<'PY'
import importlib.util, os, sys
here, out = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location(
    "fixture", os.path.join(here, "test-libhwui-seal-target.py")
)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
code, sites = fixture.library(1)
with open(out, "wb") as handle:
    handle.write(fixture.elf(code))
PY
target=$(python3 - "$here" "$tmp/libhwui.so" <<'PY'
import importlib.util, os, sys
here, path = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location(
    "fixture", os.path.join(here, "test-libhwui-seal-target.py")
)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
target, _bare = fixture.seal_target.locate(open(path, "rb").read())
print(target)
PY
)
echo "fixture library: target byte $target"

failures=0
passed=0
for block_size in 4096 1024 16384; do
  root="$tmp/root-$block_size"
  mkdir -p "$root/system/lib64"
  cp "$tmp/libhwui.so" "$root/system/lib64/libhwui.so"
  image="$tmp/system-$block_size.img"
  blocks=$((16 * 1024 * 1024 / block_size))
  if ! mke2fs -q -F -t ext4 -b "$block_size" -d "$root" "$image" "$blocks" \
    >"$tmp/mke2fs.log" 2>&1; then
    echo "FAIL  block size $block_size: mke2fs could not make the image"
    sed -n '1,5p' "$tmp/mke2fs.log"
    failures=$((failures + 1))
    continue
  fi

  out="$tmp/patch-$block_size.log"
  if ! bash "$patch_script" --derive "$image" >"$out" 2>&1; then
    echo "FAIL  block size $block_size: the patch script exited non-zero"
    sed -n '1,20p' "$out"
    failures=$((failures + 1))
    continue
  fi

  if ! grep -q "^image ext4 block size: $block_size" "$out"; then
    echo "FAIL  block size $block_size: the script did not report reading that block size"
    grep -i 'block size' "$out" || true
    failures=$((failures + 1))
    continue
  fi

  debugfs -R "dump /system/lib64/libhwui.so $tmp/patched-$block_size.so" "$image" >/dev/null 2>&1
  changed=$( (cmp -l "$tmp/libhwui.so" "$tmp/patched-$block_size.so" || true) | wc -l )
  where=$( (cmp -l "$tmp/libhwui.so" "$tmp/patched-$block_size.so" || true) | awk 'NR==1{print $1}' )
  after=$(od -An -tx1 -j "$((target))" -N 1 "$tmp/patched-$block_size.so" | tr -d ' \n')
  if [ "$changed" != "1" ] || [ "$where" != "$((target + 1))" ] || [ "$after" != "00" ]; then
    echo "FAIL  block size $block_size: $changed byte(s) changed, first at $where (wanted $((target + 1))), value 0x$after"
    failures=$((failures + 1))
    continue
  fi
  echo "ok    block size $block_size: one byte changed, at the located offset"
  passed=$((passed + 1))
done

# a readable but impossible block size has to stop the run, not fall back to
# 4096: 4096 would send the write to the wrong block and fail on a fine image.
# A shim on PATH reports one, because a real superblock cannot hold one.
image="$tmp/system-4096.img"
if [ -f "$image" ]; then
  shim="$tmp/shim"
  mkdir -p "$shim"
  real_debugfs=$(command -v debugfs)
  {
    echo '#!/bin/sh'
    echo 'case "$*" in'
    echo '  *stats*) echo "Block size:               3000"; exit 0 ;;'
    echo 'esac'
    echo "exec $real_debugfs \"\$@\""
  } > "$shim/debugfs"
  chmod +x "$shim/debugfs"
  cp "$image" "$tmp/bad-block-size.img"
  before=$(sha256sum "$tmp/bad-block-size.img" | cut -d' ' -f1)
  out="$tmp/patch-bad-block-size.log"
  if PATH="$shim:$PATH" bash "$patch_script" --derive "$tmp/bad-block-size.img" >"$out" 2>&1; then
    echo "FAIL  an impossible block size was accepted instead of refused"
    failures=$((failures + 1))
  elif ! grep -q "refusing to patch" "$out"; then
    echo "FAIL  an impossible block size was refused for the wrong reason"
    sed -n '1,10p' "$out"
    failures=$((failures + 1))
  elif [ "$(sha256sum "$tmp/bad-block-size.img" | cut -d' ' -f1)" != "$before" ]; then
    echo "FAIL  an impossible block size was refused, but the image was written first"
    failures=$((failures + 1))
  else
    echo "ok    an impossible block size: refused, nothing written"
    passed=$((passed + 1))
  fi
fi

if [ "$failures" -ne 0 ] || [ "$passed" -ne 4 ]; then
  echo
  echo "$failures image case(s) failed and $passed of 4 passed"
  exit 1
fi
echo
echo "image cases passed"
