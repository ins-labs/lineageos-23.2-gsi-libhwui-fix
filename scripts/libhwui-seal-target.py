#!/usr/bin/env python3
"""Find the writeBlob() memfd-seal sequence in libhwui.so and name the byte to change.

    libhwui-seal-target.py <libhwui.so>

Prints "<decimal file offset> <sha256 of the library>" and exits 0. The offset is
the imm16 low byte of `mov w8, #0x16` in the memfd-seal path, which is the byte
that has to go from 0x02 to 0x00 so the seal becomes `mov w8, #6`.

The instruction on its own is not unique: `mov w8, #0x16` appears 46 times in the
v2026.05.24 library. The sequence that is unique is the pair the compiler emits
in that function, plus the select that picks between the two seal values:

    mov  w8, #0x16        c8 02 80 52
    mov  w9, #0x6         c9 00 80 52
    ...
    csel w2, w9, w8, ne   22 11 88 1a   (within the next 20 bytes)

Exactly one site in the whole library matches, so there is nothing to choose
between. Zero matches or more than one is a hard failure: a build whose library
does not carry that exact sequence is a build this patch does not understand.
"""

import hashlib
import sys

MOV_W8_16 = bytes.fromhex("c8028052")  # mov w8, #0x16
MOV_W9_6 = bytes.fromhex("c9008052")  # mov w9, #0x6
CSEL_NE = bytes.fromhex("2211881a")  # csel w2, w9, w8, ne
SIGNATURE = MOV_W8_16 + MOV_W9_6
CSEL_WINDOW = 20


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

    hits = []
    start = 0
    while True:
        found = data.find(SIGNATURE, start)
        if found < 0:
            break
        if CSEL_NE in data[found : found + CSEL_WINDOW]:
            hits.append(found)
        start = found + 1

    if not hits:
        print(
            "no writeBlob() memfd-seal sequence (mov w8, #0x16 then mov w9, #0x6, "
            "then csel w2, w9, w8, ne) in this library: the patch does not apply to it",
            file=sys.stderr,
        )
        return 1
    if len(hits) > 1:
        print(
            "the memfd-seal sequence is not unique in this library (%d sites: %s): "
            "refusing to guess which one to change"
            % (len(hits), ", ".join("0x%x" % hit for hit in hits)),
            file=sys.stderr,
        )
        return 1

    mov = hits[0]
    target = mov + 1
    if data[target] != 0x02:
        print(
            "the imm16 low byte at 0x%x is 0x%02x, expected 0x02: this library does "
            "not hold the seal value the patch expects" % (target, data[target]),
            file=sys.stderr,
        )
        return 1

    print("%d %s" % (target, hashlib.sha256(data).hexdigest()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
