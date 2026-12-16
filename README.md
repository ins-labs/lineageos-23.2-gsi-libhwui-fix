# LineageOS 23.2 GSI (v2026.05.24, vanilla/ext4, arm64) with the libhwui memfd seal fix

An unofficial, one-byte-patched copy of MisterZtr's LineageOS 23.2 GSI for Android 16
QPR2, republished so that flashing the image again keeps a fix that otherwise lives in a
Magisk module on the device.

This repository is not LineageOS, and it is not MisterZtr's project. The image is his
release `v2026.05.24-lineage23.2`, vanilla, ext4, arm64 (system image only), taken from
his SourceForge project (`misterztr-gsi`, `LineageOS/Android 16/`), with exactly one byte
changed. Everything else in the image is byte-for-byte what he shipped.

## Why

Android 16 QPR's hwui no longer asks libcutils for an ashmem region when it parcels a
bitmap. It creates its own `memfd` and seals it with `F_SEAL_FUTURE_WRITE`. Kernels before
6.7 refuse that seal (kernel bugzilla 217238), and because hwui now makes the memfd itself,
the older libcutils safety probe never runs. On a 4.9 kernel the result is a crash when an
immutable bitmap is parceled, for example when Settings tries to show or set a user profile
photo.

## The change

In `/system/lib64/libhwui.so` (BuildID `b3a37b0cafb90d3ff26f50e820afcfba`), function
`writeBlob()`:

| | |
| --- | --- |
| instruction | `mov w8, #0x16` at file offset `0x5ba21c` |
| byte changed | file offset `0x5ba21d` (imm16 low byte) |
| before → after | `0x02` → `0x00` |
| result | `mov w8, #6` |

`0x16` is `F_SEAL_GROW | F_SEAL_SHRINK | F_SEAL_FUTURE_WRITE`. `0x6` is
`F_SEAL_GROW | F_SEAL_SHRINK`, which a 4.9 kernel accepts. Nothing else in the library,
and nothing else in the image, changes.

## Hashes

| object | sha256 |
| --- | --- |
| `libhwui.so`, as shipped in this build | `40524b354fe4c14e42a2580dda763d0a9616d7f18f50f247d2e4404830e4ca58` |
| `libhwui.so`, patched | `14129cc56abdfc300ecfd264a393fdb277a67b26dbffb6818694d913b6b6a544` |
| system image, unpatched | `7b9ba62e8b48b6e40432be949ae0858a8971175c79502550e74691222d3889ff` |
| system image, patched (this release) | `fe7bb7f633528ef93aaad7a7b23278960600422946910770593b00a1006fe7d1` |

The patched image is the unpatched image with exactly one byte changed, at image offset
`994148893` (`0x3b41821d`).

## Release asset

`LineageOS-23.2-20260524-VANILLA-EXT4-GSI-libhwui-fix.img.xz`: 962,242,344 bytes,
sha256 `521ca27155892dfee43e1a208241d9e6c71bc7d9fb437d8d5b7f48f86a48a2ca`.

GitHub caps a single release asset at 2 GiB and the raw image is 2,733,260,800 bytes, so
it is xz-compressed. To flash:

```
xz -d LineageOS-23.2-20260524-VANILLA-EXT4-GSI-libhwui-fix.img.xz
sha256sum LineageOS-23.2-20260524-VANILLA-EXT4-GSI-libhwui-fix.img
# expect fe7bb7f633528ef93aaad7a7b23278960600422946910770593b00a1006fe7d1
```

Then flash `system.img` exactly as you would the upstream build. The flashing procedure is
unchanged; only one byte inside the system image differs.

## Rebuilding the patch for a newer release

`patch-libhwui-seal.sh` applies the same byte change to an ext4 system image in place,
without mounting it:

```
./patch-libhwui-seal.sh system.img
```

It refuses to run unless `libhwui.so` in the image hashes to
`40524b35…0e4ca58`, and it verifies the patched library against `14129cc5…b6b6a544`
afterwards. That guard is the point: in that mode the patch is tied to this one build, and
the offset means nothing in a different one.

For a newer MisterZtr release, run it in derive mode instead:

```
./patch-libhwui-seal.sh --derive system.img
```

