#!/bin/sh
# Builds hfpredict (see hfpredict.c). Needs only gcc.
set -e
cd "$(dirname "$0")"
gcc -O2 -fPIC -shared -w -fcommon -include errno.h -Iitu/P372 -o libp372.so itu/P372/*.c -lm
gcc -std=gnu99 -O2 -w -fcommon -Iitu/P533 -Iitu/P372 -o hfpredict hfpredict.c itu/P533/*.c -L. -lp372 -lm -ldl -z muldefs -Wl,-rpath,'$ORIGIN'
