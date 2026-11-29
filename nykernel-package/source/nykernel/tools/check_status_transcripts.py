#!/usr/bin/env python3
"""check_status_transcripts.py -- keep the boot lines IMPLEMENTATION_STATUS.md
quotes honest, for the price of one pass over a log that already exists.

A transcript quoted from a boot is evidence about ONE build, and prose does not
survive a rebuild: each DEX increment appends to the demo's lines, so a section
written in November keeps quoting a `member refusals` sentence the boot stopped
printing, and a reader takes it for the current demo's answer. That drift is
silent, and it has already happened twice.

So a quoted line is one of exactly two things, and the doc has to say which:

  current      byte-identical to a line the boot under test printed. Nothing
               to declare; if the demo grows, the check goes red and the quote
               gets fixed.
  historical   NOT printed by this boot, and the fence it lives in carries a
               marker naming when it was printed and what changed since:

                   <!-- transcript-at: 2026-11-26 -- the member-refusals
                        sentence grew with the duplicate rules -->

               The marker is a HTML comment: invisible in the rendered doc,
               explicit in the source, and required for EVERY fence holding a
               stale line -- a section cannot go quiet about being old.

The rule is enforced in both directions: a fence marked historical whose every
quoted line is printed by this boot is ALSO refused. Otherwise a marker left
behind by a fixed quote would claim staleness that is no longer true, and the
next reader would distrust the current lines too.

What this checks is exactly the dex-demo lines, not every line in the file:
`experimental dex-demo:` and `experimental dex-demo self-test:` are prefix
lines the kernel prints verbatim, whereas the win32 demo and the gate's own
output arrive split across several lines and would need a different rule. The
scope is stated here so the PASS below is not read as a claim about more.

Usage:
  tools/check_status_transcripts.py                    # this tree's doc + last gate log
  tools/check_status_transcripts.py --doc IMPLEMENTATION_STATUS.md \\
                                    --transcript target/qemu-test-stdout.log
  tools/check_status_transcripts.py --self-test        # the check's own controls

Exit status is 0 only when every quoted dex-demo line is accounted for, 1 when
one is not (each problem names its line, its section and the drift), and 2 when
the inputs themselves are missing -- never a silent pass.
"""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from pathlib import Path

PREFIX = "  experimental dex-demo"
FENCE = "```"
MARKER_PREFIX = "<!-- transcript-at:"
MARKER = re.compile(r"^<!-- transcript-at: (\d{4}-\d{2}-\d{2}) -- (\S.{14,}?) -->$")


def collect_fences(lines):
    """Every fenced block holding dex-demo lines, with where it starts.

    Returns dicts of start (1-based line of the opening fence), section (the
    last `## ` heading above it), marker (the line directly above the opening
    fence, stripped -- the only place a marker is honoured), and lines, the
    (line_number, text) pairs of the dex-demo lines inside.
    """
    fences = []
    section = ""
    current = None
    in_fence = False
    for number, raw in enumerate(lines, 1):
        text = raw.rstrip()
        if not in_fence and text.startswith("## "):
            section = text[3:]
        if text.startswith(FENCE):
            if not in_fence:
                in_fence = True
                current = {
                    "start": number,
                    "section": section,
                    "marker": lines[number - 2].strip() if number >= 2 else "",
                    "lines": [],
                }
            else:
                in_fence = False
                if current["lines"]:
                    fences.append(current)
                current = None
            continue
        if in_fence and text.startswith(PREFIX):
            current["lines"].append((number, text))
    return fences


def analyse(lines, transcript):
    """The rules, as a list of problems. Empty means the quotes are honest."""
    printed = {line.rstrip() for line in transcript}
    problems = []
    for fence in collect_fences(lines):
        stale = [(n, t) for n, t in fence["lines"] if t not in printed]
        marked = fence["marker"].startswith(MARKER_PREFIX)
        here = (f'the fenced transcript at line {fence["start"]} under '
                f'"{fence["section"]}"')
        if stale and not marked:
            for number, text in stale:
                problems.append(
                    f"line {number} quotes a line this boot does not print, and "
                    f"{here} carries no transcript-at marker: {text[:100]}..."
                )
        if stale and marked and not MARKER.match(fence["marker"]):
            problems.append(
                f"{here} has a malformed transcript-at marker (want "
                f"'<!-- transcript-at: YYYY-MM-DD -- what changed since -->'): "
                f"{fence['marker'][:100]}"
            )
        if not stale and marked:
            problems.append(
                f"{here} is marked historical, but every dex-demo line in it is "
                f"printed by this boot -- drop the marker"
            )
    return problems


