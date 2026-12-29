#!/bin/sh
# Shortwave predictions for the Dashboard: fetches the ITU's tables from their own project, builds the program, puts it in place.
# Needs gcc and curl.
set -e
from=$(cd "$(dirname "$0")" && pwd); to="$HOME/.local/share/hfpredict"
command -v gcc >/dev/null && command -v curl >/dev/null || { echo "Needs gcc and curl."; exit 1; }
mkdir -p "$to/data"
[ "$from" = "$to" ] || cp -r "$from"/build.sh "$from"/hfpredict.c "$from"/itu "$from"/sunspots.json "$from"/README.md "$to/"
base=https://raw.githubusercontent.com/ITU-R-Study-Group-3/ITU-R-HF/master/P533/Data
get() { [ -s "$to/data/$1" ] || { curl -fsSL --retry 2 -o "$to/data/$1.part" "$base/$2" && mv "$to/data/$1.part" "$to/data/$1"; }; }
for m in 01 02 03 04 05 06 07 08 09 10 11 12; do echo "month $m of 12"; get "ionos$m.bin" "ionos$m.bin"; get "COEFF${m}W.txt" "COEFF${m}W.txt"; done
get "P1239-3 Decile Factors.txt" "P1239-3%20Decile%20Factors.txt"
sh "$to/build.sh"
echo "Built. The dashboard shows it under Amateur, Propagation."
