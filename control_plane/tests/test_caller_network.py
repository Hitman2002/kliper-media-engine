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
            lines = [r.strip() for r in rules.splitlines() if " accept" in r]
            self.assertEqual(len(lines), 7)
            for line in lines:
                if "uplink" in line:
                    self.assertIn("ip daddr 10.63.1.1 udp dport 8890", line)
                elif "ct state" not in line:
                    self.assertIn("127.0.0.1", line)
                    self.assertIn("udp sport", line)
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


if __name__ == "__main__":
    unittest.main()
