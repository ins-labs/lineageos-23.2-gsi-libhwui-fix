#!/usr/bin/env python3
"""Tests for check-archive-listing.py: what an archive may and may not contain.

    python3 scripts/test-check-archive-listing.py

The listing text is written here rather than produced by 7z, so every rejection
is pinned exactly, including the ones 7z on a given box cannot produce. When
`7z` is available the last two cases also build real archives (one clean, one
carrying a symlink) and check that the parser reads 7z's own output the same way.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE = os.path.join(HERE, "check-archive-listing.py")

spec = importlib.util.spec_from_file_location("listing", MODULE)
listing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(listing)

HEAD = """7-Zip [64] 16.02 : Copyright (c) 1999-2016 Igor Pavlov : 2016-05-21

Scanning the drive for archives:
1 file, 323 bytes (1 KiB)

Listing archive: arch.7z

--
Path = arch.7z
Type = 7z
Physical Size = 323
Headers Size = 192
Method = LZMA2:12
Solid = +
Blocks = 1

----------
"""


def member(path, attributes="A_ -rw-r--r--", extra=""):
    return """Path = %s
Size = 2733260800
Packed Size = 922022082
Modified = 2008-12-31 23:00:00
Attributes = %s
CRC = 7B3CC98E
Encrypted = -
%s
""" % (path, attributes, extra)


IMG = "LineageOS-23.2-20260524-VANILLA-EXT4-GSI.img"

CASES = []


def case(name, text, want_member=None, want_error=None):
    CASES.append((name, text, want_member, want_error))


case("one regular .img: accepted", HEAD + member(IMG), want_member=IMG)

case(
    "a symbolic link: refused",
    HEAD + member("patch-libhwui-seal.sh", "A_ lrwxrwxrwx") + "\n" + member(IMG),
    want_error="symbolic link",
)

case(
    "a link reported as a target: refused",
    HEAD + member(IMG, extra="Symbolic Link = ../../etc/passwd\n") ,
    want_error="is a link to",
)

case(
    "a hard link reported as a target: refused",
    HEAD + member(IMG, extra="Hard Link = .git/config\n"),
    want_error="is a link to",
)

case(
    "a directory entry: refused",
    HEAD + member("system", "D_ drwxr-xr-x") + "\n" + member(IMG),
    want_error="is a directory",
)

case(
    "an absolute path: refused",
    HEAD + member("/etc/cron.d/evil"),
    want_error="absolute path",
)

case(
    "a path with .. in it: refused",
    HEAD + member("../../../.git/config"),
    want_error="contains '..'",
)

case(
    "a backslash path: refused",
    HEAD + member("..\\\\..\\\\.git\\\\config"),
    want_error="backslash",
)

case(
    "two images: refused",
    HEAD + member(IMG) + "\n" + member("other.img"),
    want_error="not exactly one",
)

case(
    "one file that is not an image: refused",
    HEAD + member("RELEASE_NOTES.md"),
    want_error="is not an .img",
)

case("an empty archive: refused", HEAD, want_error="no members")

case(
    "windows attributes with no unix mode, a directory: refused",
    HEAD + member("system", "D"),
    want_error="directory or a reparse point",
)

case(
    "a setuid file is still a regular file: accepted",
    HEAD + member(IMG, "A_ -rwsr-xr-x"),
    want_member=IMG,
)


def run_case(name, text, want_member, want_error):
    found, problems = listing.judge(text)
    if want_error is None:
        if problems:
            print("FAIL  %s\n        refused a listing it should have accepted: %s" % (name, problems))
            return False
        if found != want_member:
            print("FAIL  %s\n        member %r, wanted %r" % (name, found, want_member))
            return False
        print("ok    %s" % name)
        return True
    if not problems:
        print("FAIL  %s\n        accepted a listing it should have refused (%r)" % (name, found))
        return False
    joined = " / ".join(problems)
    if want_error not in joined:
        print("FAIL  %s\n        refused for the wrong reason: %s" % (name, joined))
        return False
    print("ok    %s" % name)
    return True


def real_archives():
    """The parser against 7z's own output, when 7z is installed here."""
    seven = shutil.which("7z") or shutil.which("7za")
    if not seven:
        print("skip  real archives: 7z is not installed")
        return True

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, "d")
        os.makedirs(source)
        with open(os.path.join(source, IMG), "wb") as handle:
            handle.write(b"\x00" * 4096)
        archive = os.path.join(tmp, "clean.7z")
        subprocess.run(
            [seven, "a", "-snl", archive, os.path.join(source, IMG)],
            check=True,
            capture_output=True,
        )
        out = subprocess.run(
            [seven, "l", "-slt", archive], check=True, capture_output=True, text=True
        ).stdout
        found, problems = listing.judge(out)
        ok = not problems and found and found.endswith(IMG)
        print("%s  real archive, one image: %s" % ("ok  " if ok else "FAIL", found or problems))
        results.append(ok)

        link = os.path.join(source, "patch-libhwui-seal.sh")
        os.symlink("/etc/passwd", link)
        archive = os.path.join(tmp, "linked.7z")
        subprocess.run(
            [seven, "a", "-snl", archive, source],
            check=True,
            capture_output=True,
        )
        out = subprocess.run(
            [seven, "l", "-slt", archive], check=True, capture_output=True, text=True
        ).stdout
        found, problems = listing.judge(out)
        ok = any("symbolic link" in problem for problem in problems)
        print("%s  real archive, image plus symlink: %s" % ("ok  " if ok else "FAIL", problems or found))
        results.append(ok)
    return all(results)


def main():
    results = [run_case(*case) for case in CASES]
    results.append(real_archives())
    passed = sum(1 for result in results if result)
    print("\n%d/%d cases passed" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
