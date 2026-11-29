#!/usr/bin/env bash
#
# make_d8_fixture.sh -- rebuild userprog/classes_d8.dex, the one DEX fixture in
# this repository that a third-party compiler laid out.
#
# The other six are written by tools/make_dex_fixture.py, which is also where
# their offsets come from: the builder puts every byte where it means to, and
# chooses which format features to exercise. This one is NOT built that way. It
# is what `javac` + Android's `d8` emit for tools/dex-origin/Beacon.java, so the
# kernel's parser reads a layout -- and a set of DEBUG OPCODES -- that no one
# here selected. The first boot of it found a real bug:
#
#   advance()'s debug_info contains DBG_END_LOCAL (0x05), which dex.rs refused
#   as part of an "undefined" 0x05..=0x08 range. The format defines all four
#   (END_LOCAL, RESTART_LOCAL, SET_PROLOGUE_END, SET_EPILOGUE_BEGIN)
#   -- https://source.android.com/docs/core/runtime/dex-format
#
# That is the whole reason this fixture exists: a self-authored file can only
# confirm the author's reading of the format.
#
# Usage:
#   tools/make_d8_fixture.sh <java-bin-dir> <r8.jar>
#
# <java-bin-dir> holds javac and java (a JDK 17 is enough; nothing is added to
# the kernel's build), and <r8.jar> is the R8 release jar that contains d8. The
# versions used for the committed file:
#
#   JDK  Eclipse Temurin 17.0.21.1+2
#   d8   8.3.37   https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.3.37/r8-8.3.37.jar
#
# Neither is vendored and neither is a build dependency: this script is a
# provenance record, not a step in build.sh. It refuses output that does not
# reproduce the committed file byte for byte, so a newer d8 (which would lay the
# file out differently, and may emit more debug opcodes) is reported instead of
# silently replacing the specimen the demo's assertions describe.
set -euo pipefail
cd "$(dirname "$0")/.."

JAVA_BIN="${1:-}"
R8_JAR="${2:-}"
if [[ -z "$JAVA_BIN" || -z "$R8_JAR" ]]; then
    echo "usage: tools/make_d8_fixture.sh <java-bin-dir> <r8.jar>" >&2
    echo "  e.g. tools/make_d8_fixture.sh /tmp/jdk-17.0.21.1+2/bin /tmp/r8-8.3.37.jar" >&2
    exit 2
fi
for tool in javac java; do
    if [[ ! -x "$JAVA_BIN/$tool" && ! -x "$JAVA_BIN/$tool.exe" ]]; then
        echo "FAIL: no $tool in $JAVA_BIN" >&2
        exit 2
    fi
done
if [[ ! -f "$R8_JAR" ]]; then
    echo "FAIL: $R8_JAR is not a file" >&2
    exit 2
fi

EXPECTED_SHA256="6b012382f83bc556449cfcc470d6281a2a9905a332ac00ccb2a1d4783d16e623"
EXPECTED_SIZE=1036

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# -g is not decoration: it is what makes d8 emit the debug_info stream this
# fixture exists to exercise (and --release 8 keeps the class file inside the
# range the pinned d8 accepts). It also makes the SOURCE's line layout part of
# the fixture: javac puts a line number in every debug position, so adding a
# line above the class -- a comment included -- changes the DEX and fails the
# digest check below. Keep tools/dex-origin/Beacon.java's code where it is and
# put prose after the class.
"$JAVA_BIN/javac" --release 8 -g -d "$work/classes" tools/dex-origin/Beacon.java
mkdir -p "$work/dex"
"$JAVA_BIN/java" -cp "$R8_JAR" com.android.tools.r8.D8 \
    --min-api 21 --output "$work/dex" "$work/classes/dev/nyrqis/probe/Beacon.class"

size="$(wc -c < "$work/dex/classes.dex" | tr -d ' ')"
sha="$(python3 - "$work/dex/classes.dex" <<'PY'
import hashlib, pathlib, sys
print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())
PY
)"
echo "rebuilt: $size bytes, sha256 $sha"
echo "committed: $EXPECTED_SIZE bytes, sha256 $EXPECTED_SHA256"

if [[ "$size" != "$EXPECTED_SIZE" || "$sha" != "$EXPECTED_SHA256" ]]; then
    echo "FAIL: this d8/JDK pair did not reproduce userprog/classes_d8.dex." >&2
    echo "      The demo asserts facts about the committed file (its tables, its" >&2
    echo "      debug stream, its digest); replace those in dex_demo.rs before" >&2
    echo "      accepting new output, or use the pinned versions above." >&2
    exit 1
fi

cp "$work/dex/classes.dex" userprog/classes_d8.dex
echo "PASS: userprog/classes_d8.dex reproduced byte for byte"
