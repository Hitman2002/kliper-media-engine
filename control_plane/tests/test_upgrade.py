"""The targeted guest upgrade, run for real in a disposable container with command twins."""

from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "lab/upgrade/upgrade.sh"
UBUNTU = "ubuntu:24.04@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18"
SITE = "/opt/kliper-lab/venv/lib/python3.12/site-packages/control_plane"
TARGETS = {
    "systemd_slot.py": [
        f"{SITE}/systemd_slot.py",
        "/opt/kliper-lab/control_plane/systemd_slot.py",
    ],
    "unit_broker.py": [
        f"{SITE}/unit_broker.py",
        "/opt/kliper-lab/control_plane/unit_broker.py",
    ],
    "kliper-gw@01.service": [
        "/etc/systemd/system/kliper-gw@01.service",
        "/opt/kliper-lab/slot/kliper-gw@01.service",
    ],
}

SCENARIO = r"""
set -u
export PATH=/usr/sbin:/usr/bin
mkdir -p /opt/kliper-lab/venv/bin /etc/kliper-lab /etc/systemd/system /tmp/twin
printf '#!/bin/sh\nexit 0\n' > /opt/kliper-lab/venv/bin/python
cat > /usr/bin/systemctl <<'T'
#!/bin/sh
case "$1" in
 show) case "$*" in *MainPID*) echo 0;; *) echo inactive;; esac;;
 list-jobs) ;;
 is-active) for a; do u=$a; done; test ! -e /tmp/twin/down-$u;;
 stop) shift; for u; do : > /tmp/twin/down-$u; echo "stop $u" >>/tmp/twin/log; done;;
 start) test ! -e /tmp/twin/broken-$2 && rm -f /tmp/twin/down-$2; echo "start $2" >>/tmp/twin/log;;
esac
T
printf '#!/bin/sh\ncat /tmp/twin/udp 2>/dev/null; true\n' > /usr/sbin/ip
printf '#!/bin/sh\ncat /tmp/twin/leases 2>/dev/null || echo 0\n' > /usr/sbin/runuser
chmod +x /usr/bin/systemctl /usr/sbin/ip /usr/sbin/runuser /opt/kliper-lab/venv/bin/python
while read -r old new source target; do
 mkdir -p "$(dirname "$target")"; printf 'old %s\n' "$source" > "$target"; chmod 644 "$target"
done < /package/MANIFEST
cp -r /package /root/package; chown -R 0:0 /root/package
U=/root/package/upgrade.sh
run() { name=$1; shift; out=$(bash $U "$@" 2>&1); echo "$name rc=$? $(echo "$out" | tail -n1)"; }
content() { cat $(cut -d' ' -f4 /root/package/MANIFEST) | cut -d' ' -f1 | sort | uniq -c | tr -s ' ' | tr '\n' ';'; echo; }
run check check
: > /etc/kliper-lab/verified-artifact; run marker apply; rm /etc/kliper-lab/verified-artifact
echo 1 > /tmp/twin/leases; run lease apply; rm /tmp/twin/leases
echo bound > /tmp/twin/udp; run udp apply; rm /tmp/twin/udp
echo untouched: $(content)
run apply apply
echo applied: $(content)
run again apply
run rollback rollback
echo restored: $(content)
T=/etc/systemd/system/kliper-gw@01.service
echo changed > $T; run foreign apply; printf 'old kliper-gw@01.service\n' > $T
printf 'new systemd_slot.py\n' > /opt/kliper-lab/control_plane/systemd_slot.py; run partial apply
run repair rollback
echo repaired: $(content)
: > /tmp/twin/broken-kliper-broker.service; run failing apply
rm /tmp/twin/broken-kliper-broker.service; : > /tmp/twin/log; run recover rollback
echo recovered: $(content)
echo services: $(grep -c '^start ' /tmp/twin/log) down: $(ls /tmp/twin | grep -c '^down-')
echo x >> /root/package/unit_broker.py; run tampered apply
"""


@unittest.skipUnless(shutil.which("docker"), "needs Docker")
class UpgradeTests(unittest.TestCase):
    def test_apply_refusals_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp) / "package"
            package.mkdir()
            shutil.copy(SCRIPT, package)
            (package / "SOURCE_SHA").write_text("a" * 40 + "\n")
            rows = []
            for source, targets in TARGETS.items():
                new = f"new {source}\n".encode()
                (package / source).write_bytes(new)
                for target in targets:
                    old = sha256(f"old {source}\n".encode()).hexdigest()
                    rows.append(f"{old} {sha256(new).hexdigest()} {source} {target}\n")
            (package / "MANIFEST").write_text("".join(rows))
            (package / "SHA256SUMS").write_text(
                "".join(
                    f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                    for p in sorted(package.iterdir())
                )
            )
            done = subprocess.run(
                [
                    *("docker", "-H", "unix:///var/run/docker.sock", "run", "--rm"),
                    *("--network", "none", "-v", f"{package}:/package:ro"),
                    *(UBUNTU, "bash", "-c", SCENARIO),
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
        got = dict(
            line.split(" ", 1) for line in done.stdout.splitlines() if " " in line
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(got["check"], "rc=0 ready", done.stdout)
        for name, reason in (
            ("marker", "lifecycle markers are present"),
            ("lease", "a runtime lease is held"),
            ("udp", "UDP 12020 is bound"),
            ("again", "already applied"),
            ("foreign", "unknown content"),
            ("partial", "partly applied"),
            ("failing", "did not start"),
            ("tampered", "package differs"),
        ):
            with self.subTest(name=name):
                self.assertTrue(got[name].startswith("rc=1 "), got[name])
                self.assertIn(reason, got[name])
        for name in ("apply", "rollback", "repair", "recover"):
            self.assertTrue(got[name].startswith("rc=0 "), f"{name}: {got[name]}")
        self.assertEqual(got["applied:"], "6 new;")
        for name in ("untouched:", "restored:", "repaired:", "recovered:"):
            self.assertEqual(got[name], "6 old;", name)
        self.assertEqual(got["services:"], "4 down: 0")


if __name__ == "__main__":
    unittest.main()
