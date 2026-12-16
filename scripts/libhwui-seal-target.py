#!/usr/bin/env python3
"""Find the memfd-seal sequence in libhwui.so and name the byte to change.

    libhwui-seal-target.py <libhwui.so>

Prints "<decimal file offset> <sha256 of the library> <count of mov w8,#0x16>"
and exits 0. The offset is the imm16 low byte of `mov w8, #0x16` in the
memfd-seal path, the byte that has to go from 0x02 to 0x00 so the seal becomes
`mov w8, #6`.

The instruction on its own is not unique: `mov w8, #0x16` appears 46 times in the
v2026.05.24 library, which is why the third field is printed and why the patch
script refuses a library whose count is far outside that range. The sequence
that is unique is the pair the compiler emits in that function, plus the select
that picks between the two seal values:

    mov  w8, #0x16        c8 02 80 52
    mov  w9, #0x6         c9 00 80 52
    ...
    csel w2, w9, w8, ne   22 11 88 1a   (within the next 20 bytes)

Exactly one site in the whole library may match. Zero matches or more than one
is a hard failure: a library that does not carry that exact sequence, once, is a
library this patch does not understand.
"""

import hashlib
import sys

MOV_W8_16 = bytes.fromhex("c8028052")  # mov w8, #0x16
MOV_W9_6 = bytes.fromhex("c9008052")  # mov w9, #0x6
CSEL_NE = bytes.fromhex("2211881a")  # csel w2, w9, w8, ne
CSEL_WINDOW = 20


def count_all(data, pattern):
    total = 0
    start = 0
    while True:
        found = data.find(pattern, start)
        if found < 0:
            return total
        total += 1
        start = found + 1


def locate(data):
    """Return (offset of the imm16 low byte, count of bare mov w8,#0x16).

    Raises ValueError with the reason when the library is not one this patch can
    patch. Kept separate from main so the tests can drive it on byte blobs.
    """
    # Anchored on the `mov w9, #0x6` that follows, with the seal value byte left
    # free, so that a library whose value is already something else is reported
    # as that rather than as a library with no sequence at all.
    hits = []
    start = 0
    while True:
        found = data.find(MOV_W9_6, start)
        if found < 0:
            break
        mov = found - 4
        if (
            mov >= 0
            and data[mov] == 0xC8
            and data[mov + 2 : mov + 4] == b"\x80\x52"
            and CSEL_NE in data[mov : mov + CSEL_WINDOW]
        ):
            hits.append(mov)
        start = found + 1

    bare = count_all(data, MOV_W8_16)
    if not hits:
        raise ValueError(
            "no memfd-seal sequence (mov w8, #0x16 then mov w9, #0x6, then csel w2, w9, "
            "w8, ne) in this library: the patch does not apply to it"
        )
    if len(hits) > 1:
        raise ValueError(
            "the memfd-seal sequence is not unique in this library (%d sites: %s): "
            "refusing to guess which one to change"
            % (len(hits), ", ".join("0x%x" % hit for hit in hits))
        )

    target = hits[0] + 1
    if data[target] != 0x02:
        raise ValueError(
            "the imm16 low byte at 0x%x is 0x%02x, expected 0x02: this library does "
            "not hold the seal value the patch expects" % (target, data[target])
        )
    return target, bare


def main(argv):
    if len(argv) != 2:
        print("usage: %s <libhwui.so>" % argv[0], file=sys.stderr)
        return 2
    try:
        with open(argv[1], "rb") as handle:
            data = handle.read()
    except OSError as exc:
        print("cannot read %s: %s" % (argv[1], exc), file=sys.stderr)
        return 1

    try:
        target, bare = locate(data)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print("%d %s %d" % (target, hashlib.sha256(data).hexdigest(), bare))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
