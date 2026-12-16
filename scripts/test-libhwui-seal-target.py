#!/usr/bin/env python3
"""Tests for libhwui-seal-target.py, on ELF files built to order.

    python3 scripts/test-libhwui-seal-target.py

The locator is the riskiest new piece: it decides which byte in a library nobody
has inspected gets changed. These cases pin every way it has to say no, and the
ways it has to say yes, on libraries assembled here rather than on the real one,
so the suite runs anywhere without the 2.7 GB image.
"""

import contextlib
import importlib.util
import io
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE = os.path.join(HERE, "libhwui-seal-target.py")

spec = importlib.util.spec_from_file_location("seal_target", MODULE)
seal_target = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seal_target)

MOV16 = bytes.fromhex("c8028052")
MOV6 = bytes.fromhex("c9008052")
CSEL = bytes.fromhex("2211881a")
FILLER = bytes.fromhex("1f2003d5")  # nop
ANDS = struct.pack("<I", 0x7200029F)  # tst w20, #1
MOV_MID = struct.pack("<I", 0x52808121)  # mov w1, #0x400, the real function's word
BL = struct.pack("<I", 0x940DE25D)  # bl #imm

CODE_OFF = 0x1000
DATA_OFF = 0x2000
SPARE_EXEC_OFF = 0x3000
PT_LOAD = 1
PF_R = 4
PF_X = 1
BARE_TOTAL = 46  # `mov w8, #0x16` occurrences in the v2026.05.24 library


