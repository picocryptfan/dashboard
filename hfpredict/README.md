hfpredict: shortwave predictions for the Dashboard (hf.py).

`itu/` is the ITU's own code (https://github.com/ITU-R-Study-Group-3/ITU-R-HF, see itu/NOTICE.txt). `data/` holds its tables,
too big for this repository: P533/Data/ionos*.bin, COEFF*W.txt and "P1239-3 Decile Factors.txt" from the same place.
`./build.sh` builds it (needs gcc). `sunspots.json`: NOAA's forecast of the smoothed sunspot number by month.