SELF_TEST_CASES = []


def _case(name, expect_problems, doc, transcript):
    SELF_TEST_CASES.append((name, expect_problems, doc, transcript))


def self_test():
    boot = ["  experimental dex-demo: member refusals -- a repeated index refused ClassDataDuplicateMember -- OK"]
    current = boot[0]
    stale = "  experimental dex-demo: member refusals -- code_item(0) refused CodeItemOutOfBounds -- OK"
    good_marker = "<!-- transcript-at: 2026-11-28 -- the cross-list clause was appended after this run -->"
    short_marker = "<!-- transcript-at: 2026-11-28 -- too short -->"

    _case("a line this boot printed needs no marker", False,
          ["## S (2026-11-29)", "", FENCE, current, FENCE], boot)
    _case("a stale line with no marker is refused", True,
          ["## S (2026-11-28)", "", FENCE, stale, FENCE], boot)
    _case("a stale line under a stated marker passes", False,
          ["## S (2026-11-28)", "", good_marker, FENCE, stale, FENCE], boot)
    _case("a malformed marker is refused", True,
          ["## S (2026-11-28)", "", short_marker, FENCE, stale, FENCE], boot)
    _case("a marker over lines that are all current is refused", True,
          ["## S (2026-11-29)", "", good_marker, FENCE, current, FENCE], boot)
    _case("a mixed fence needs -- and accepts -- a marker", False,
          ["## S (2026-11-29)", "", good_marker, FENCE, current, stale, FENCE], boot)
    _case("a mixed fence without a marker is refused", True,
          ["## S (2026-11-29)", "", FENCE, current, stale, FENCE], boot)

    failures = []
    for name, expect, doc, transcript in SELF_TEST_CASES:
        problems = analyse(doc, transcript)
        if bool(problems) != expect:
            failures.append(
                f"{name}: expected {'a refusal' if expect else 'no refusal'}, "
                f"got {problems or 'none'}"
            )
    if failures:
        for failure in failures:
            print(f"FAIL: self-test case -- {failure}")
        print(f"FAIL: transcript-doc check self-test: {len(failures)} of "
              f"{len(SELF_TEST_CASES)} cases answered wrongly")
        return 1
    print(f"PASS: transcript-doc check self-test: {len(SELF_TEST_CASES)} cases "
          f"answered as required")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--doc", default="IMPLEMENTATION_STATUS.md")
    parser.add_argument("--transcript", default="target/qemu-test-stdout.log")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    doc = Path(args.doc)
    log = Path(args.transcript)
    for path, what in ((doc, "doc"), (log, "boot transcript")):
        if not path.is_file():
            print(f"FAIL: the {what} {path} does not exist; the check needs it "
                  f"and will not pass without it")
            return 2

    lines = doc.read_text(encoding="utf-8", errors="replace").splitlines()
    transcript = log.read_text(encoding="utf-8", errors="replace").splitlines()

    fences = collect_fences(lines)
    quoted = [n for f in fences for n, _ in f["lines"]]
    problems = analyse(lines, transcript)
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        print(f"FAIL: {len(problems)} dex-demo quote(s) in {doc} are not "
              f"accounted for by {log}")
        return 1

    printed = {line.rstrip() for line in transcript}
    current = sum(1 for _, text in ((n, t) for f in fences for n, t in f["lines"])
                  if text in printed)
    print(f"PASS: every dex-demo line quoted in {doc.name} is either printed by "
          f"the boot under test or marked historical with a transcript-at reason")
    print(f"  ({len(quoted)} quoted line(s): {current} as this boot printed them, "
          f"{len(quoted) - current} marked historical)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
