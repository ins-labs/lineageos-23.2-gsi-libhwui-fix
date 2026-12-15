Unofficial patched build of MisterZtr's LineageOS 23.2 GSI, tag `v2026.05.24-lineage23.2`, vanilla, ext4, arm64 (system image only). Not LineageOS, not MisterZtr's project: his released image with exactly one byte changed.

**The fix.** Android 16 QPR's hwui creates its own memfd and seals it with `F_SEAL_FUTURE_WRITE` when parceling an immutable bitmap. Kernels before 6.7 refuse that seal (kernel bugzilla 217238), and hwui now makes the memfd itself, so the old libcutils probe never runs. On a 4.9 kernel that crashes Settings, for example when setting a user profile photo.

In `/system/lib64/libhwui.so`, `writeBlob()`: the imm16 low byte at file offset `0x5ba21d` changes `0x02` to `0x00`, turning `mov w8, #0x16` (file offset `0x5ba21c`) into `mov w8, #6`. The seal becomes `F_SEAL_GROW | F_SEAL_SHRINK` and no `F_SEAL_FUTURE_WRITE`. Nothing else in the library or the image changes.

**Hashes**

| object | sha256 |
| --- | --- |
| `libhwui.so`, as shipped | `40524b354fe4c14e42a2580dda763d0a9616d7f18f50f247d2e4404830e4ca58` |
| `libhwui.so`, patched | `14129cc56abdfc300ecfd264a393fdb277a67b26dbffb6818694d913b6b6a544` |
| system image, unpatched | `7b9ba62e8b48b6e40432be949ae0858a8971175c79502550e74691222d3889ff` |
| system image, patched | `fe7bb7f633528ef93aaad7a7b23278960600422946910770593b00a1006fe7d1` |

**Asset.** `LineageOS-23.2-20260524-VANILLA-EXT4-GSI-libhwui-fix.img.xz`, xz-compressed because GitHub caps a release asset at 2 GiB and the raw image is 2,733,260,800 bytes. `xz -d`, check the image hash above, flash `system.img` the same way as the upstream build.

**Tied to this build.** The offset means nothing in a newer release. `patch-libhwui-seal.sh` in the repo redoes the change and refuses to run on any image whose `libhwui.so` does not hash to the original above.

Tested on one device with a 4.9 kernel, where Settings opens and a profile photo can be set. Nothing else was exercised.
