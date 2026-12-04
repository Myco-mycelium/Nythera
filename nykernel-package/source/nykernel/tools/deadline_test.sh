#!/usr/bin/env bash
# Proves the harness deadline helper counts real seconds, not poll iterations.
set -euo pipefail
cd "$(dirname "$0")/.."
. tools/deadline.sh

fail() { echo "FAIL: $*"; exit 1; }

deadline=$(deadline_in 2)
deadline_passed "$deadline" && fail "a 2-second deadline was passed immediately"
sleep 1.1
deadline_passed "$deadline" && fail "a 2-second deadline passed after ~1s (a poll count, not seconds)"
sleep 1.1
deadline_passed "$deadline" || fail "a 2-second deadline was not passed after ~2.2s"

now=$(deadline_in 0)
deadline_passed "$now" || fail "a zero-second deadline was not already passed"

echo "PASS: deadlines are measured in real seconds, not poll iterations"
