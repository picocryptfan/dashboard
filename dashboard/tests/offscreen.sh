#!/bin/bash
# Runs a program (a test copy of the dashboard) on an invisible screen the size of the tablet's, so tests work with
# the display off and never get in the way. It has its own settings folder, and a message bus that can't start any
# helper programs: the desktop isn't touched and nothing is left running.
# usage: offscreen.sh command [arguments]      SHARP=3: at the tablet's real scale of 1.5      SIZE=800x1224: held upright
LOCK=${XDG_RUNTIME_DIR:-/tmp}/td-tests.lock
[ -z "$TD_IN_RUN" ] && [ -e "$LOCK" ] && ! flock -sn "$LOCK" true && { echo "a full test run is going: nothing beside it" >&2; exit 75; }
SIZE=${SIZE:-1280x744}; D=$(mktemp -d); 
# whoever stops this script stops the program too: one that hangs would otherwise go on by itself and slow down every later test
over() { [ -e "$D/code" ] || p=$(cat "$D/up" 2>/dev/null) && [ -n "$p" ] && { pkill -KILL -P "$p"; kill -KILL "$p"; } 2>/dev/null; rm -rf "$D"; }
trap over EXIT; trap 'exit 143' TERM INT HUP
mkdir "$D/config"
cat > "$D/bus.conf" <<BUS
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=$D</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>
BUS
# Now and then such a screen doesn't come up at all: after 20 seconds without the program it is closed, and a new one tried.
# GL, because with Vulkan this screen sometimes answers a new picture only after 13 seconds
export GSK_RENDERER=${GSK_RENDERER:-gl}
printf '#!/bin/bash\nunset XDG_CONFIG_HOME\n%s 2>&1 &\necho $! > %q\nwait $!\necho $? > %q\n' "$(printf '%q ' "$@")" "$D/up" "$D/code" > "$D/go"
chmod +x "$D/go"
for try in 1 2 3; do
XDG_CONFIG_HOME="$D/config" GTK_A11Y=none dbus-run-session --config-file="$D/bus.conf" -- \
    kwin_wayland --virtual --width "${SIZE%x*}" --height "${SIZE#*x}" --scale "$(echo "${SHARP:-2}" | awk '{print $1 / 2}')" --no-lockscreen --no-global-shortcuts \
    --socket "td-test-$$-$try" --exit-with-session "$D/go" 2>"$D/log" &
screen=$!
for _ in $(seq 100); do [ -e "$D/up" ] && break; kill -0 $screen 2>/dev/null || break; sleep 0.2; done
if [ -e "$D/up" ]; then wait $screen; break; fi
echo "the invisible screen didn't come up (try $try)" >&2
pkill -P $screen; kill $screen 2>/dev/null; wait $screen 2>/dev/null
done
exit "$(cat "$D/code" 2>/dev/null || echo 1)"
