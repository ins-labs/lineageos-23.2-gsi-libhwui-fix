#!/usr/bin/env python3
"""Find the memfd-seal sequence in libhwui.so and name the byte to change.

    libhwui-seal-target.py <libhwui.so>

Prints "<decimal file offset> <sha256 of the library> <count of mov w8,#0x16>"
and exits 0. The offset is the imm16 low byte of `mov w8, #0x16` in the
memfd-seal path, the byte that has to go from 0x02 to 0x00 so the seal becomes
`mov w8, #6`.

The library is searched as code, not as bytes. A site is only considered when
all of these hold:

  * the file is a little-endian 64-bit ELF, e_type ET_DYN, e_machine AArch64;
  * the `mov w8, #0x16` is 4-byte aligned, as every A64 instruction is;
  * the site falls inside a PT_LOAD segment that is marked executable;
  * the `csel w2, w9, w8, ne` that picks between the two seal values sits at an
    aligned offset 8, 12 or 16 bytes after it;
  * the instruction before the site is an `ands`/`tst` immediate, the compare
    that sets the condition the csel reads;
  * anything between the two movs and the csel is a mov-immediate that sets no
    flags and writes neither w8 nor w9, the two registers the csel reads; and
  * the instruction after the csel is a `bl`, the call the seal value is passed
    to.

Together that is six instructions of the known function with only operand
fields left free, which is a far stronger identity proof than a byte pattern:
the v2026.05.24 library has 46 `mov w8, #0x16` instructions, and exactly one
place where all of the above holds. A coincidental byte run in a data section
is rejected before it can be mistaken for the site, which matters because the
readback after the write cannot tell a patched data byte from a patched
instruction.

Zero sites or more than one is a hard failure: a library that does not carry
that sequence, once, in executable code, is a library this patch does not
understand. Sites that look like the sequence but fail one of the checks are
reported on stderr and are not candidates.
"""

import hashlib
import struct
import sys

MOV_W8_16 = bytes.fromhex("c8028052")  # mov w8, #0x16
MOV_W9_6 = bytes.fromhex("c9008052")  # mov w9, #0x6
CSEL_NE = bytes.fromhex("2211881a")  # csel w2, w9, w8, ne
CSEL_OFFSETS = (8, 12, 16)  # aligned positions the csel may take after the site
INSN = 4
ALIGN = 4

ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
ET_DYN = 3
EM_AARCH64 = 183
PT_LOAD = 1
PF_X = 0x1
EHDR_SIZE = 64
PHDR_SIZE = 56

# 32-bit `ands` (immediate), which is `tst <Wn>, #imm` when Rd is wzr. The mask
# keeps bit 31, so a 64-bit `ands` (0xf2...) is not mistaken for this one.
ANDS_IMM_MASK = 0xFF800000
ANDS_IMM = 0x72000000
WZR = 31
# w8 holds the seal value and w9 the alternative; the csel chooses between them
SEAL_REGISTERS = (8, 9)
# the immediate forms that write a register and set no flags: movz, movn, movk
# and orr-immediate, which is how a compiler writes `mov wN, #imm`
NO_FLAG_IMM = (0x52800000, 0x12800000, 0x72800000, 0x32000000)
NO_FLAG_MASK = 0x7F800000
# `bl <imm26>`
BL_MASK = 0xFC000000
BL = 0x94000000


def count_all(data, pattern):
    total = 0
    start = 0
    while True:
        found = data.find(pattern, start)
        if found < 0:
            return total
        total += 1
        start = found + 1


def executable_segments(data):
    """The (offset, filesize) of every executable PT_LOAD segment.

    Raises ValueError when the file is not a little-endian AArch64 shared
    object: a patch target inside anything else is not this patch's business.
    """
    if len(data) < EHDR_SIZE:
        raise ValueError(
            "the library is %d bytes, too short to be an ELF file" % len(data)
        )
    if data[:4] != ELF_MAGIC:
        raise ValueError("the library does not start with the ELF magic (\\x7fELF)")
    if data[4] != ELFCLASS64:
        raise ValueError(
            "the library is not a 64-bit ELF (EI_CLASS %d, wanted %d)"
            % (data[4], ELFCLASS64)
        )
    if data[5] != ELFDATA2LSB:
        raise ValueError(
            "the library is not little-endian (EI_DATA %d, wanted %d)"
            % (data[5], ELFDATA2LSB)
        )
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if e_machine != EM_AARCH64:
        raise ValueError(
            "the library's e_machine is %d, not AArch64 (%d)" % (e_machine, EM_AARCH64)
        )
    if e_type != ET_DYN:
        raise ValueError(
            "the library's e_type is %d, not ET_DYN (%d): it is not a shared object"
            % (e_type, ET_DYN)
        )
    (e_phoff,) = struct.unpack_from("<Q", data, 0x20)
    e_phentsize, e_phnum = struct.unpack_from("<HH", data, 0x36)
    if e_phnum == 0:
        raise ValueError("the library has no program headers, so no segment to patch in")
    if e_phentsize < PHDR_SIZE:
        raise ValueError(
            "the library's program header entry size is %d, smaller than %d"
            % (e_phentsize, PHDR_SIZE)
        )
    segments = []
    for index in range(e_phnum):
        offset = e_phoff + index * e_phentsize
        if offset + PHDR_SIZE > len(data):
            raise ValueError(
                "the library's program header table runs past the end of the file"
            )
        p_type, p_flags = struct.unpack_from("<II", data, offset)
        if p_type != PT_LOAD:
            continue
        (p_offset,) = struct.unpack_from("<Q", data, offset + 8)
        (p_filesz,) = struct.unpack_from("<Q", data, offset + 32)
        if p_flags & PF_X:
            segments.append((p_offset, p_filesz))
    if not segments:
        raise ValueError(
            "the library has no executable PT_LOAD segment, so no code to patch"
        )
    return segments


