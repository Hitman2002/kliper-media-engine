# Review condition: the parents trusted by the credential reader are root/systemd owned.
cat > /root/checks/acl.py <<'PY'
import os, struct, sys
for p in sys.argv[1:]:
    st = os.stat(p); raw = os.getxattr(p, "system.posix_acl_access")
    acl = [struct.unpack_from("<HHI", raw, o) for o in range(4, len(raw), 8)]
    print(p, st.st_uid, st.st_gid, oct(st.st_mode & 0o7777), st.st_nlink, "ro" if os.statvfs(p).f_flag & os.ST_RDONLY else "RW",
          " ".join(f"{t}:{perm}" + (f":{i}" if t in (2, 8) else "") for t, perm, i in acl))
PY
for u in api authority supervisor; do
  P=$(systemctl show kliper-$u -p MainPID --value)
  echo "== kliper-$u uid=$(id -u kl-$u)"
  tr '\0' '\n' < /proc/$P/environ | grep '^CREDENTIALS_DIRECTORY='
  nsenter -t $P -m namei -l /run/credentials/kliper-$u.service
  nsenter -t $P -m findmnt -n -o TARGET,FSTYPE,OPTIONS -M /run/credentials/kliper-$u.service
  nsenter -t $P -m python3 -I /root/checks/acl.py /run/credentials/kliper-$u.service/*
done
echo "== configuration paths"
namei -l /etc/kliper-lab; stat -c '%U:%G %a %n' /etc/kliper-lab/* /etc/systemd/system/kliper-* /etc/polkit-1/rules.d/*kliper*
for u in db api mtx authority broker supervisor gw@01 reader live source; do
  echo "$u $(systemctl show kliper-$u.service -p FragmentPath -p DropInPaths -p UnitFileState | tr '\n' ' ')"
done
echo "== enabled kliper units: $(systemctl list-unit-files 'kliper*' --state=enabled --no-legend | wc -l)"
echo "== dbus=$(systemctl is-active dbus) polkit=$(systemctl is-active polkit) system=$(systemctl is-system-running) failed=$(systemctl --failed --no-legend | wc -l)"
