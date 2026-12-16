#!/usr/bin/env python3
"""Decide whether upstream has published a LineageOS 23.2 GSI we have not built.

    watch-upstream.py <upstream-rss.xml> <releases.json>

Prints GitHub Actions output lines on stdout and a readable summary on stderr.

Exit status is 0 when both inputs were read and a decision was made, and 2 when
either input is unusable. A run that cannot read upstream must fail loudly
rather than report "nothing to do".

Nothing read from the feed is passed through as-is. The build id has to be eight
digits, the md5 has to be a lowercase hex digest, and the download URL is built
here from the build id rather than taken from the feed; the feed's own link has
to match it. A value that fails any of those checks stops the run.

The comparison is derived from what the repository has already published, so
there is no state file to drift out of step with the releases:

  * the baseline is the newest release whose tag names an upstream build
    (``vYYYY.MM.DD-lineage23.2-libhwuiN``), and
  * that release's notes carry the upstream file's md5 (``Upstream md5: ...``),
    so a rebuild upstream publishes under the same date is still noticed.

A build that failed leaves no release, so the next run tries again. A build that
succeeded leaves a release, so the next run finds nothing to do. A same-date
republish increments the libhwui counter, so it publishes under a new tag
instead of colliding with the release it supersedes.
"""

import json
import re
import sys
import xml.etree.ElementTree as ET

UPSTREAM_RSS = (
    "https://sourceforge.net/projects/misterztr-gsi/rss?path=/LineageOS/Android%2016"
)
FOLDER = "/LineageOS/Android 16/"
SOURCE_BASE = (
    "https://sourceforge.net/projects/misterztr-gsi/files/LineageOS/Android%2016/"
)
SOURCE_URL = SOURCE_BASE + "LineageOS-23.2-{}-VANILLA-EXT4-GSI.7z/download"
FILE_RE = re.compile(r"^LineageOS-23\.2-(\d{8})-VANILLA-EXT4-GSI\.7z$")
TAG_RE = re.compile(r"^v(\d{4})\.(\d{2})\.(\d{2})-lineage23\.2-libhwui(\d+)$")
NOTES_MD5_RE = re.compile(r"upstream md5:\s*([0-9a-f]{32})", re.IGNORECASE)
FEED_MD5_RE = re.compile(r"^[0-9a-f]{32}$")
RELEASE_PAGE = 100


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
        fields = {"md5": None, "size": None, "title": "", "link": ""}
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

        title = fields["title"]
        if not title:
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
                "link": fields["link"],
                "name": basename,
            }

    if best is None:
        die(
            "no LineageOS-23.2-<date>-VANILLA-EXT4-GSI.7z in the upstream list; "
            "upstream may have renamed the build or moved the folder (%s)" % UPSTREAM_RSS
        )

    if not re.match(r"^\d{8}$", best["build_id"]):
        die("upstream build id %r is not a date" % best["build_id"])

    if best["md5"] is not None and not FEED_MD5_RE.match(best["md5"]):
        die("the upstream md5 for %s is not a hex digest" % best["name"])

    best["url"] = SOURCE_URL.format(best["build_id"])
    if best["link"] != best["url"]:
        die(
            "the upstream link for %s is not the expected download URL "
            "(feed said %r)" % (best["name"], best["link"])
        )

    return best


def read_released(path):
    """Every published release that names an upstream build, newest first."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            releases = json.load(handle)
    except Exception as exc:
        die("cannot parse this repository's release list: %s" % exc)
    if not isinstance(releases, list):
        die("this repository's release list is not a list of releases")
    if len(releases) >= RELEASE_PAGE:
        die(
            "the release list came back at its %d-release page size, so older releases "
            "were not read and the comparison would be wrong; paginate before relying "
            "on it" % RELEASE_PAGE
        )

    parsed = []
    for release in releases:
        if release.get("draft"):
            continue
        tag = release.get("tag_name") or ""
        match = TAG_RE.match(tag)
        if not match:
            continue
        found = NOTES_MD5_RE.search(release.get("body") or "")
        parsed.append(
            {
                "date": "".join(match.group(1, 2, 3)),
                "counter": int(match.group(4)),
                "tag": tag,
                "md5": found.group(1).lower() if found else None,
            }
        )

    if not parsed:
        return None

    newest = max(parsed, key=lambda release: (release["date"], release["counter"]))
    highest = {}
    for release in parsed:
        highest[release["date"]] = max(
            highest.get(release["date"], 0), release["counter"]
        )
    return {"newest": newest, "highest": highest}


def main(argv):
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print("usage: %s <upstream-rss.xml> <releases.json>" % argv[0], file=sys.stderr)
        return 2

    upstream = read_upstream(argv[1])
    released = read_released(argv[2])
    newest = released["newest"] if released else None
    build_id = upstream["build_id"]

    newer = False
    counter = 1
    if newest is None:
        newer = True
        note("no release here names an upstream build yet: build it")
    elif build_id > newest["date"]:
        newer = True
        note(
            "upstream %s is newer than the released build %s (%s)"
            % (build_id, newest["date"], newest["tag"])
        )
    elif build_id == newest["date"]:
        if newest["md5"] is None:
            note(
                "upstream %s is the build already released as %s; that release's notes "
                "carry no upstream md5, so a same-date republish cannot be told apart "
                "and is not rebuilt" % (build_id, newest["tag"])
            )
        elif upstream["md5"] is None:
            note(
                "upstream %s is the build already released as %s; the upstream list "
                "gave no md5, so a same-date republish cannot be told apart and is not "
                "rebuilt" % (build_id, newest["tag"])
            )
        elif upstream["md5"] != newest["md5"]:
            newer = True
            counter = released["highest"].get(build_id, 1) + 1
            note(
                "upstream republished %s with a different file (md5 %s, released %s): "
                "publishing as counter %d" % (build_id, upstream["md5"], newest["md5"], counter)
            )
        else:
            note(
                "upstream %s is the build already released as %s (same md5)"
                % (build_id, newest["tag"])
            )
    else:
        note(
            "upstream %s is older than the released build %s (%s): nothing to do"
            % (build_id, newest["date"], newest["tag"])
        )

    if newer and upstream["md5"] is None:
        die(
            "the upstream list gave no md5 for %s, and a release built without one "
            "would record no baseline: a later same-date republish could never be "
            "detected, so this build is refused" % upstream["name"]
        )

    date = build_id
    outputs = {
        "newer": "true" if newer else "false",
        "build_id": date,
        "md5": upstream["md5"] or "",
        "source_url": upstream["url"],
        "tag": "v%s.%s.%s-lineage23.2-libhwui%d"
        % (date[0:4], date[4:6], date[6:8], counter),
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
