#!/usr/bin/env python3
"""Tests for check-archive-listing.py: what an archive may and may not contain.

    python3 scripts/test-check-archive-listing.py

Most listings are written here, so every rejection is pinned exactly. Two cases
build real archives with 7z, because the defect this guards against is a real
archive whose member name is a small listing of its own: 7-Zip prints the name
into the middle of the output, and a checker that picks the plausible block out
of that approves a member that is not the one it will extract. 7z is required
rather than optional here: a skip would leave the defect untested.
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

IMG = "LineageOS-23.2-20260524-VANILLA-EXT4-GSI.img"


def member(path, attributes="A_ -rw-r--r--", size="2733260800", extra=""):
    return """Path = %s
Size = %s
Packed Size = 922022082
Modified = 2008-12-31 23:00:00
Attributes = %s
CRC = 7B3CC98E
Encrypted = -
Method = LZMA2:25
Block = 0
%s
""" % (path, size, attributes, extra)


CASES = []


def case(name, text, want_member=None, want_size=None, want_error=None):
    CASES.append((name, text, want_member, want_size, want_error))


case("one regular .img: accepted", member(IMG), want_member=IMG, want_size=2733260800)

case(
    "a symbolic link: refused",
    member("patch-libhwui-seal.sh", "A_ lrwxrwxrwx"),
    want_error="symbolic link",
)

case(
    "a link reported as a target: refused",
    member(IMG, extra="Symbolic Link = ../../etc/passwd\n"),
    want_error="is a link to",
)

case(
    "a hard link reported as a target: refused",
    member(IMG, extra="Hard Link = .git/config\n"),
    want_error="is a link to",
)

case(
    "a directory entry: refused",
    member("system", "D_ drwxr-xr-x", size="0"),
    want_error="is a directory",
)

case(
    "two members: refused before either name is read",
    member(IMG) + "\n" + member("other.img"),
    want_error="holds 2 member blocks",
)

case("an empty listing: refused", "", want_error="holds 0 member blocks")

case(
    "a path with a directory part: refused",
    member("d/" + IMG),
    want_error="not a bare .img filename",
)

case(
    "an absolute path: refused",
    member("/etc/cron.d/evil"),
    want_error="not a bare .img filename",
)

case(
    "a path with .. in it: refused",
    member("../../../.git/config"),
    want_error="not a bare .img filename",
)

case(
    "a path with a control character: refused",
    member("evil\x01.img"),
    want_error="not a bare .img filename",
)

case(
    "a name with a newline in it: refused",
    member("evil\nsafe.img"),
    want_error="not 'Key = value'",
)

case(
    "a name carrying a carriage return: refused, the name is not split",
    "Path = safe.img\rFoo = bar\nSize = 4\nAttributes = A_ -rw-r--r--\n",
    want_error="not a bare .img filename",
)

case(
    "a name carrying a carriage return and a newline: refused",
    "Path = safe.img\r\nFoo = bar\nSize = 4\nAttributes = A_ -rw-r--r--\n",
    want_error="field 7-Zip does not print",
)

case(
    "a field 7-Zip does not print for a member: refused",
    "Path = %s\nSize = 4\nVerdict = fine\nAttributes = A_ -rw-r--r--\n" % IMG,
    want_error="field 7-Zip does not print",
)

case(
    "fields out of order, nothing between Path and Size: refused",
    "Path = %s\nAttributes = A_ -rw-r--r--\nSize = 4\n" % IMG,
    want_error="not Path then Size",
)

case(
    "a line that is not Key = value: refused",
    member(IMG) + "this line came from nowhere\n",
    want_error="not 'Key = value'",
)

case(
    "a field repeated inside one member: refused",
    "Path = %s\nSize = 1\nAttributes = A_ -rw-r--r--\nSize = 2\n" % IMG,
    want_error="repeats the 'Size' field",
)

case(
    "windows attributes with no unix mode, a directory: refused",
    member("system", "D", size="0"),
    want_error="directory or a reparse point",
)

case(
    "a size that is not a number: refused",
    member(IMG, size="lots"),
    want_error="not a number of bytes",
)

case(
    "a setuid file is still a regular file: accepted",
    member(IMG, "A_ -rwsr-xr-x"),
    want_member=IMG,
    want_size=2733260800,
)

# the exact output of a real archive built with a forged member name: the name
# carries a blank line and three fields, so 7-Zip prints three blocks and the
# middle one is a member that does not exist
FORGED = """Path = evil

Path = safe.img
Attributes = ....A
Size = 1
Size = 7
Packed Size = 11
Modified = 2026-12-16 03:32:47
Attributes = A_ -rw-r--r--
CRC = 422C6A15
Encrypted = -
Method = LZMA2:12
Block = 0

