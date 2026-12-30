#!/bin/bash
# Runs a test with no network but the device's own (127.0.0.1), so it can never ask a real server. Where the system
# doesn't allow that (Ubuntu, some containers), the test runs as it is.
# a test run by itself: what it leaves lying is removed when it is over, however that happens (a full run does this for all of them)
if [ -z "$TD_IN_RUN" ] && TMPDIR=$(mktemp -d); then
    export TMPDIR
    (trap '' TERM INT HUP; tail --pid=$$ -f /dev/null; rm -rf "$TMPDIR") </dev/null >/dev/null 2>&1 &
fi
for f in "$@"; do case $f in *.py) grep -q "^# NEEDS THE DEVICE'S OWN SERVICES" "$f" && exec "$@";; esac; done
inside='ip link set lo up && exec setpriv --ambient-caps -all --inh-caps -all -- "$@"'
if unshare --map-current-user --net --keep-caps sh -c "$inside" sh true 2>/dev/null; then
    exec unshare --map-current-user --net --keep-caps sh -c "$inside" sh "$@"
fi
exec "$@"
