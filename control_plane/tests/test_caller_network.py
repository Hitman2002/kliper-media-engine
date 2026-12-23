"""The Caller profile rules, applied by the real nft in a throwaway namespace.

Only the exact loopback port pair of the Caller profile may carry UDP: the gateway binds 12020 and
dials the synthetic source on 12021, and replies travel the reverse pair. The Listener rule file is
covered by test_network_plan and is not touched here.
"""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

TESTS = Path(__file__).resolve().parent
LAB = TESTS.parents[1] / "lab" / "review"
MODE = os.environ.get("KLIPER_TEST_NETNS")
UNSHARE = {
    "user": ["unshare", "--map-root-user", "--mount", "--net"],
    "sudo": ["sudo", "-n", "unshare", "--mount", "--net"],
}

PROBE = r"""
import socket, subprocess, sys
listener_plan, caller_switch, listener_restore = sys.argv[1:4]
subprocess.run(["ip", "link", "set", "lo", "up"], check=True)

def ruleset():
    return subprocess.run(["nft", "list", "ruleset"], check=True, capture_output=True, text=True).stdout

def sent(src, dst, bind="127.0.0.1", to="127.0.0.1"):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind((to, dst))
    rx.settimeout(0.4)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.bind((bind, src))
    try:
        # An output drop reports EPERM to the sender, an input drop shows as silence.
        tx.sendto(b"x", (to, dst))
        return rx.recv(8) == b"x"
    except (socket.timeout, PermissionError):
        return False
    finally:
        rx.close(); tx.close()

def check(allowed, refused):
    return [p for p in allowed if not sent(*p)] + [p for p in refused if sent(*p)]

bad = []
subprocess.run(["nft", "-f", listener_plan], check=True)
before = ruleset()
# Listener profile, as accepted: any local source port reaches 12020, nothing else passes.
# Fresh port pairs each time, so conntrack replies of an earlier flow cannot mask a refusal.
bad += [("listener", p) for p in check([(12023, 12020), (12024, 12020)], [(12026, 12021), (12027, 12022)])]
subprocess.run(["nft", "-c", "-f", caller_switch], check=True)
subprocess.run(["nft", "-f", caller_switch], check=True)
# Caller profile: only the exact pair per direction. The Listener rule is gone, not added to.
bad += [("caller", p) for p in check(
    [(12020, 12021), (12021, 12020)],
    [(12022, 12021), (12020, 12022), (12021, 12023), (12023, 12020), (12029, 12028), (40000, 12021)])]
subprocess.run(["nft", "-f", listener_restore], check=True)
after = ruleset()
bad += [("restore", p) for p in check([(12023, 12020), (12024, 12020)], [(12026, 12021), (12027, 12022)])]
if before != after:
    bad.append(("ruleset differs after switching to the Caller and back", before, after))
print("unexpected:", bad)
sys.exit(1 if bad else 0)
"""


