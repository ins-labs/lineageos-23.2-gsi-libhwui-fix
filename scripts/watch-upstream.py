#!/usr/bin/env python3
"""Decide whether upstream has published a LineageOS 23.2 GSI we have not built.

    watch-upstream.py <upstream-rss.xml> <releases.json>

Prints GitHub Actions output lines on stdout and a readable summary on stderr.

Exit status is 0 when both inputs were read and a decision was made, and 2 when
either input is unusable. A run that cannot read upstream must fail loudly
rather than report "nothing to do".

The comparison is derived from what the repository has already published, so
there is no state file to drift out of step with the releases:

  * the baseline is the newest release whose tag names an upstream build
    (``vYYYY.MM.DD-lineage23.2-libhwuiN``), and
  * that release's notes carry the upstream file's md5 (``Upstream md5: ...``),
    so a rebuild upstream publishes under the same date is still noticed.

A build that failed leaves no release, so the next run tries again. A build that
succeeded leaves a release, so the next run finds nothing to do. Neither case
can loop.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET

UPSTREAM_RSS = (
    "https://sourceforge.net/projects/misterztr-gsi/rss?path=/LineageOS/Android%2016"
)
FILE_RE = re.compile(r"^LineageOS-23\.2-(\d{8})-VANILLA-EXT4-GSI\.7z$")
TAG_RE = re.compile(r"^v(\d{4})\.(\d{2})\.(\d{2})-lineage23\.2-libhwui")
MD5_RE = re.compile(r"upstream md5:\s*([0-9a-f]{32})", re.IGNORECASE)


def die(message):
    print("error: %s" % message, file=sys.stderr)
    sys.exit(2)


def note(message):
    print(message, file=sys.stderr)


def localname(tag):
    return tag.rsplit("}", 1)[-1]


def read_upstream(path):
    """Newest LineageOS 23.2 vanilla-ext4 build in MisterZtr's SourceForge folder."""
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:
        die("cannot parse the upstream release list (%s): %s" % (UPSTREAM_RSS, exc))

    best = None
    for item in root.iter():
        if localname(item.tag) != "item":
            continue
        fields = {"md5": None, "size": None}
        for child in item:
            name = localname(child.tag)
            if name in ("title", "link"):
                fields[name] = (child.text or "").strip()
            elif name == "content":
                fields["size"] = child.get("filesize")
        # the md5 sits inside <media:content>, not beside it
        for child in item.iter():
            if localname(child.tag) == "hash" and (child.get("algo") or "").lower() == "md5":
                fields["md5"] = (child.text or "").strip().lower()

        title = fields.get("title", "")
        link = fields.get("link", "")
        if not title or not link:
            continue
        basename = title.rsplit("/", 1)[-1]
        match = FILE_RE.match(basename)
        if not match:
            continue
        build_id = match.group(1)
        if best is None or build_id > best["build_id"]:
            best = {
                "build_id": build_id,
                "md5": fields["md5"],
                "size": fields["size"],
                "url": link,
                "name": basename,
            }

    if best is None:
        die(
            "no LineageOS-23.2-<date>-VANILLA-EXT4-GSI.7z in the upstream list; "
            "upstream may have renamed the build or moved the folder (%s)" % UPSTREAM_RSS
        )
    return best


def read_released(path):
    """Newest published upstream build named by a release tag, and its md5 if known."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            releases = json.load(handle)
    except Exception as exc:
        die("cannot parse this repository's release list: %s" % exc)
    if not isinstance(releases, list):
        die("this repository's release list is not a list of releases")

    best = None
    for release in releases:
        if release.get("draft"):
            continue
        tag = release.get("tag_name") or ""
        match = TAG_RE.match(tag)
        if not match:
            continue
        date = "".join(match.groups())
        body = release.get("body") or ""
        found = MD5_RE.search(body)
        candidate = {"date": date, "md5": found.group(1).lower() if found else None, "tag": tag}
        if best is None or date > best["date"]:
            best = candidate
    return best


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: %s <upstream-rss.xml> <releases.json>" % argv[0], file=sys.stderr)
        return 2

    upstream = read_upstream(argv[1])
    released = read_released(argv[2])

    newer = False
    if released is None:
        newer = True
        note("no release here names an upstream build yet: build it")
    elif upstream["build_id"] > released["date"]:
        newer = True
        note(
            "upstream %s is newer than the released build %s (%s)"
            % (upstream["build_id"], released["date"], released["tag"])
        )
    elif upstream["build_id"] == released["date"]:
        if released["md5"] is None:
            note(
                "upstream %s is the build already released as %s; its notes carry no "
                "upstream md5, so a same-date rebuild cannot be told apart and is not "
                "rebuilt" % (upstream["build_id"], released["tag"])
            )
        elif upstream["md5"] is not None and upstream["md5"] != released["md5"]:
            newer = True
            note(
                "upstream republished %s with a different file (md5 %s, released %s)"
                % (upstream["build_id"], upstream["md5"], released["md5"])
            )
        elif upstream["md5"] is None:
            note(
                "upstream %s is the build already released as %s; the upstream list "
                "gave no md5, so a same-date rebuild cannot be told apart and is not "
                "rebuilt" % (upstream["build_id"], released["tag"])
            )
        else:
            note(
                "upstream %s is the build already released as %s (same md5)"
                % (upstream["build_id"], released["tag"])
            )
    else:
        note(
            "upstream %s is older than the released build %s (%s): nothing to do"
            % (upstream["build_id"], released["date"], released["tag"])
        )

    if upstream["md5"] is None:
        note("warning: the upstream list gave no md5 for %s" % upstream["name"])

    date = upstream["build_id"]
    outputs = {
        "newer": "true" if newer else "false",
        "build_id": date,
        "md5": upstream["md5"] or "",
        "source_url": upstream["url"],
        "tag": "v%s.%s.%s-lineage23.2-libhwui1" % (date[0:4], date[4:6], date[6:8]),
        "title": "LineageOS 23.2 %s.%s.%s (vanilla, ext4, arm64) with the libhwui memfd seal fix"
        % (date[0:4], date[4:6], date[6:8]),
    }
    note(
        "upstream newest: %s (%s bytes, md5 %s)"
        % (upstream["name"], upstream["size"], upstream["md5"])
    )
    note("decision: %s" % ("build" if newer else "nothing to do"))
    for key, value in outputs.items():
        print("%s=%s" % (key, value))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
