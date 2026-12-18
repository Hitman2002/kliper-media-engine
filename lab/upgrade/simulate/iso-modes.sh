#!/bin/sh
# usage: iso-modes.sh APP.iso  -> "mode path" for every entry of the medium, from Rock Ridge.
isoinfo -R -l -i "$1" | awk '
 /^Directory listing of/ { dir = substr($0, index($0, "/")); sub(/ *$/, "", dir); next }
 /^[-d]/ { name = $NF; if (name == "." || name == "..") next
  mode = 0; for (i = 2; i <= 10; i++) mode = mode * 2 + (substr($1, i, 1) != "-")
  printf "%o %s%s\n", mode, substr(dir, 2), name }' | LC_ALL=C sort -k2