PROBE_CONNTRACK = r"""
# N-24: a UDP flow established under the Listener profile must not survive into the Caller profile.
import socket, subprocess, sys
listener_plan, caller_switch, listener_restore = sys.argv[1:4]
subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
HOST = "127.0.0.1"

def sent(src, dst):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); rx.bind((HOST, dst)); rx.settimeout(0.4)
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); tx.bind((HOST, src))
    try:
        tx.sendto(b"x", (HOST, dst))
        return rx.recv(8) == b"x"
    except (socket.timeout, PermissionError):
        return False
    finally:
        rx.close(); tx.close()

def two_way(a, b):
    # a sends first, b answers: the flow becomes established in both directions.
    ra = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); ra.bind((HOST, a)); ra.settimeout(0.4)
    rb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); rb.bind((HOST, b)); rb.settimeout(0.4)
    try:
        ra.sendto(b"q", (HOST, b)); rb.recv(8)
        rb.sendto(b"r", (HOST, a)); return ra.recv(8) == b"r"
    except (socket.timeout, PermissionError):
        return False
    finally:
        ra.close(); rb.close()

def tracked():
    # The per-port table is not exposed to an unprivileged user namespace, its entry counter is.
    try:
        return "sport=40111" in open("/proc/net/nf_conntrack").read()
    except OSError:
        try:
            return int(open("/proc/sys/net/netfilter/nf_conntrack_count").read()) > 0
        except (OSError, ValueError):
            return None

bad = []
subprocess.run(["nft", "-f", listener_plan], check=True)
if not two_way(40111, 12020): bad.append("1: listener flow 40111 <-> 12020 did not work")
# 2: both sockets are closed now. The kernel still remembers the flow (this is the whole point).
if tracked() is False: bad.append("2: no conntrack entry, the test would prove nothing")
subprocess.run(["nft", "-f", caller_switch], check=True)  # 3
# 4+5: same port pair, new sockets, each direction on its own: both must be refused.
if sent(40111, 12020): bad.append("5: 40111 -> 12020 passed on a stale flow")
if sent(12020, 40111): bad.append("5: 12020 -> 40111 passed on a stale flow")
if two_way(40111, 12020): bad.append("5: stale flow answered in both directions")
# 6: the approved Caller pair works.
if not sent(12020, 12021): bad.append("6: 12020 -> 12021 refused")
if not sent(12021, 12020): bad.append("6: 12021 -> 12020 refused")
subprocess.run(["nft", "-f", listener_restore], check=True)  # 7
if not two_way(40111, 12020): bad.append("7: accepted Listener behavior is gone")
if sent(12026, 12021): bad.append("7: Listener passes 12021")
print("unexpected:", bad)
sys.exit(1 if bad else 0)
"""

PROBE_GATED_SWITCH = r"""
# Plan step "conntrack before the profile switch": the proof gates the switch, and a refusal changes nothing.
import socket, subprocess, sys, time
listener_plan, caller_switch, tool = sys.argv[1:4]
# IPv6 on loopback creates its own conntrack entries (ICMPv6 neighbor and multicast traffic). They would
# keep the namespace counter above zero for reasons that have nothing to do with the UDP pair.
for name in ("all", "default"):
    try:
        open(f"/proc/sys/net/ipv6/conf/{name}/disable_ipv6", "w").write("1")
    except OSError:
        pass
subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
HOST = "127.0.0.1"
bad = []

def ruleset():
    return subprocess.run(["nft", "list", "ruleset"], check=True, capture_output=True, text=True).stdout

def sysctl(name, value):
    try:
        open("/proc/sys/net/netfilter/" + name, "w").write(str(value))
        return True
    except OSError:
        return False

def two_way(a, b):
    ra = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); ra.bind((HOST, a)); ra.settimeout(0.4)
    rb = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); rb.bind((HOST, b)); rb.settimeout(0.4)
    try:
        ra.sendto(b"q", (HOST, b)); rb.recv(8); rb.sendto(b"r", (HOST, a)); return ra.recv(8) == b"r"
    finally:
        ra.close(); rb.close()

def gate(wait):
    return subprocess.run([sys.executable, "-I", tool, "--wait", str(wait), "--interval", "0.5"],
                          capture_output=True, text=True)

subprocess.run(["nft", "-f", listener_plan], check=True)
if not two_way(12021, 12020): bad.append("a flow on the Caller pair did not work under the Listener plan")
before = ruleset()
refused = gate(0)
if refused.returncode != 1: bad.append(f"entries not detected: rc={refused.returncode} {refused.stdout}{refused.stderr}")
# The chained switch must not run when the proof fails.
chained = subprocess.run(f"{sys.executable} -I {tool} && nft -f {caller_switch}", shell=True, capture_output=True, text=True)
if chained.returncode == 0 or ruleset() != before: bad.append("the profile changed although the proof failed")
# An unprivileged namespace has no per-port table, and its counter also counts entries that have expired but
# are not collected yet. That can only ever give a false "not clear", never a false "clear". The clear case is
# therefore tested with an empty table in the kernel's format, which is what the guest reads as root.
empty = sys.argv[4]
chained = subprocess.run(f"{sys.executable} -I {tool} --file {empty} && nft -f {caller_switch}", shell=True, capture_output=True, text=True)
if chained.returncode != 0 or ruleset() == before: bad.append("the switch did not run after a clear proof")
bad_file = subprocess.run([sys.executable, "-I", tool, "--file", "/nonexistent", "--require-table"], capture_output=True, text=True)
if bad_file.returncode != 2: bad.append("an unreadable table must exit 2")
print("unexpected:", bad)
sys.exit(1 if bad else 0)
"""