def word_at(data, offset):
    if offset < 0 or offset + INSN > len(data):
        return None
    return struct.unpack_from("<I", data, offset)[0]


def shape_candidates(data):
    """Every site whose shape is right, with the seal byte left free.

    A library that was already patched has 0x00 there instead of 0x02, and it
    has to be reported as that rather than as a library with no sequence.
    """
    hits = []
    start = 0
    while True:
        found = data.find(MOV_W9_6, start)
        if found < 0:
            return hits
        site = found - INSN
        if (
            site >= 0
            and data[site] == 0xC8
            and data[site + 2 : site + 4] == b"\x80\x52"
            and any(data[site + delta : site + delta + INSN] == CSEL_NE for delta in CSEL_OFFSETS)
        ):
            hits.append(site)
        start = found + 1


def check_site(data, site, segments):
    """Why this site is not in executable code, or None when it is.

    Every check here is about identity, not about the byte to change: a site
    that fails one of them is not an instruction of the known function.
    """
    if site % ALIGN:
        return (
            "the sequence at 0x%x is not 4-byte aligned (%d mod %d), so it is not "
            "an instruction" % (site, site % ALIGN, ALIGN)
        )

    delta = next(d for d in CSEL_OFFSETS if data[site + d : site + d + INSN] == CSEL_NE)
    # the whole run has to be code: the tst before it, and the bl after the csel.
    # Checking only the mov would let a candidate that starts a segment take its
    # tst from the tail of the previous one and its bl from whatever follows.
    span_start = site - INSN
    span_end = site + delta + 2 * INSN
    if not any(
        start <= span_start and span_end <= start + size for start, size in segments
    ):
        return (
            "the sequence at 0x%x runs from 0x%x to 0x%x, which is not inside one "
            "executable PT_LOAD segment" % (site, span_start, span_end)
        )

    before = word_at(data, site - INSN)
    if (
        before is None
        or (before & ANDS_IMM_MASK) != ANDS_IMM
        or (before & 0x1F) != WZR
    ):
        return (
            "the instruction before the sequence at 0x%x is %s, not the 32-bit tst "
            "(ands to wzr, immediate) that sets the condition the csel reads"
            % (site, "missing" if before is None else "0x%08x" % before)
        )

    for offset in range(site + 2 * INSN, site + delta, INSN):
        middle = word_at(data, offset)
        if middle is None or (middle & NO_FLAG_MASK) not in NO_FLAG_IMM:
            return (
                "the instruction at 0x%x between the seal value and the csel is %s, "
                "not a mov-immediate; anything that sets flags there would make a "
                "lookalike indistinguishable" % (offset, "missing" if middle is None else "0x%08x" % middle)
            )
        # the csel reads w8 and w9. A write to either of them here would be the
        # value the csel actually picks, so the byte this patch changes would
        # have no effect on anything, and every check afterwards would agree
        # with a patch that does nothing.
        destination = middle & 0x1F
        if destination in SEAL_REGISTERS:
            return (
                "the instruction at 0x%x between the seal value and the csel writes "
                "w%d, one of the two registers the csel reads: the patch would have "
                "no effect" % (offset, destination)
            )

    after = word_at(data, site + delta + INSN)
    if after is None or (after & BL_MASK) != BL:
        return (
            "the instruction after the csel at 0x%x is %s, not a bl"
            % (site + delta, "missing" if after is None else "0x%08x" % after)
        )
    return None


def locate(data):
    """Return (offset of the imm16 low byte, count of bare mov w8,#0x16).

    Raises ValueError with the reason when the library is not one this patch can
    patch. Kept separate from main so the tests can drive it on byte blobs.
    """
    segments = executable_segments(data)
    bare = count_all(data, MOV_W8_16)

    candidates = shape_candidates(data)
    if not candidates:
        raise ValueError(
            "no memfd-seal sequence (mov w8, #0x16 then mov w9, #0x6, then csel w2, w9, "
            "w8, ne) in this library: the patch does not apply to it"
        )

    sites = []
    rejected = []
    for site in candidates:
        problem = check_site(data, site, segments)
        if problem is None:
            sites.append(site)
        else:
            print("note: ignoring a lookalike sequence: %s" % problem, file=sys.stderr)
            rejected.append(problem)

    if not sites:
        if len(rejected) == 1:
            raise ValueError(
                "the only memfd-seal sequence found is not usable: %s" % rejected[0]
            )
        raise ValueError(
            "no memfd-seal sequence survived the code checks (%d lookalike%s "
            "rejected): the patch does not apply to this library"
            % (len(rejected), "" if len(rejected) == 1 else "s")
        )
    if len(sites) > 1:
        raise ValueError(
            "the memfd-seal sequence is not unique in this library (%d sites: %s): "
            "refusing to guess which one to change"
            % (len(sites), ", ".join("0x%x" % hit for hit in sites))
        )

    target = sites[0] + 1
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