It finds the target in the image's own library rather than trusting the constants, and it
reads the library as code rather than as bytes. A site counts only when the file is a
little-endian 64-bit AArch64 shared object, the `mov w8, #0x16` is 4-byte aligned, the
site sits inside an executable `PT_LOAD` segment, the `csel` is at an aligned offset 8, 12
or 16 bytes after it, and the instructions either side are the `tst` that sets the
condition and the `bl` the seal value is passed to:

```
tst  w20, #1         9f 02 00 72
mov  w8, #0x16        c8 02 80 52
mov  w9, #0x6         c9 00 80 52
mov  w1, #0x400      21 81 80 52
csel w2, w9, w8, ne   22 11 88 1a
bl   ...              5d e2 0d 94
```

`mov w8, #0x16` on its own is not unique: it appears 46 times in the v2026.05.24 library.
That whole run appears exactly once, so there is nothing to choose between, and a byte
pattern that happens to match somewhere else, outside executable code or at an odd offset,
is rejected before it can be mistaken for the site. Zero matches or more than one is a hard
failure, and the patched library must differ from the original in exactly one byte. The
before and after hashes are taken from that image and printed to the log, because a new
build has no hashes yet to compare against.

The ext4 block size is read from the image's superblock (`debugfs -R stats`), not assumed
to be 4096, so an image formatted with 1024- or 16384-byte blocks is patched at the right
physical offset instead of failing the readback.

## Automatic rebuilds

`.github/workflows/watch-upstream.yml` runs daily and does the first half of that loop on
its own. It reads MisterZtr's `LineageOS/Android 16/` folder through SourceForge's RSS
feed, takes the newest `LineageOS-23.2-<date>-VANILLA-EXT4-GSI.7z`, and compares it with
the newest build this repository has published.

If upstream has not moved, the run reads two lists and ends: no build, no release, no
notification. If it has moved, the watcher calls `build-release.yml`, which downloads the
new image, derives the patch target in derive mode, compresses, and publishes a release
tagged `v<YYYY.MM.DD>-lineage23.2-libhwuiN`. That release is what GitHub emails to
watchers of the repository's releases, and its notes name the upstream build id and md5.

There is no state file. The baseline is the newest release tag that names an upstream
build, and the md5 of the upstream file is kept in that release's notes. A failed build
leaves no release, so the next run tries again; a successful one leaves a release, so the
next run finds nothing to do.

`N` is a counter, not a build number: a normal new upstream date publishes as `libhwui1`,
and if upstream republishes the same date with a different file, that publishes as
`libhwui2` instead of colliding with the release it supersedes. The counter is taken over
every name already used for that date, including a draft release and a tag with no
release behind it, and the build refuses to start if the planned name turns out to be
taken anyway.

The build also reads the archive's entry list before extracting anything: exactly one
regular `.img` at a relative path, no symlinks, no hard links, no directories, no
absolute paths, no `..`. The listing is read as a rigid format rather than repaired,
because 7-Zip prints a member's name into the middle of its own listing and a name
carrying newlines can print extra fields; and what lands on disk is then checked against
the name and the size the listing gave. It extracts outside the checkout, and the
checkout it runs from does not keep the write token in `.git/config`.

GitHub disables a scheduled workflow in a public repository after 60 days without
repository activity, and a disabled watcher opens no failure issue because it never runs.
`keepalive.yml` commits one line a month, well inside that window, to keep the daily run
armed. If the schedules are ever disabled anyway (the Actions tab says so on the
workflow), re-enable them there; nothing else needs doing.

A run that cannot read upstream, or whose build fails, opens (or reopens, or comments on)
an issue titled `Upstream watcher failed`, with the run link. A red mark in Actions that
nobody opens is the realistic failure mode otherwise.

What it does not do: it never flashes anything, it never accepts the Pixel 9a OTA, and it
cannot certify the device. The flash stays a manual `fastboot` step.

## Caveats

- One device with a 4.9 kernel was tested, and the fix is confirmed there: Settings opens
  and a profile photo can be set. Nothing else was exercised.
- The image is otherwise untouched, including its verity/AVB state. If this build boots on
  your device, this one does too.
- If anything misbehaves, flash the upstream image from MisterZtr's release again; nothing
  outside the image is modified.
- No license is granted by this repository. The image is MisterZtr's build of LineageOS;
  it is redistributed here with one byte changed, for one device.