PROBE_PROFILE = r"""
import subprocess, sys
listener, caller, caller_switch, restore, tool = sys.argv[1:6]
subprocess.run(["ip", "link", "set", "lo", "up"], check=True)
bad = []

def check(expect):
    done = subprocess.run([sys.executable, "-I", tool, "--expect", expect, "--listener", listener, "--caller", caller],
                          capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr

rc, out = check("listener")
if rc != 2: bad.append(f"an empty namespace must be UNKNOWN (2), got {rc}: {out}")
subprocess.run(["nft", "-f", listener], check=True)
for expect, want in (("listener", 0), ("caller", 1)):
    rc, out = check(expect)
    if rc != want: bad.append(f"listener loaded, expect {expect}: rc={rc} {out}")
if "matches=listener" not in check("caller")[1]: bad.append("the live profile was not named")
subprocess.run(["nft", "-f", caller_switch], check=True)
for expect, want in (("caller", 0), ("listener", 1)):
    rc, out = check(expect)
    if rc != want: bad.append(f"caller loaded, expect {expect}: rc={rc} {out}")
subprocess.run(["nft", "-f", restore], check=True)
rc, out = check("listener")
if rc != 0: bad.append(f"after the restore the Listener profile must match again: rc={rc} {out}")
# a leftover or edited rule is neither profile
subprocess.run(["nft", "add", "rule", "inet", "kliper_slot", "input", "udp", "dport", "9", "accept"], check=True)
rc, out = check("listener")
if rc != 1 or "matches=neither" not in out: bad.append(f"an edited table must be neither: rc={rc} {out}")
# the check changes nothing
before = subprocess.run(["nft", "list", "ruleset"], capture_output=True, text=True).stdout
check("caller")
if subprocess.run(["nft", "list", "ruleset"], capture_output=True, text=True).stdout != before: bad.append("the check changed the ruleset")
print("unexpected:", bad)
sys.exit(1 if bad else 0)
"""


