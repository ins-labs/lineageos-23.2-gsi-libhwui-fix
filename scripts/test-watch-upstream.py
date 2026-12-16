#!/usr/bin/env python3
"""Tests for watch-upstream.py: the decision that starts a rebuild, and the ones that must not.

    python3 scripts/test-watch-upstream.py

Each case writes a small upstream RSS, a small release list and (when it matters)
a tag list into a temporary directory, runs the watcher, and checks the output
lines and the exit status. Every case pins --now, so the suite does not change
its mind as the clock moves. No network, no GitHub, no build.
"""

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WATCHER = os.path.join(HERE, "watch-upstream.py")

# every case runs as if it were this day, so dates in the fixtures stay plausible
DEFAULT_NOW = "2026-06-01"

RSS_HEAD = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:media="http://video.search.yahoo.com/mrss/" xmlns:files="https://sourceforge.net/api/files.rdf#">
  <channel>
    <title>MisterZtr-GSI</title>
"""

RSS_TAIL = """  </channel>
</rss>
"""


def item(build_id, variant, fs, md5="0" * 32, size="1167859370", link=None):
    name = "LineageOS-23.2-%s-%s-%s-GSI.7z" % (build_id, variant, fs)
    if link is None:
        link = (
            "https://sourceforge.net/projects/misterztr-gsi/files/LineageOS/"
            "Android%2016/" + name + "/download"
        )
    digest = "" if md5 is None else '<media:hash algo="md5">%s</media:hash>' % md5
    return """    <item>
      <title><![CDATA[/LineageOS/Android 16/%s]]></title>
      <link>%s</link>
      <description><![CDATA[/LineageOS/Android 16/%s]]></description>
      <media:content url="%s" filesize="%s">%s</media:content>
    </item>
