#!/usr/bin/env python3
"""Decide whether upstream has published a LineageOS 23.2 GSI we have not built.

    watch-upstream.py <upstream-rss.xml> <releases.json> [tags.txt] [--now YYYY-MM-DD]

Prints GitHub Actions output lines on stdout and a readable summary on stderr.
`tags.txt` is optional: the output of `git ls-remote --tags`, so that a tag which
exists without a release still counts as a name already taken. `--now` fixes
today's date for the tests; without it the date is read from the clock.

Exit status is 0 when both inputs were read and a decision was made, and 2 when
either input is unusable. A run that cannot read upstream must fail loudly
rather than report "nothing to do".

Nothing read from the feed is passed through as-is. The build id has to be eight
digits naming a real calendar date and not a date in the future, the md5 has to
be a lowercase hex digest, and the download URL is built here from the build id
rather than taken from the feed; the feed's own link has to match it. Two items
claiming the same build id with different md5s stop the run instead of one of
them being taken. A value that fails any of those checks stops the run.

The comparison is derived from what the repository has already published, so
there is no state file to drift out of step with the releases:

  * the baseline is the newest published release whose tag names an upstream
    build (``vYYYY.MM.DD-lineage23.2-libhwuiN``), and
  * that release's notes carry the upstream file's md5 (``Upstream md5: ...``),
    so a rebuild upstream publishes under the same date is still noticed.

A build that failed leaves no release, so the next run tries again. A build that
succeeded leaves a release, so the next run finds nothing to do. A same-date
republish increments the libhwui counter, so it publishes under a new tag
instead of colliding with the release it supersedes.

The counter is taken over every name that is already taken for that date, not
just published releases: a draft release, and a tag with no release behind it,
both hold their name, and planning a tag that already exists would only fail
later at the publish step.
"""

import datetime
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
# A build dated further ahead than this is not a build, it is a typo or a
# poisoned feed entry: as the baseline it would block every real build after it.
MAX_FUTURE_DAYS = 30


def die(message):
    print("error: %s" % message, file=sys.stderr)
    sys.exit(2)


def note(message):
    print(message, file=sys.stderr)


def localname(tag):
    return tag.rsplit("}", 1)[-1]


def parse_date(value, what):
    """A real calendar date from YYYYMMDD (or YYYY-MM-DD), or a hard failure."""
    for pattern in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(value, pattern).date()
        except (TypeError, ValueError):
            continue
    die("%s %r is not a real calendar date (YYYYMMDD)" % (what, value))


def utc_today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def read_upstream(path, today=None):
    """Newest LineageOS 23.2 vanilla-ext4 build in MisterZtr's SourceForge folder."""
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:
        die("cannot parse the upstream release list (%s): %s" % (UPSTREAM_RSS, exc))

    candidates = []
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
        candidates.append(
            {
                "build_id": match.group(1),
                "md5": fields["md5"],
                "size": fields["size"],
                "link": fields["link"],
                "name": basename,
            }
        )

    if not candidates:
        die(
            "no LineageOS-23.2-<date>-VANILLA-EXT4-GSI.7z in the upstream list; "
            "upstream may have renamed the build or moved the folder (%s)" % UPSTREAM_RSS
        )

    # Two items for one build id are two different files claiming one date. The
    # first would be built and recorded as the baseline, and the second would
    # then look like a same-date republish for ever.
    grouped = {}
    for candidate in candidates:
        grouped.setdefault(candidate["build_id"], []).append(candidate)
    for build_id, group in sorted(grouped.items()):
        if len(group) < 2:
            continue
        digests = sorted({(item["md5"] or "(no md5)") for item in group})
        if len(digests) > 1:
            die(
                "the upstream list carries %d items for build %s that disagree on "
                "md5 (%s): refusing to guess which file is that build"
                % (len(group), build_id, ", ".join(digests))
            )

    best = max(candidates, key=lambda candidate: candidate["build_id"])
    build_date = parse_date(best["build_id"], "upstream build id")
    today = today or utc_today()
    if build_date > today + datetime.timedelta(days=MAX_FUTURE_DAYS):
        die(
            "upstream build id %s is dated %s, more than %d days after %s: a build "
            "that far in the future is not a build this repository should take as "
            "its baseline, because nothing dated before it would ever be built again"
            % (best["build_id"], build_date.isoformat(), MAX_FUTURE_DAYS, today.isoformat())
        )

    if best["md5"] is not None and not FEED_MD5_RE.match(best["md5"]):
        die("the upstream md5 for %s is not a hex digest" % best["name"])

    best["url"] = SOURCE_URL.format(best["build_id"])
    if best["link"] != best["url"]:
        die(
            "the upstream link for %s is not the expected download URL "
            "(feed said %r)" % (best["name"], best["link"])
        )

    return best