class ConntrackToolTests(unittest.TestCase):
    """The parser, on lines in the kernel's /proc/net/nf_conntrack format."""

    SAMPLE = (
        "ipv4     2 udp      17 29 src=127.0.0.1 dst=127.0.0.1 sport=40111 dport=12020 [UNREPLIED] "
        "src=127.0.0.1 dst=127.0.0.1 sport=12020 dport=40111 mark=0 zone=0 use=2\n"
        "ipv4     2 udp      17 118 src=10.63.0.1 dst=10.63.1.1 sport=51000 dport=8890 "
        "src=10.63.1.1 dst=10.63.0.1 sport=8890 dport=51000 [ASSURED] mark=0 use=2\n"
        "ipv4     2 tcp      6 431999 ESTABLISHED src=127.0.0.1 dst=127.0.0.1 sport=12020 dport=5000 "
        "src=127.0.0.1 dst=127.0.0.1 sport=5000 dport=12020 [ASSURED] mark=0 use=2\n"
    )

    def load(self):
        import importlib.util

        path = TESTS.parents[1] / "lab" / "upgrade" / "caller" / "conntrack_check.py"
        spec = importlib.util.spec_from_file_location("conntrack_check", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_only_udp_entries_of_the_pair_count(self):
        tool = self.load()
        self.assertEqual(
            tool.entries(self.SAMPLE), [29]
        )  # not the 8890 flow, not the TCP one
        self.assertEqual(tool.entries(self.SAMPLE, (8890,)), [118])
        self.assertEqual(tool.entries(""), [])

    def test_exit_codes(self):
        tool = self.load()
        with TemporaryDirectory() as temp:
            table = Path(temp) / "table"
            table.write_text(self.SAMPLE)
            self.assertEqual(tool.main(["--file", str(table)]), 1)
            table.write_text(self.SAMPLE.splitlines()[1] + "\n")
            self.assertEqual(tool.main(["--file", str(table)]), 0)
            self.assertEqual(
                tool.main(["--file", str(table / "missing"), "--require-table"]), 2
            )
            count = Path(temp) / "count"
            count.write_text("0\n")
            self.assertEqual(
                tool.main(["--file", str(table / "x"), "--count-file", str(count)]), 0
            )
            count.write_text("3\n")
            self.assertEqual(
                tool.main(["--file", str(table / "x"), "--count-file", str(count)]), 1
            )

    def test_wait_returns_as_soon_as_the_entries_expire(self):
        import threading
        import time

        tool = self.load()
        with TemporaryDirectory() as temp:
            table = Path(temp) / "table"
            table.write_text(self.SAMPLE)
            threading.Timer(0.6, lambda: table.write_text("")).start()
            started = time.monotonic()
            code = tool.main(
                ["--file", str(table), "--wait", "10", "--interval", "0.1"]
            )
            self.assertEqual(code, 0)
            self.assertLess(time.monotonic() - started, 5)
            table.write_text(self.SAMPLE)
            started = time.monotonic()
            self.assertEqual(
                tool.main(["--file", str(table), "--wait", "0.5", "--interval", "0.1"]),
                1,
            )
            self.assertGreaterEqual(time.monotonic() - started, 0.4)


class CallerRuleFileTests(unittest.TestCase):
    def test_rendered_rules_have_no_open_port_or_variable(self):
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch", "caller"],
                cwd=temp,
                check=True,
            )
            out = Path(temp) / "scratch"
            self.assertEqual(
                sorted(p.name for p in out.iterdir()),
                [
                    "gateway-01-caller.json",
                    "gateway-caller-switch.nft",
                    "gateway-caller.nft",
                    "gateway-listener-restore.nft",
                    "inventory.json",
                    "kliper-source-listener.service",
                ],
            )
            rules = (out / "gateway-caller.nft").read_text()
            self.assertNotIn("${", rules)
            self.assertIn("policy drop", rules)
            lines = [
                r.strip()
                for r in rules.splitlines()
                if r.strip().endswith(" accept") and not r.strip().startswith("#")
            ]
            self.assertEqual(len(lines), 7)
            for line in lines:
                if "ct state" in line:
                    # State is trusted on the uplink only, never on loopback (N-24).
                    self.assertRegex(line, r'^(iifname|oifname) "uplink" ct state')
                elif "uplink" in line:
                    self.assertIn("ip daddr 10.63.1.1 udp dport 8890", line)
                else:
                    self.assertIn("127.0.0.1", line)
                    self.assertIn("udp sport", line)
            self.assertNotRegex(rules, r"(?m)^\s*ct state")
            unit = (out / "kliper-source-listener.service").read_text()
            self.assertIn("mode=listener", unit)
            self.assertIn("127.0.0.1:12021", unit)
            self.assertIn("Restart=no", unit)
            self.assertNotIn("-stream_loop", unit)
            self.assertNotIn("[Install]", unit)

    def test_listener_rule_file_is_byte_identical_to_the_accepted_one(self):
        digest = hashlib.sha256((LAB / "gateway.nft.in").read_bytes()).hexdigest()
        self.assertEqual(
            digest, "062a6c54247bc4172ecac8bbd171bc4b1353740f253ab3e816003576ad29142d"
        )

    def test_switch_files_replace_the_table_atomically(self):
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch", "caller"],
                cwd=temp,
                check=True,
            )
            out = Path(temp) / "scratch"
            for name in ("gateway-caller-switch.nft", "gateway-listener-restore.nft"):
                text = (out / name).read_text()
                self.assertTrue(
                    text.startswith(
                        "table inet kliper_slot\ndelete table inet kliper_slot\n"
                    )
                )
                self.assertNotIn("${", text)
            self.assertIn(
                "udp sport 12020", (out / "gateway-caller-switch.nft").read_text()
            )
            self.assertNotIn(
                "udp sport", (out / "gateway-listener-restore.nft").read_text()
            )

    def test_listener_package_is_not_changed_by_the_caller_files(self):
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch"],
                cwd=temp,
                check=True,
            )
            names = {p.name for p in (Path(temp) / "scratch").iterdir()}
            self.assertFalse({n for n in names if "caller" in n or "listener" in n})
            self.assertIn("kliper-source.service", names)


