#!/usr/bin/env python3
"""Judge a `7z l -slt -ba` listing before anything is extracted from the archive.

    check-archive-listing.py <listing.txt>

On success prints two lines for the workflow to read

    ARCHIVE_MEMBER=<name>
    ARCHIVE_MEMBER_SIZE=<bytes>

and exits 0. On refusal prints every reason to stderr and exits 1.

The archive is third-party input, and the listing is its own description of
itself: 7-Zip prints a member's name into the middle of the listing, so a name
carrying newlines can print whole extra blocks. A checker that reads blocks and
picks the plausible one can therefore be told what it wants to hear by the
archive it is inspecting, and the member that gets extracted is not the member
that was approved.

So the listing is read as a rigid format, and nothing about it is repaired:

  * it comes from `-slt -ba`, so there is no header and no archive block;
  * it is split on newlines only, and read with newline translation off, so a
    name carrying a carriage return stays one line instead of becoming two;
  * every line has to be `Key = value`, the field name has to be one 7-Zip
    prints for a member, and no field may appear twice in one member, because a
    repeated field is a name that broke out of its line;
  * the block has to start with Path and then Size, which is the order 7-Zip
    prints and the one place a name cannot insert anything: a name is printed
    on the Path line, so anything that appears between Path and Size came out
    of the name and the name was therefore not fully seen;
  * the listing must hold exactly one member block, checked before the name is
    looked at, because a forged listing hides the character that would
    otherwise give it away;
  * the member has to be a bare `.img` filename matching
    ``^[A-Za-z0-9][A-Za-z0-9._-]*\\.img$``, which excludes control characters,
    slashes, `..` and absolute paths by construction rather than by cleaning
    them up;
  * it has to be a regular file, with no link target and a numeric size.

The workflow then checks the extracted file against the name and size printed
here, so what lands on disk has to be the member this script approved.
"""

import re
import sys

# a bare image filename and nothing else: no directory part, no control
# characters, no leading dot, no ".." by construction
MEMBER_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.img$")
FIELD_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 ]*$")
# the fields 7-Zip prints for a member, in the order it prints them. A member's
# name is printed into the middle of the listing, so anything that appears
# between Path and Size came out of the name, not out of the archive.
FIELDS = {
    "Path",
    "Size",
    "Packed Size",
    "Modified",
    "Created",
    "Accessed",
    "Attributes",
    "CRC",
    "Encrypted",
    "Comment",
    "Method",
    "Block",
    "Host OS",
    "Version",
    "Volume Index",
    "Offset",
    "Folder",
    "Files",
    "Symbolic Link",
    "Hard Link",
    "Alternate Stream",
    "Anti",
}
UNIX_MODE = re.compile(r"^[-dlpscb][rwxsStT-]{9}$")
LINK_KEYS = ("Symbolic Link", "Hard Link", "Link")
REQUIRED = ("Path", "Attributes", "Size")


def parse(stream):
    """(blocks, problems): the member blocks of a `-slt -ba` listing, strictly read."""
    blocks = []
    current = {}
    problems = []
    # split on "\n" only: str.splitlines() also splits on a bare carriage
    # return, which a member name can carry, and a name that splits into two
    # lines here would be read as two fields instead of one name
    for number, line in enumerate(stream.split("\n"), 1):
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        if " = " not in line:
            problems.append(
                "line %d of the listing is not 'Key = value': %r" % (number, line[:120])
            )
            continue
        key, value = line.split(" = ", 1)
        key = key.strip()
        if not FIELD_NAME.match(key):
            problems.append(
                "line %d of the listing has a field name that is not a plain name: %r"
                % (number, key[:80])
            )
            continue
        if key not in FIELDS:
            problems.append(
                "line %d of the listing has a field 7-Zip does not print for a "
                "member: %r" % (number, key[:80])
            )
            continue
        if key in current:
            problems.append(
                "member %d repeats the %r field, which one member cannot do"
                % (len(blocks) + 1, key)
            )
            continue
        current[key] = value
    if current:
        blocks.append(current)
    return blocks, problems


def judge(stream):
    """(member name, size, []) or (None, None, [problems])."""
    blocks, problems = parse(stream)
    if problems:
        return None, None, problems

    # before the name is looked at: a forged listing is what hides a name that
    # would have failed the whitelist
    if len(blocks) != 1:
        return None, None, [
            "the listing holds %d member blocks and exactly one is expected: one "
            "member is one block, so a name that prints extra blocks is refused "
            "rather than read" % len(blocks)
        ]

    member = blocks[0]
    missing = [key for key in REQUIRED if key not in member]
    if missing:
        return None, None, ["the member block is missing %s" % ", ".join(missing)]

    # 7-Zip prints Path first and Size second. A name cannot insert anything
    # after Size, so a field sitting between them came out of the name: this is
    # what a name carrying a carriage return, or one that looks like a field,
    # would do, and it means the name was not fully seen.
    order = list(member)
    if order[0] != "Path" or order[1] != "Size":
        return None, None, [
            "the member block starts %s, not Path then Size: a name that prints "
            "fields of its own cannot be read as a name" % ", ".join(order[:4])
        ]

    problems = []
    name = member["Path"]
    if not MEMBER_NAME.match(name):
        problems.append(
            "the member is named %r, which is not a bare .img filename (letters, "
            "digits, dot, dash and underscore, ending in .img)" % name
        )
    for key in LINK_KEYS:
        value = member.get(key, "")
        if value and value != "-":
            problems.append("the member is a link to %r" % value)

    attributes = member["Attributes"]
    mode = None
    for token in attributes.split():
        if UNIX_MODE.match(token):
            mode = token
    if mode is not None:
        if mode[0] == "l":
            problems.append("the member is a symbolic link")
        elif mode[0] == "d":
            problems.append("the member is a directory, not the image")
        elif mode[0] != "-":
            problems.append("the member is not a regular file (mode %r)" % mode)
    elif "D" in attributes or "L" in attributes:
        problems.append(
            "the member is a directory or a reparse point (attributes %r)" % attributes
        )

    size = member["Size"].strip()
    if not size.isdigit():
        problems.append("the member's size %r is not a number of bytes" % size)

    if problems:
        return None, None, problems
    return name, int(size), []


def main(argv):
    if len(argv) != 2:
        print("usage: %s <listing.txt>" % argv[0], file=sys.stderr)
        return 2
    try:
        # newline="" keeps a bare carriage return in the text: universal newline
        # translation would turn it into a line break, which is exactly what a
        # member name carrying one relies on
        with open(argv[1], "r", encoding="utf-8", errors="replace", newline="") as handle:
            listing = handle.read()
    except OSError as exc:
        print("cannot read %s: %s" % (argv[1], exc), file=sys.stderr)
        return 1

    name, size, problems = judge(listing)
    if problems:
        print("refusing to extract this archive:", file=sys.stderr)
        for problem in problems:
            print("  - %s" % problem, file=sys.stderr)
        return 1
    print("archive holds exactly one regular file: %s (%d bytes)" % (name, size), file=sys.stderr)
    print("ARCHIVE_MEMBER=%s" % name)
    print("ARCHIVE_MEMBER_SIZE=%d" % size)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
