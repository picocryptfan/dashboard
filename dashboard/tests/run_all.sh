#!/bin/bash
# Full bug check. Uses separate test copies of the dashboard on an invisible screen: changes nothing, transmits
# nothing, makes no sound, and works with the display off.
# Results: $OUT (pictures, errors.log, report.txt). Takes about 9 minutes; the parts run side by side.
cd "$(dirname "$0")/.." || exit 1
OUT=${1:-$HOME/.cache/gridsquare/test-run}
# alone: other test screens beside it make the timed tests fail (offscreen.sh asks for this lock)
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/td-tests.lock"; flock -n 9 || { echo "another full test run is going"; exit 75; }; export TD_IN_RUN=1
# what the tests write goes into a folder of its own that is removed at the end: /tmp is in memory
TMPDIR=$(mktemp -d "${TMPDIR:-/tmp}/td-tests.XXXXXX") || exit 1; export TMPDIR; trap 'rm -rf "$TMPDIR"' EXIT
rm -rf "$OUT"; mkdir -p "$OUT"/{pages,pages2,maps,maps2,trip,track,size,cpanels,cboat,cpages,cradio,cradio2,cradio3,ctablet,ctrack,cdrive,cupright,cupright2,cphone,cphone2,cphone3,cphone4,cphone5,cphone6}
part() { local name=$1 e; shift; "$@" >"$OUT/$name.txt" 2>&1; e=$?; [ $e = 0 ] || echo "$name ($e)" >> "$OUT/failed"; echo "$name: exit $e · $(tail -1 "$OUT/$name.txt")"; }
tour() { TD_LAYOUT="${TD_LAYOUT:-cards}" TD_TOUR="$OUT/$1" TD_TOUR_ONLY="$2" TD_TOUR_NAV="$3" TD_TOUR_TRACK="$4" TD_KEPT="$OUT/$1/kept.json" timeout 260 tests/offscreen.sh python3 gridsquare.py; }
{
echo "== code scan and logic"
part scan python3 -m pyflakes *.py tests/*.py &
part snug timeout 60 tests/offscreen.sh python3 tests/test_snug.py &
part player timeout 100 tests/offscreen.sh python3 tests/test_player.py &
part ownpage_files timeout 60 tests/offscreen.sh python3 tests/test_ownpage_files.py &
part upright timeout 60 tests/offscreen.sh python3 tests/test_upright.py &
# four at a time: there are four processor threads, and with more the time limits would mean nothing
export OUT; export -f part
printf '%s\n' hazards tracks sigid sigmarks auto_light backup backup_names mesh_port radios rounds tips lastheard blackbox marine_route propagation gps motion areas look logic nav_logic anchor \
    desk connectors hamlib_connector posfrom onelog logcases falling heard sleepguard busy connect_page ownpage meshcore sources first_touch names names_once update conn_help phonegps coast_radio voice fuel answers dashcam units glide resume chart measure rewind azimuth doppler feeds sdr bigtiles marine_feed towns crashnote malachite malachite_connector books packs libraries players programs world setup gpsfind | xargs -P 4 -I{} bash -c 'part {} timeout 120 python3 tests/test_{}.py'
wait
# these two hold what a finger waits for to tenths of a second: alone, or they would measure the other tests
for t in; do part "$t" timeout 120 python3 "tests/test_$t.py"; done
echo "== every page, every map, a trip on the road and one at sea"
# two test screens at a time: their pictures are drawn by the processor
# (the ones that start with c show the dashboard as it is; the others the plain look of the safe start, which has to work too)
(part pages tour pages map,radio,log,weather,sdr; part maps2 tour maps2 topo,online; part track tour track none "" 1
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light TD_TOUR_CHART=1 part cpanels tour cpanels none
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=dark part cboat tour cboat none "marine;43.6200,-79.3700;43.5800,-79.5000;20;2") &
(TD_LAYOUT=cards TD_TOUR="$OUT/size" TD_MEASURE=1 part size timeout 60 tests/offscreen.sh python3 gridsquare.py
 TD_LAYOUT=chart TD_TOUR="$OUT/size" TD_MEASURE=1 part csize timeout 60 tests/offscreen.sh python3 gridsquare.py
 TD_TOUR_AZIMUTH="world,Tokyo|800,,Lond" part pages2 tour pages2 freqs,docs,ask,downloads,system; part maps tour maps street,marine; part trip tour trip none "marine;43.6200,-79.3700;43.5800,-79.5000;20;2"
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=dark TD_TOUR_RADIO=filters,sound,edit,digits part cradio tour cradio receiver
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=dark TD_TOUR_RADIO=receivers,settings,typed part cradio2 tour cradio2 none
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=dark TD_TOUR_RADIO=rewind,rewound,mark part cradio3 tour cradio3 none
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light part cdrive tour cdrive none "street;43.6532,-79.3832;43.6550,-79.3820;3;2") &
wait
TD_LAYOUT=chart TD_TOUR_STATE=map_colours=dark TD_TOUR_HAM=1 TD_TOUR_WARNED=1 TD_TOUR_AZIMUTH="world,Tokyo|800,,Lond" part cpages tour cpages weather,amateur &
(TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light part ctrack tour ctrack none "" 1
 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light TD_TOUR_PARTS=1 part ctablet tour ctablet library,tablet) &
wait
echo "== held upright"
export SIZE=800x1224
TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light TD_TOUR_HAM=1 part cupright tour cupright map,weather,amateur &
TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light part cupright2 tour cupright2 receiver,library,tablet &
wait; unset SIZE
# held upright: no picture wider than that screen, and no page drawn much smaller
part cupright_fits python3 -c "import glob, struct, re, sys
f = glob.glob('$OUT/cupright*/*.png'); w = {struct.unpack('>I', open(x, 'rb').read(20)[16:20])[0] for x in f}
small = [m for m in re.findall(r'page (\\w+): .*drawn at ([\\d.]+)', open('$OUT/cupright.txt').read() + open('$OUT/cupright2.txt').read()) if float(m[1]) < 0.85]
print(len(f), 'pages', w, small); sys.exit(not f or w != {800} or bool(small))"
# a panel of the map that needs more than its own width cuts off what stands at its right
part panels_fit sh -c "! grep -h 'TOO WIDE' '$OUT'/c*.txt"
echo "== on a phone, 360 points wide"
export SIZE=360x780 TD_LAYOUT=chart TD_TOUR_STATE=map_colours=light
TD_TOUR_HAM=1 part cphone tour cphone map,weather,amateur,library &
part cphone2 tour cphone2 receiver,tablet & wait
TD_TOUR_CHART=search,layers,place,mark,tools,list,plan,anchor,rec,wind,mob,alarm part cphone3 tour cphone3 none &
TD_TOUR_CX=connect,Everything,settings,hold TD_TOUR_PARTS=1 part cphone4 tour cphone4 none & wait
TD_TOUR_RADIO=filters,edit,receivers,typed part cphone5 tour cphone5 none &
part cphone6 tour cphone6 none "street;43.6532,-79.3832;43.7615,-79.4111;8;2" & wait
unset SIZE TD_LAYOUT TD_TOUR_STATE
part cphone_fits python3 -c "import glob, struct, re, sys
f = glob.glob('$OUT/cphone*/*.png'); none = [d for d in glob.glob('$OUT/cphone*/') if not glob.glob(d + '*.png')]; w = {struct.unpack('>I', open(x, 'rb').read(20)[16:20])[0] for x in f}
small = [m for x in glob.glob('$OUT/cphone*.txt') for m in re.findall(r'page (\\w+): .*drawn at ([\\d.]+)|(panel .* TOO WIDE.*)', open(x).read())]
print(len(f), 'pictures', w, small, 'nothing in', none); sys.exit(bool(none) or w != {360} or bool(small))"
echo "pictures: $(find "$OUT" -name "*.png" | wc -l) · missing: $(cat "$OUT"/*.txt | grep -c "^no picture for") · errors: $(cat "$OUT"/*/errors.log 2>/dev/null | grep -c '^---')"
echo "== map: gaps at the edges while it moves, then the stress test"
part finger env TD_LAYOUT=chart timeout 90 tests/offscreen.sh python3 tests/test_finger.py
part sigcard timeout 90 tests/offscreen.sh python3 tests/test_sigcard.py
part motion timeout 60 tests/offscreen.sh python3 tests/motion_map.py street; cat "$OUT/motion.txt"
part stress timeout 600 python3 tests/soak_map.py "${SOAK:-60}"
grep "WIDE\|window" "$OUT/size.txt" "$OUT/csize.txt"; grep -h "WIDE" "$OUT"/c*.txt
echo "errors during real use: $(grep -c '^---' "$HOME/.cache/gridsquare/errors.log" 2>/dev/null || true)"
if [ -s "$OUT/failed" ]; then echo "FAILED OR OUT OF TIME: $(tr "\n" " " < "$OUT/failed")"; else echo "every part passed"; fi
} | tee "$OUT/report.txt"