"""

case(
    "a forged listing: refused, the real member is not what the block says",
    FORGED,
    want_error="repeats the",
)


def run_case(name, text, want_member, want_size, want_error):
    found, size, problems = listing.judge(text)
    if want_error is None:
        if problems:
            print("FAIL  %s\n        refused a listing it should have accepted: %s" % (name, problems))
            return False
        if found != want_member or size != want_size:
            print("FAIL  %s\n        member %r size %r, wanted %r size %r"
                  % (name, found, size, want_member, want_size))
            return False
        print("ok    %s" % name)
        return True
    if not problems:
        print("FAIL  %s\n        accepted a listing it should have refused (%r, %r)"
              % (name, found, size))
        return False
    joined = " / ".join(problems)
    if want_error not in joined:
        print("FAIL  %s\n        refused for the wrong reason: %s" % (name, joined))
        return False
    print("ok    %s" % name)
    return True


def run_cli(text, want_exit, want_stdout=None):
    """The script as the workflow calls it: exit status and the two output lines."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
        handle.write(text)
        path = handle.name
    try:
        proc = subprocess.run(
            [sys.executable, MODULE, path], capture_output=True, text=True
        )
    finally:
        os.unlink(path)
    problems = []
    if proc.returncode != want_exit:
        problems.append("exit %d, wanted %d" % (proc.returncode, want_exit))
    for line in want_stdout or []:
        if line not in proc.stdout.splitlines():
            problems.append("stdout did not carry %r" % line)
    if problems:
        print("FAIL  cli: %s" % " / ".join(problems))
        print("        stderr: %s" % proc.stderr.strip().replace("\n", "\n                "))
        return False
    print("ok    cli: exit %d%s" % (proc.returncode, " and the member on stdout" if want_stdout else ""))
    return True


def cli_cases():
    """main()'s contract, and the forged listing as the workflow sees it."""
    results = []
    results.append(
        run_cli(
            FORGED,
            1,
            None,
        )
    )
    results.append(
        run_cli(
            member(IMG),
            0,
            ["ARCHIVE_MEMBER=%s" % IMG, "ARCHIVE_MEMBER_SIZE=2733260800"],
        )
    )
    # read from a file, not from a string: this is the case where universal
    # newline translation would quietly turn the carriage return into a line
    # break and approve a name it never fully saw
    results.append(
        run_cli(
            "Path = safe.img\rFoo = bar\nSize = 4\nAttributes = A_ -rw-r--r--\n",
            1,
            None,
        )
    )
    return results


def real_archives():
    """7-Zip's own output: one clean archive, one with a forged member name."""
    seven = shutil.which("7z") or shutil.which("7za")
    if not seven:
        print("FAIL  real archives: 7z is not installed, so the forged-listing case cannot run")
        return False

    def listing_of(archive):
        return subprocess.run(
            [seven, "l", "-slt", "-ba", archive],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    results = []
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, IMG)
        with open(source, "wb") as handle:
            handle.write(b"\x00" * 4096)
        clean = os.path.join(tmp, "clean.7z")
        subprocess.run([seven, "a", "-snl", clean, source], check=True, capture_output=True)
        found, size, problems = listing.judge(listing_of(clean))
        ok = not problems and found == IMG and size == 4096
        print("%s  real archive, one image: %s" % ("ok  " if ok else "FAIL", problems or (found, size)))
        results.append(ok)

        forged_name = "evil\n\nPath = safe.img\nAttributes = ....A\nSize = 1"
        forged_path = os.path.join(tmp, forged_name)
        with open(forged_path, "wb") as handle:
            handle.write(b"payload")
        forged = os.path.join(tmp, "forged.7z")
        subprocess.run([seven, "a", "-snl", forged, forged_path], check=True, capture_output=True)
        stream = listing_of(forged)
        found, size, problems = listing.judge(stream)
        ok = bool(problems) and found is None
        print("%s  real archive, forged member name: %s" % ("ok  " if ok else "FAIL", problems or (found, size)))
        results.append(ok)

        carriage_name = "safe.img\rFoo = bar"
        carriage_path = os.path.join(tmp, carriage_name)
        with open(carriage_path, "wb") as handle:
            handle.write(b"abcd")
        carriage = os.path.join(tmp, "carriage.7z")
        subprocess.run(
            [seven, "a", "-snl", carriage, carriage_path], check=True, capture_output=True
        )
        found, size, problems = listing.judge(listing_of(carriage))
        ok = bool(problems) and found is None
        print("%s  real archive, carriage return in the name: %s" % ("ok  " if ok else "FAIL", problems or (found, size)))
        results.append(ok)

        link_dir = os.path.join(tmp, "d")
        os.makedirs(link_dir)
        with open(os.path.join(link_dir, IMG), "wb") as handle:
            handle.write(b"\x00" * 4096)
        os.symlink("/etc/passwd", os.path.join(link_dir, "patch-libhwui-seal.sh"))
        linked = os.path.join(tmp, "linked.7z")
        subprocess.run([seven, "a", "-snl", linked, link_dir], check=True, capture_output=True)
        found, size, problems = listing.judge(listing_of(linked))
        # the block count is checked before any name is read, so a symlink
        # beside the image is refused as a second member, which is the point
        ok = bool(problems) and found is None
        print("%s  real archive, image plus symlink: %s" % ("ok  " if ok else "FAIL", problems or (found, size)))
        results.append(ok)
    return all(results)


def main():
    results = [run_case(*case) for case in CASES]
    results += cli_cases()
    results.append(real_archives())
    passed = sum(1 for result in results if result)
    print("\n%d/%d cases passed" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
