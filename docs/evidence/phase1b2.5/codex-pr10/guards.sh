# Read only the source line and optional argument check. Never run the installer body.
for f in APP/lab/install/{packages,application,database,runtime}.sh; do
 for d in APP/lab/install missing blank; do
   printf '%s %s\n' "$f" "$d"
   code=$(grep -m1 '^source ' "$f")
   test "$(sed -n '3p' "$f"|cut -c1-2)" != '[[' || code="$code"$'\n'"$(sed -n '3p' "$f")"
   bash --noprofile --norc -c "$code"$'\n''printf "REACHED NEXT STATEMENT flags=%s\n" "$-"' "$d/${f##*/}" --wrong
   echo "rc=$?"
 done
done