def read_released(path, today=None):
    """Every release that names an upstream build, and every counter it holds."""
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
        tag = release.get("tag_name") or ""
        match = TAG_RE.match(tag)
        if not match:
            continue
        found = NOTES_MD5_RE.search(release.get("body") or "")
        date = "".join(match.group(1, 2, 3))
        # the same date checks the upstream feed gets: a release tagged with a
        # date that does not exist, or one far in the future, would become the
        # baseline and nothing dated before it would ever be built again
        build_date = parse_date(date, "the date in release tag %s" % tag)
        horizon = (today or utc_today()) + datetime.timedelta(days=MAX_FUTURE_DAYS)
        if build_date > horizon:
            die(
                "release tag %s names %s, more than %d days after %s: it would be "
                "taken as the newest build here and nothing dated before it would "
                "ever be built again"
                % (tag, build_date.isoformat(), MAX_FUTURE_DAYS, (today or utc_today()).isoformat())
            )
        parsed.append(
            {
                "date": date,
                "counter": int(match.group(4)),
                "tag": tag,
                "md5": found.group(1).lower() if found else None,
                "draft": bool(release.get("draft")),
            }
        )

    published = [release for release in parsed if not release["draft"]]
    newest = max(published, key=lambda r: (r["date"], r["counter"])) if published else None
    return {"newest": newest, "highest": highest_counters(parsed)}


def highest_counters(entries):
    """The highest counter used per date, drafts and bare tags included."""
    highest = {}
    for entry in entries:
        highest[entry["date"]] = max(highest.get(entry["date"], 0), entry["counter"])
    return highest


def read_tags(path):
    """Counters held by tag refs, so a tag with no release still reserves its name."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except Exception as exc:
        die("cannot read the tag list %s: %s" % (path, exc))

    entries = []
    for line in lines:
        parts = line.split()
        if len(parts) != 2:
            continue
        name = parts[1].rsplit("refs/tags/", 1)[-1]
        match = TAG_RE.match(name)
        if not match:
            continue
        entries.append(
            {
                "date": "".join(match.group(1, 2, 3)),
                "counter": int(match.group(4)),
                "tag": name,
            }
        )
    return highest_counters(entries)


def parse_args(argv):
    """Positional inputs plus the optional --now test hook."""
    positional = []
    today = None
    index = 1
    while index < len(argv):
        argument = argv[index]
        if argument == "--now":
            index += 1
            if index >= len(argv):
                die("--now needs a date, as YYYY-MM-DD")
            today = parse_date(argv[index], "--now date")
        elif argument.startswith("--now="):
            today = parse_date(argument.split("=", 1)[1], "--now date")
        else:
            positional.append(argument)
        index += 1
    return positional, today


def main(argv):
    positional, today = parse_args(argv)
    if len(positional) not in (2, 3):
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        print(
            "usage: %s <upstream-rss.xml> <releases.json> [tags.txt] [--now YYYY-MM-DD]"
            % argv[0],
            file=sys.stderr,
        )
        return 2

    upstream = read_upstream(positional[0], today)
    released = read_released(positional[1], today)
    taken = dict(released["highest"])
    if len(positional) == 3 and positional[2] not in ("", "-"):
        for date, counter in read_tags(positional[2]).items():
            taken[date] = max(taken.get(date, 0), counter)

    newest = released["newest"]
    build_id = upstream["build_id"]
    counter = taken.get(build_id, 0) + 1

    newer = False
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
            note(
                "upstream republished %s with a different file (md5 %s, released %s): "
                "publishing as counter %d"
                % (build_id, upstream["md5"], newest["md5"], counter)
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
    if newer and counter > 1:
        note(
            "the name libhwui%d for %s is already taken by a draft release or a tag, "
            "so this publishes as libhwui%d" % (counter - 1, date, counter)
        )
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
