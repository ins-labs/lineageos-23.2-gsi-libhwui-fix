#!/usr/bin/env python3
"""Judge a `7z l -slt` listing before anything is extracted from the archive.

    check-archive-listing.py <listing.txt>

Prints the one member the archive is allowed to hold and exits 0, or prints
every reason the archive is refused and exits 1.

The archive is third-party input. Extraction is what turns its paths into
writes, and a symlink or a `..` entry followed by a path through it writes
wherever it likes, including over the checkout that runs the next step. So the
archive must hold exactly one regular file, an .img, at a relative path with no
`..` in it, and nothing else: no symlinks, no hard links, no directories, no
absolute paths, no backslashes.

`7z l -slt` prints one block per member as `Key = value` lines separated by
blank lines; the first block describes the archive itself and has no
Attributes, which is how it is told apart from the members.
"""

import re
import sys

UNIX_MODE = re.compile(r"^[-dlpscb][rwxsStT-]{9}$")
LINK_KEYS = ("Symbolic Link", "Hard Link", "Link")


def parse(listing):
    """The member blocks of a `7z l -slt` listing."""
    members = []
    current = {}
    for line in listing.splitlines():
        if not line.strip():
            if current:
                members.append(current)
                current = {}
            continue
        if " = " in line:
            key, value = line.split(" = ", 1)
            current[key.strip()] = value
    if current:
        members.append(current)
    return [
        member
        for member in members
        if "Path" in member and "Attributes" in member
    ]


def judge(listing):
    """(the single member's path, []) or (None, [problems])."""
    members = parse(listing)
    if not members:
        return None, ["the listing has no members"]

    problems = []
    regular = []
    for member in members:
        name = member["Path"]
        label = "entry %r" % name
        if not name:
            problems.append("an entry has an empty path")
            continue
        if name.startswith("/") or name.startswith("\\") or re.match(r"^[A-Za-z]:", name):
            problems.append("%s is an absolute path" % label)
        if "\\" in name:
            problems.append("%s contains a backslash" % label)
        if any(part == ".." for part in name.split("/")):
            problems.append("%s contains '..'" % label)
        for key in LINK_KEYS:
            value = member.get(key, "")
            if value and value != "-":
                problems.append("%s is a link to %r" % (label, value))

        attributes = member["Attributes"]
        mode = None
        for token in attributes.split():
            if UNIX_MODE.match(token):
                mode = token
        if mode is not None:
            if mode[0] == "l":
                problems.append("%s is a symbolic link" % label)
                continue
            if mode[0] == "d":
                problems.append("%s is a directory, not the image" % label)
                continue
            if mode[0] != "-":
                problems.append("%s is not a regular file (mode %r)" % (label, mode))
                continue
        elif "D" in attributes or "L" in attributes:
            problems.append(
                "%s is a directory or a reparse point (attributes %r)"
                % (label, attributes)
            )
            continue
        regular.append(name)

    if len(regular) != 1:
        problems.append(
            "the archive holds %d regular files (%s), not exactly one"
            % (len(regular), ", ".join(repr(name) for name in regular) or "none")
        )
    elif not regular[0].endswith(".img"):
        problems.append("the one regular file %r is not an .img" % regular[0])

    if problems:
        return None, problems
    return regular[0], []


def main(argv):
    if len(argv) != 2:
        print("usage: %s <listing.txt>" % argv[0], file=sys.stderr)
        return 2
    try:
        with open(argv[1], "r", encoding="utf-8", errors="replace") as handle:
            listing = handle.read()
    except OSError as exc:
        print("cannot read %s: %s" % (argv[1], exc), file=sys.stderr)
        return 1

    member, problems = judge(listing)
    if problems:
        print("refusing to extract this archive:", file=sys.stderr)
        for problem in problems:
            print("  - %s" % problem, file=sys.stderr)
        return 1
    print("archive holds exactly one regular file: %s" % member)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