def pad(body, size):
    if len(body) >= size:
        return body
    need = size - len(body)
    return body + FILLER * (need // 4) + b"\x00" * (need % 4)


def phdr(p_flags, p_offset, p_filesz):
    return struct.pack(
        "<IIQQQQQQ", PT_LOAD, p_flags, p_offset, p_offset, p_offset, p_filesz, p_filesz, 0x1000
    )


def headers(segments, cls=2, enc=1, machine=183, e_type=3):
    """An ELF64 header and program header table for the given (flags, off, size) segments."""
    body = bytearray(64)
    body[0:4] = b"\x7fELF"
    body[4] = cls
    body[5] = enc
    body[6] = 1
    struct.pack_into("<H", body, 16, e_type)
    struct.pack_into("<H", body, 18, machine)
    struct.pack_into("<I", body, 20, 1)
    struct.pack_into("<Q", body, 32, 64)  # e_phoff
    struct.pack_into("<H", body, 52, 64)  # e_ehsize
    struct.pack_into("<H", body, 54, 56)  # e_phentsize
    struct.pack_into("<H", body, 56, len(segments))  # e_phnum
    table = b"".join(phdr(*segment) for segment in segments)
    return bytes(body) + table


def elf(code=b"", data=b"", cls=2, enc=1, machine=183, e_type=3, exec_flags=PF_R | PF_X, phnum=None, spare_exec=False):
    """A small ELF64: code at CODE_OFF in a PT_LOAD, optional read-only data at DATA_OFF."""
    segments = [(PF_R, 0, CODE_OFF), (exec_flags, CODE_OFF, max(len(code), 4))]
    if data:
        segments.append((PF_R, DATA_OFF, len(data)))
    if spare_exec:
        segments.append((PF_R | PF_X, SPARE_EXEC_OFF, 4))
    body = headers(segments, cls=cls, enc=enc, machine=machine, e_type=e_type)
    if phnum is not None:
        body = bytearray(body)
        struct.pack_into("<H", body, 56, phnum)
        body = bytes(body)
    # padded with nops rather than zeros, so a fixture library has no sparse
    # blocks: an image built from it then has no holes, and a block map that
    # returns a hole would hide a mistake instead of showing one
    body = pad(body, CODE_OFF) + code
    if data:
        body = pad(body, DATA_OFF) + data
    if spare_exec:
        body = pad(body, SPARE_EXEC_OFF) + FILLER
    return body


def elf_raw(segments, code):
    """An ELF64 whose segments are exactly the ones given, with code at CODE_OFF."""
    return pad(headers(segments), CODE_OFF) + code


def site_block(csel_at=12, seal=0x02, before=ANDS, after=BL, middle=MOV_MID, mov6=MOV6):
    """The known function's run, with the seal byte, csel position and neighbours adjustable."""
    mov16 = bytes([0xC8, seal, 0x80, 0x52])
    words = [mov16, mov6]
    while len(words) * 4 < csel_at:
        words.append(middle)
    words.append(CSEL)
    if after is not None:
        words.append(after)
    return bytes(before) + b"".join(words)


def code_with(blocks, lead=0):
    """Lay blocks out one after another, each followed by nops. Returns (code, site offsets)."""
    body = bytearray(b"\x00" * lead)
    sites = []
    for block, site_delta in blocks:
        body += block
        sites.append(len(body) - len(block) + site_delta)
        body += FILLER * 8
    return bytes(body), sites


def bare_mov16():
    """A bare `mov w8, #0x16`, spaced so that it is not a candidate on its own."""
    return MOV16 + FILLER * 4, 0


def library(sites=1, csel_at=12, seal=0x02, before=ANDS, after=BL, middle=MOV_MID, lead=0):
    blocks = [
        (site_block(csel_at=csel_at, seal=seal, before=before, after=after, middle=middle), 4)
        for _ in range(sites)
    ]
    blocks += [bare_mov16() for _ in range(BARE_TOTAL - sites)]
    return code_with(blocks, lead=lead)


CASES = []


def case(name, data, want_offset=None, want_error=None, want_note=None, want_bare=None):
    CASES.append((name, data, want_offset, want_error, want_note, want_bare))


# --- the ways it has to say yes -------------------------------------------------

code, sites = library(1)
case("one site in executable code: located", elf(code), want_offset=CODE_OFF + sites[0] + 1, want_bare=BARE_TOTAL)

code, sites = library(1, csel_at=8)
case("csel 8 bytes after the site: located", elf(code), want_offset=CODE_OFF + sites[0] + 1)

code, sites = library(1, csel_at=16)
case("csel 16 bytes after the site: located", elf(code), want_offset=CODE_OFF + sites[0] + 1)

# the real library's shape: one true site in code, one byte-identical run in a
# read-only data segment that must be ignored rather than chosen between
code, sites = library(1)
decoy, decoy_sites = code_with([(site_block(), 4)])
case(
    "a lookalike in a data segment is ignored, the code site is used",
    elf(code, data=decoy),
    want_offset=CODE_OFF + sites[0] + 1,
    want_note="lookalike",
)

# one executable segment covering the whole run, as a control for the boundary case
span = ANDS + MOV16 + MOV6 + MOV_MID + CSEL + BL
case(
    "a run wholly inside one executable segment: located",
    elf_raw([(PF_R, 0, CODE_OFF), (PF_R | PF_X, CODE_OFF, len(span))], span),
    want_offset=CODE_OFF + 5,
)

# --- the ways it has to say no --------------------------------------------------

code, sites = library(2)
case("two sites in executable code: refused", elf(code), want_error="not unique")

code, sites = library(0)
case("no site: refused", elf(code), want_error="no memfd-seal sequence")

code, sites = library(1, seal=0x00)
case("right shape, seal byte already 0x00: refused", elf(code), want_error="expected 0x02")

code, sites = library(1, csel_at=20)
case("csel 20 bytes after the site: refused", elf(code), want_error="no memfd-seal sequence")

code, sites = library(1, after=None)
case("no bl after the csel: refused", elf(code), want_error="not a bl")

code, sites = library(1, before=FILLER)
case("no tst before the site: refused", elf(code), want_error="not the 32-bit tst")

code, sites = library(1, before=struct.pack("<I", 0xF200029F))
case("a 64-bit ands before the site: refused", elf(code), want_error="not the 32-bit tst")

code, sites = library(1, before=struct.pack("<I", 0x72000280))
case("a 32-bit ands that does not write wzr: refused", elf(code), want_error="not the 32-bit tst")

code, sites = library(1, middle=struct.pack("<I", 0x31000001))
case("a flag-setting instruction before the csel: refused", elf(code), want_error="not a mov-immediate")

code, sites = library(1, middle=struct.pack("<I", 0x52808008))
case("a middle mov that writes w8: refused", elf(code), want_error="writes w8")

code, sites = library(1, middle=struct.pack("<I", 0x52808009))
case("a middle mov that writes w9: refused", elf(code), want_error="writes w9")

code, sites = library(1, lead=2)
case("site at an offset that is not 4-byte aligned: refused", elf(code), want_error="not 4-byte aligned")

code, sites = library(1)
case(
    "site in a read-only, non-executable segment: refused",
    elf(code, exec_flags=PF_R, spare_exec=True),
    want_error="not inside one executable PT_LOAD segment",
)

code, sites = library(1)
decoy, decoy_sites = code_with([(site_block(), 4)])
case(
    "only a lookalike, in a data segment: refused",
    elf(b"\x00" * 64, data=decoy),
    want_error="not inside one executable PT_LOAD segment",
)

# the defect this pins: the mov is the first word of a tiny executable segment,
# so its tst comes from the tail of the read-only segment before it and its bl
# from the bytes after the segment; checking only the mov accepts that
case(
    "a run that crosses a segment boundary: refused",
    elf_raw([(PF_R, 0, CODE_OFF), (PF_R, CODE_OFF, 4), (PF_R | PF_X, CODE_OFF + 4, 4)], span),
    want_error="not inside one executable PT_LOAD segment",
)

code, sites = library(1)
case("no executable PT_LOAD segment at all: refused", elf(code, exec_flags=PF_R), want_error="executable PT_LOAD")

# the container itself is wrong
code, sites = library(1)
case("not an ELF file: refused", code, want_error="ELF magic")

code, sites = library(1)
case("a 32-bit ELF: refused", elf(code, cls=1), want_error="not a 64-bit ELF")

code, sites = library(1)
case("a big-endian ELF: refused", elf(code, enc=2), want_error="not little-endian")

code, sites = library(1)
case("an x86-64 ELF: refused", elf(code, machine=62), want_error="not AArch64")

code, sites = library(1)
case("an ET_EXEC binary: refused", elf(code, e_type=2), want_error="not ET_DYN")

code, sites = library(1)
case("no program headers: refused", elf(code, phnum=0), want_error="no program headers")


def run_case(name, data, want_offset, want_error, want_note, want_bare):
    noise = io.StringIO()
    try:
        with contextlib.redirect_stderr(noise):
            target, bare = seal_target.locate(data)
    except ValueError as exc:
        if want_error is None:
            print("FAIL  %s\n        refused a library it should have accepted: %s" % (name, exc))
            return False
        if want_error not in str(exc):
            print("FAIL  %s\n        refused for the wrong reason: %s" % (name, exc))
            return False
        if want_note is not None and want_note not in noise.getvalue():
            print("FAIL  %s\n        refused without reporting the lookalike it ignored" % name)
            return False
        print("ok    %s" % name)
        return True

    if want_error is not None:
        print("FAIL  %s\n        accepted a library it should have refused, offset %d" % (name, target))
        return False
    if target != want_offset:
        print("FAIL  %s\n        offset %d, wanted %d" % (name, target, want_offset))
        return False
    if want_bare is not None and bare != want_bare:
        print("FAIL  %s\n        bare-instruction count %d, wanted %d" % (name, bare, want_bare))
        return False
    if bare < 1:
        print("FAIL  %s\n        reported a bare-instruction count of %d" % (name, bare))
        return False
    if want_note is not None and want_note not in noise.getvalue():
        print("FAIL  %s\n        did not report the lookalike it ignored" % name)
        return False
    if want_note is None and "lookalike" in noise.getvalue():
        print("FAIL  %s\n        reported a lookalike that is not there" % name)
        return False
    print("ok    %s" % name)
    return True


def main():
    results = [run_case(*case) for case in CASES]
    passed = sum(1 for result in results if result)
    print("\n%d/%d cases passed" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
