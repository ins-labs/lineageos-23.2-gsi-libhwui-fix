#!/usr/bin/env python3
"""Tests for libhwui-seal-target.py, on byte blobs built to order.

    python3 scripts/test-libhwui-seal-target.py

The locator is the riskiest new piece: it decides which byte in a library nobody
has inspected gets changed. These cases pin the four ways it has to say no, and
the one way it has to say yes.
"""

import importlib.util
import os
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


def blob(sequences, mov16_count=46):
    """A library-shaped blob: `sequences` sites, plus `mov16_count` bare instructions."""
    body = bytearray()
    for _ in range(mov16_count - len(sequences)):
        body += MOV16
        body += FILLER * 4
    body += FILLER * 64
    sites = []
    for site in sequences:
        sites.append(len(body))
        body += site
        body += FILLER * 8
    return bytes(body), sites


def good_site():
    return MOV16 + MOV6 + FILLER + CSEL


def bad_byte_site():
    # the same shape, but the seal value is already 0x00 instead of 0x02
    return bytes.fromhex("c8008052") + MOV6 + FILLER + CSEL


CASES = []


def case(name, data, want_offset=None, want_error=None):
    CASES.append((name, data, want_offset, want_error))


data, sites = blob([good_site()])
case("exactly one site: located", data, want_offset=sites[0] + 1)

data, sites = blob([good_site(), good_site()])
case("two sites: refused", data, want_error="not unique")

data, _ = blob([])
case("no site: refused", data, want_error="no memfd-seal sequence")

data, _ = blob([bad_byte_site()])
case("right shape, wrong seal byte: refused", data, want_error="expected 0x02")

data, sites = blob([good_site(), good_site()], mov16_count=60)
case("two sites with more bare instructions: still refused", data, want_error="not unique")

# a csel far away must not be mistaken for the one in the sequence
far = MOV16 + MOV6 + FILLER * 12 + CSEL
data, _ = blob([far])
case("csel outside the 20-byte window: refused", data, want_error="no memfd-seal sequence")

# mov16 alone, with the csel but without the mov w9 in between
partial = MOV16 + FILLER + CSEL
data, _ = blob([partial])
case("sequence missing its mov w9: refused", data, want_error="no memfd-seal sequence")


def run_case(name, data, want_offset, want_error):
    try:
        target, bare = seal_target.locate(data)
    except ValueError as exc:
        if want_error is None:
            print("FAIL  %s\n        refused a library it should have accepted: %s" % (name, exc))
            return False
        if want_error not in str(exc):
            print("FAIL  %s\n        refused for the wrong reason: %s" % (name, exc))
            return False
        print("ok    %s" % name)
        return True

    if want_error is not None:
        print("FAIL  %s\n        accepted a library it should have refused, offset %d" % (name, target))
        return False
    if target != want_offset:
        print("FAIL  %s\n        offset %d, wanted %d" % (name, target, want_offset))
        return False
    if bare < 1:
        print("FAIL  %s\n        reported a bare-instruction count of %d" % (name, bare))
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
