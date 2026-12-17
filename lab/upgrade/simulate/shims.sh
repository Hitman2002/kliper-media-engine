#!/bin/bash
# Fault injection around the commands upgrade.sh runs. A shim acts only for processes in the
# process group recorded in /tmp/sim/pgid, so systemd and the services are never affected.
[[ -f /.dockerenv && $EUID = 0 ]] || { echo 'container only' >&2; exit 99; }
mkdir -p /real /tmp/sim/fail
for n in cp mv; do /usr/bin/cp -L "/usr/bin/$n" /real/$n; done
cat > /real/shim <<'SHIM'
#!/bin/sh
n=${0##*/}
s=/tmp/sim
if [ -f $s/pgid ] && [ "$(cut -d' ' -f5 /proc/$$/stat)" = "$(cat $s/pgid)" ]; then
 if [ -f $s/at ]; then
  c=$(($(cat $s/count) + 1)); echo $c > $s/count
  if [ $c -eq "$(cat $s/at)" ]; then echo "$n $*" > $s/where; kill -KILL -- "-$(cat $s/pgid)"; fi
 fi
 if [ -f $s/fail/$n ]; then
  case " $* " in *"$(cat $s/fail/$n)"*) echo "$n: injected failure" >&2; exit 1;; esac
 fi
fi
exec /real/$n "$@"
SHIM
/usr/bin/chmod 755 /real/shim
for n in cp mv install sync rm systemctl ip runuser; do
 found=$(PATH=/usr/sbin:/usr/bin command -v $n)
 [[ -f /real/$n ]] || /real/cp -L "$found" /real/$n
 /real/cp /real/shim "$found.shim" && /real/mv -f "$found.shim" "$found"
done
