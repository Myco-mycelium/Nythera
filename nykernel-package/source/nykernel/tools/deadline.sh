# deadline.sh -- seconds-based deadlines shared by the QEMU test harnesses.
#
# SECONDS is bash's integer count of seconds since the shell started. The
# harnesses used to count poll iterations instead, which silently changes the
# unit whenever the sleep interval is not exactly one second: a loop of
# `waited < 300` sleeping 0.5s waits 150s, not 300s. Counting real seconds
# makes the number in the harness mean what its comment says.
deadline_in() {
    printf '%s\n' "$((SECONDS + ${1:-0}))"
}

deadline_passed() {
    (( SECONDS >= ${1:-0} ))
}