@unittest.skipUnless(
    MODE in UNSHARE and shutil.which("nft"), "needs nft and KLIPER_TEST_NETNS"
)
class CallerRuleEnforcementTests(unittest.TestCase):
    def test_switching_to_the_caller_and_back_leaves_the_listener_identical(self):
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch", "caller"],
                cwd=temp,
                check=True,
            )
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "listener"],
                cwd=temp,
                check=True,
            )
            probe = Path(temp) / "probe.py"
            probe.write_text(PROBE)
            done = subprocess.run(
                [
                    *UNSHARE[MODE],
                    sys.executable,
                    "-I",
                    str(probe),
                    str(Path(temp) / "listener" / "gateway.nft"),
                    str(Path(temp) / "scratch" / "gateway-caller-switch.nft"),
                    str(Path(temp) / "scratch" / "gateway-listener-restore.nft"),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_established_listener_flow_does_not_survive_into_the_caller(self):
        with TemporaryDirectory() as temp:
            for name, extra in (("scratch", ["caller"]), ("listener", [])):
                subprocess.run(
                    [sys.executable, str(LAB / "render.py"), name, *extra],
                    cwd=temp,
                    check=True,
                )
            probe = Path(temp) / "probe.py"
            probe.write_text(PROBE_CONNTRACK)
            done = subprocess.run(
                [
                    *UNSHARE[MODE],
                    sys.executable,
                    "-I",
                    str(probe),
                    str(Path(temp) / "listener" / "gateway.nft"),
                    str(Path(temp) / "scratch" / "gateway-caller-switch.nft"),
                    str(Path(temp) / "scratch" / "gateway-listener-restore.nft"),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_conntrack_proof_gates_the_profile_switch(self):
        with TemporaryDirectory() as temp:
            for name, extra in (("scratch", ["caller"]), ("listener", [])):
                subprocess.run(
                    [sys.executable, str(LAB / "render.py"), name, *extra],
                    cwd=temp,
                    check=True,
                )
            probe = Path(temp) / "probe.py"
            probe.write_text(PROBE_GATED_SWITCH)
            empty = Path(temp) / "empty-table"
            empty.write_text("")
            tool = (
                TESTS.parents[1] / "lab" / "upgrade" / "caller" / "conntrack_check.py"
            )
            done = subprocess.run(
                [
                    *UNSHARE[MODE],
                    sys.executable,
                    "-I",
                    str(probe),
                    str(Path(temp) / "listener" / "gateway.nft"),
                    str(Path(temp) / "scratch" / "gateway-caller-switch.nft"),
                    str(tool),
                    str(empty),
                ],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if done.returncode == 77:
                self.skipTest(done.stdout.strip())
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_profile_check_tells_listener_caller_and_neither_apart(self):
        """N-1: an independent proof of the loaded profile, with the real nft."""
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch", "caller"],
                cwd=temp,
                check=True,
            )
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "listener"],
                cwd=temp,
                check=True,
            )
            probe = Path(temp) / "probe.py"
            probe.write_text(PROBE_PROFILE)
            tool = TESTS.parents[1] / "lab" / "upgrade" / "caller" / "profile_check.py"
            done = subprocess.run(
                [
                    *UNSHARE[MODE], sys.executable, "-I", str(probe),
                    str(Path(temp) / "listener" / "gateway.nft"),
                    str(Path(temp) / "scratch" / "gateway-caller.nft"),
                    str(Path(temp) / "scratch" / "gateway-caller-switch.nft"),
                    str(Path(temp) / "scratch" / "gateway-listener-restore.nft"),
                    str(tool),
                ],
                capture_output=True, text=True, timeout=90,
            )  # fmt: skip
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