""" % (name, link, name, link, size, digest)


def rss(*items):
    return RSS_HEAD + "".join(items) + RSS_TAIL


def release(tag, body="", draft=False):
    return {"tag_name": tag, "body": body, "draft": draft}


def notes(md5=None):
    if md5 is None:
        return "A release that predates the watcher and names no upstream md5."
    return "Upstream build id: 20260524\nUpstream md5: %s\n" % md5


def tags(*names):
    return "".join(
        "%040x\trefs/tags/%s\n" % (index + 1, name) for index, name in enumerate(names)
    )


CASES = []


def case(name, upstream_xml, releases, want_exit, want=None, want_stderr=None, tag_list=None, now=None):
    CASES.append((name, upstream_xml, releases, want_exit, want or {}, want_stderr, tag_list, now))


DEFAULT_ITEMS = [
    item("20260524", "VANILLA", "EXT4", md5="a" * 32),
    item("20260524", "VANILLA", "EROFS", md5="b" * 32),
    item("20260524", "GAPPS", "EXT4", md5="c" * 32),
    item("20260418", "VANILLA", "EXT4", md5="d" * 32),
]

case(
    "nothing published yet: build the newest upstream",
    rss(*DEFAULT_ITEMS),
    [],
    0,
    {"newer": "true", "build_id": "20260524", "tag": "v2026.05.24-lineage23.2-libhwui1"},
)

case(
    "the v2026.05.24 release with no md5 in its notes: same date is not rebuilt",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    0,
    {"newer": "false"},
)

case(
    "upstream publishes a newer date: build it as libhwui1",
    rss(*DEFAULT_ITEMS, item("20260612", "VANILLA", "EXT4", md5="e" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    0,
    {"newer": "true", "build_id": "20260612", "tag": "v2026.06.12-lineage23.2-libhwui1"},
)

case(
    "upstream republishes the same date with a different file: build it as libhwui2",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="f" * 32))],
    0,
    {"newer": "true", "build_id": "20260524", "tag": "v2026.05.24-lineage23.2-libhwui2"},
)

case(
    "a third republish of the same date goes to libhwui3",
    rss(*DEFAULT_ITEMS),
    [
        release("v2026.05.24-lineage23.2-libhwui2", notes(md5="f" * 32)),
        release("v2026.05.24-lineage23.2-libhwui1", notes(md5="1" * 32)),
    ],
    0,
    {"newer": "true", "tag": "v2026.05.24-lineage23.2-libhwui3"},
)

case(
    "upstream is the build already released, same md5: nothing to do",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    0,
    {"newer": "false"},
)

case(
    "a release newer than upstream: nothing to do",
    rss(*DEFAULT_ITEMS),
    [release("v2026.06.12-lineage23.2-libhwui1", notes(md5="e" * 32))],
    0,
    {"newer": "false"},
)

case(
    "a draft release does not count as published",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32), draft=True)],
    0,
    {"newer": "true"},
)

case(
    "a draft release still holds its tag, so the next build goes past it",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32), draft=True)],
    0,
    {"newer": "true", "tag": "v2026.05.24-lineage23.2-libhwui2"},
    want_stderr="already taken",
)

case(
    "a tag with no release behind it holds the name too",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="f" * 32))],
    0,
    {"newer": "true", "tag": "v2026.05.24-lineage23.2-libhwui3"},
    tag_list=tags("v2026.05.24-lineage23.2-libhwui1", "v2026.05.24-lineage23.2-libhwui2"),
)

case(
    "a tag for another date does not move this date's counter",
    rss(*DEFAULT_ITEMS, item("20260612", "VANILLA", "EXT4", md5="e" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    0,
    {"newer": "true", "tag": "v2026.06.12-lineage23.2-libhwui1"},
    tag_list=tags("v2026.04.18-lineage23.2-libhwui1"),
)

case(
    "the newest release wins even when the list is out of order",
    rss(*DEFAULT_ITEMS, item("20260612", "VANILLA", "EXT4", md5="e" * 32)),
    [
        release("v2026.06.12-lineage23.2-libhwui1", notes(md5="e" * 32)),
        release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32)),
    ],
    0,
    {"newer": "false"},
)

case(
    "a release tag whose date does not exist: fail loudly",
    rss(*DEFAULT_ITEMS),
    [release("v2026.99.99-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
    want_stderr="not a real calendar date",
)

case(
    "a release tag dated far in the future: fail loudly",
    rss(*DEFAULT_ITEMS),
    [release("v2027.06.01-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
    want_stderr="more than 30 days after",
)

case(
    "a tag with trailing text is not one of ours",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.24-lineage23.2-libhwui1-extra", notes(md5="a" * 32))],
    0,
    {"newer": "true", "tag": "v2026.05.24-lineage23.2-libhwui1"},
)

case(
    "only gapps and erofs builds upstream: fail loudly",
    rss(
        item("20260524", "GAPPS", "EXT4", md5="c" * 32),
        item("20260524", "VANILLA", "EROFS", md5="b" * 32),
    ),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
)

case(
    "an empty upstream list: fail loudly",
    rss(),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
)

case(
    "unparseable upstream: fail loudly",
    "this is not xml",
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
)

case(
    "unparseable release list: fail loudly",
    rss(*DEFAULT_ITEMS),
    "{not json",
    2,
    {},
)

case(
    "an md5 that is not a hex digest: fail loudly",
    rss(item("20260524", "VANILLA", "EXT4", md5="not-a-hex-digest")),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
)

case(
    "a feed link that is not the expected download URL: fail loudly",
    rss(item("20260524", "VANILLA", "EXT4", md5="a" * 32, link="https://example.invalid/x.7z")),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
)

case(
    "a release list at the page limit: fail loudly rather than compare a partial list",
    rss(*DEFAULT_ITEMS),
    [release("v2026.05.%02d-lineage23.2-libhwui1" % (i % 28 + 1), notes()) for i in range(100)],
    2,
    {},
)

case(
    "a build id that is not a calendar date: fail loudly",
    rss(*DEFAULT_ITEMS, item("20261399", "VANILLA", "EXT4", md5="e" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
    want_stderr="not a real calendar date",
)

case(
    "a build dated far in the future: fail loudly rather than take it as the baseline",
    rss(*DEFAULT_ITEMS, item("99991231", "VANILLA", "EXT4", md5="e" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
    want_stderr="more than 30 days after",
)

case(
    "a build dated a few days ahead: still accepted",
    rss(*DEFAULT_ITEMS, item("20260605", "VANILLA", "EXT4", md5="e" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    0,
    {"newer": "true", "tag": "v2026.06.05-lineage23.2-libhwui1"},
)

case(
    "two feed items for one build id that disagree on md5: fail loudly",
    rss(*DEFAULT_ITEMS, item("20260524", "VANILLA", "EXT4", md5="9" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
    want_stderr="disagree on md5",
)

case(
    "two feed items for one build id with the same md5: fine",
    rss(*DEFAULT_ITEMS, item("20260524", "VANILLA", "EXT4", md5="a" * 32)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    0,
    {"newer": "false"},
)


XXE_FEED = """<?xml version="1.0"?>
<!DOCTYPE rss [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>
<rss version="2.0" xmlns:media="http://video.search.yahoo.com/mrss/"><channel><title>&xxe;</title>
<item><title><![CDATA[/LineageOS/Android 16/LineageOS-23.2-20260524-VANILLA-EXT4-GSI.7z]]></title>
<link>https://sourceforge.net/projects/misterztr-gsi/files/LineageOS/Android%2016/LineageOS-23.2-20260524-VANILLA-EXT4-GSI.7z/download</link>
<media:content filesize="1"><media:hash algo="md5">aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</media:hash></media:content>
</item></channel></rss>"""


def entity_bomb_feed(levels=10):
    """A nested entity bomb: ten levels of ten references is 10^9 characters."""
    declarations = ' <!ENTITY a0 "aaaaaaaaaa">\n'
    for level in range(1, levels):
        declarations += ' <!ENTITY a%d "%s">\n' % (
            level,
            "".join("&a%d;" % (level - 1) for _ in range(10)),
        )
    return (
        '<?xml version="1.0"?>\n<!DOCTYPE rss [\n%s]>\n'
        '<rss version="2.0" xmlns:media="http://video.search.yahoo.com/mrss/">'
        "<channel><title>&a%d;</title></channel></rss>" % (declarations, levels - 1)
    )


case(
    "a feed with an external entity: fail closed, read nothing",
    XXE_FEED,
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
    want_stderr="entity",
)

case(
    "a feed with a nested entity bomb: fail closed, expand nothing",
    entity_bomb_feed(),
    [release("v2026.05.24-lineage23.2-libhwui1", notes())],
    2,
    {},
    want_stderr="amplification",
)

case(
    "a build is needed but the feed gave no md5: refuse to build",
    rss(item("20260612", "VANILLA", "EXT4", md5=None)),
    [release("v2026.05.24-lineage23.2-libhwui1", notes(md5="a" * 32))],
    2,
    {},
)


def run_case(name, upstream_xml, releases, want_exit, want, want_stderr, tag_list, now):
    with tempfile.TemporaryDirectory() as tmp:
        rss_path = os.path.join(tmp, "upstream.xml")
        rel_path = os.path.join(tmp, "releases.json")
        with open(rss_path, "w", encoding="utf-8") as handle:
            handle.write(upstream_xml)
        with open(rel_path, "w", encoding="utf-8") as handle:
            if isinstance(releases, str):
                handle.write(releases)
            else:
                json.dump(releases, handle)

        command = [sys.executable, WATCHER, rss_path, rel_path]
        if tag_list is not None:
            tag_path = os.path.join(tmp, "tags.txt")
            with open(tag_path, "w", encoding="utf-8") as handle:
                handle.write(tag_list)
            command.append(tag_path)
        command += ["--now", now or DEFAULT_NOW]

        proc = subprocess.run(command, capture_output=True, text=True)

    problems = []
    if proc.returncode != want_exit:
        problems.append("exit %d, wanted %d" % (proc.returncode, want_exit))
    got = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            got[key] = value
    for key, value in want.items():
        if got.get(key) != value:
            problems.append("%s=%r, wanted %r" % (key, got.get(key), value))
    if want_exit == 2 and "error:" not in proc.stderr:
        problems.append("exited 2 without an error message on stderr")
    if want_stderr is not None and want_stderr not in proc.stderr:
        problems.append("stderr did not mention %r" % want_stderr)

    if problems:
        print("FAIL  %s" % name)
        for problem in problems:
            print("        %s" % problem)
        print("        stderr: %s" % proc.stderr.strip().replace("\n", "\n                "))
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
