"""LAB-0A network package: synthetic fixtures only. No network, VM, guest or credential is touched.

The package renders files and validates evidence the owner collects with read-only commands. These tests feed
the validators good and bad inputs (the negative network and authorisation scenarios) and prove that the
committed rendering is exactly what the generator produces.
"""

import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "lab" / "network" / "lab0a" / "lab0a.py"
RENDERED = (
    ROOT / "docs" / "integration" / "clipper-lab0" / "network-package" / "rendered"
)
TEMPLATE = ROOT / "docs" / "integration" / "clipper-lab0" / "manifest.template.json"
spec = importlib.util.spec_from_file_location("lab0a", MODULE)
lab0a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab0a)

DIGEST = "a" * 64
UID = "5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01"
SS_GUEST_BEFORE = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 128 127.0.0.1:18081 0.0.0.0:*\nLISTEN 0 128 127.0.0.1:5432 0.0.0.0:*\n"
SS_GUEST_DURING = SS_GUEST_BEFORE + "LISTEN 0 128 10.0.2.15:18082 0.0.0.0:*\n"
SS_HOST_FREE = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nLISTEN 0 4096 127.0.0.1:631 0.0.0.0:*\n"
SS_HOST_DURING = SS_HOST_FREE + "LISTEN 0 4096 127.0.0.1:18181 0.0.0.0:*\n"
UDP_FREE = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\nUNCONN 0 0 0.0.0.0:68 0.0.0.0:*\n"


def good_manifest():
    manifest = json.loads(TEMPLATE.read_text())
    engine = manifest["engine"]
    engine["package_sha256_installed"] = engine["package_sha256_expected"]
    for entry in engine["files_installed"].values():
        entry["installed"] = entry["expected"]
    engine["disk_sha256_before"] = "b" * 64
    engine["auto_recovery"] = False
    manifest["clipper"] = {
        "version": "1.2.3",
        "commit": "09af1933ed328f8c716594c390ae41b442605a69",
        "build_artifact_sha256": "c" * 64,
        "probe_sha256": "d" * 64,
        "client_config_sha256": "e" * 64,
    }
    manifest["probe"]["sha256"] = "f" * 64
    manifest["slot01"]["id8"] = "5b0e1d1a"
    manifest["window"]["start_utc"] = "2026-12-30T10:00:00Z"
    manifest["window"]["end_utc"] = "2026-12-30T11:00:00Z"
    manifest["rotation"] = {
        "sec_inc_lab_1_done_before_network": True,
        "done_at_utc": "2026-12-30T09:40:00Z",
        "network_enabled_at_utc": "2026-12-30T10:05:00Z",
    }
    manifest["signed_off_by"] = {"engine": "engine-side", "clipper": "clipper-side"}
    return manifest


class Rendering(unittest.TestCase):
    def test_the_committed_rendering_is_exactly_what_the_generator_produces(self):
        with TemporaryDirectory() as tmp:
            lab0a.render(tmp)
            produced = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(produced, sorted(p.name for p in RENDERED.iterdir()))
            for name in produced:
                self.assertEqual(
                    (Path(tmp) / name).read_bytes(),
                    (RENDERED / name).read_bytes(),
                    name,
                )

    def test_checksums_cover_every_file_and_match(self):
        sums = dict(
            reversed(line.split("  ", 1))
            for line in (RENDERED / "SHA256SUMS").read_text().splitlines()
        )
        files = {p.name for p in RENDERED.iterdir()} - {"SHA256SUMS"}
        self.assertEqual(set(sums), files)
        for name, digest in sums.items():
            self.assertEqual(lab0a.sha256((RENDERED / name).read_bytes()), digest, name)

    def test_nothing_in_the_package_opens_a_wider_path_or_holds_a_secret(self):
        for path in RENDERED.iterdir():
            text = path.read_text()
            self.assertNotIn("0.0.0.0", text, path.name)
            self.assertNotIn("Bearer", text, path.name)
            self.assertNotRegex(
                text,
                r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])"
                if path.name != "SHA256SUMS"
                else r"^\\Z",
                path.name,
            )

    def test_the_nft_rules_pass_the_real_nft_syntax_check_in_a_throwaway_namespace(
        self,
    ):
        mode = os.environ.get("KLIPER_TEST_NETNS")
        if mode != "user" or not shutil.which("nft") or not shutil.which("unshare"):
            self.skipTest("needs KLIPER_TEST_NETNS=user, nft and unshare")
        result = subprocess.run(
            ["unshare", "--map-root-user", "--mount", "--net", "nft", "-c", "-f", str(RENDERED / "guest-rules.nftconf")],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_guest_scripts_default_to_a_plan_and_are_valid_shell(self):
        for name in ("guest-apply.sh", "guest-rollback.sh"):
            script = RENDERED / name
            self.assertEqual(
                subprocess.run(["sh", "-n", str(script)]).returncode, 0, name
            )
            text = script.read_text()
            self.assertIn('"${1:-}" != "--apply"', text)
        self.assertIn("LAB0A_APPROVAL_REF", (RENDERED / "guest-apply.sh").read_text())
        if os.getuid() == 0:
            self.skipTest("never run the guest scripts with --apply as root")
        for name in ("guest-apply.sh", "guest-rollback.sh"):  # not root: refuses first
            result = subprocess.run(
                ["sh", str(RENDERED / name), "--apply"], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 2, name)
            self.assertIn("root", result.stderr)


class QemuArguments(unittest.TestCase):
    def test_the_package_arguments_are_valid(self):
        self.assertEqual(lab0a.problems_qemu(lab0a.QEMU_APPLY), [])
        self.assertEqual(lab0a.problems_qemu(lab0a.QEMU_ROLLBACK, rollback=True), [])
        self.assertEqual(
            (RENDERED / "qemu-net-apply.args").read_text().split(), lab0a.QEMU_APPLY
        )

    def test_every_wider_or_different_network_is_refused(self):
        base = lab0a.NETDEV
        bad = {
            "no restrict": [
                "-netdev",
                base.replace(",restrict=on", ""),
                "-device",
                "virtio-net-pci,netdev=lab0a",
            ],
            "forward on all addresses": [
                "-netdev",
                base.replace("127.0.0.1:18181", ":18181"),
                "-device",
                "x",
            ],
            "forward on 0.0.0.0": [
                "-netdev",
                base.replace("127.0.0.1", "0.0.0.0"),
                "-device",
                "x",
            ],
            "other host port": [
                "-netdev",
                base.replace("18181", "18182"),
                "-device",
                "x",
            ],
            "other guest port": [
                "-netdev",
                base.replace(":18082", ":22"),
                "-device",
                "x",
            ],
            "second forward": [
                "-netdev",
                base + ",hostfwd=tcp:127.0.0.1:2222-:22",
                "-device",
                "x",
            ],
            "udp forward": [
                "-netdev",
                base.replace("hostfwd=tcp", "hostfwd=udp"),
                "-device",
                "x",
            ],
            "guestfwd": [
                "-netdev",
                base + ",guestfwd=tcp:10.0.2.100:80-cmd:cat",
                "-device",
                "x",
            ],
            "samba": ["-netdev", base + ",smb=/tmp", "-device", "x"],
            "tap": ["-netdev", "tap,id=lab0a,restrict=on", "-device", "x"],
            "bridge": ["-netdev", "bridge,id=lab0a,br=br0", "-device", "x"],
            "nic user": ["-nic", "user,hostfwd=tcp:127.0.0.1:18181-:18082,restrict=on"],
            "two netdevs": lab0a.QEMU_APPLY + ["-netdev", "user,id=b,restrict=on"],
            "none": [],
        }
        for name, argv in bad.items():
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_qemu(argv), [])

    def test_the_rollback_arguments_must_be_exactly_nic_none(self):
        for argv in (
            lab0a.QEMU_APPLY,
            ["-nic", "user"],
            ["-nic", "none", "-netdev", "user,id=a"],
            [],
        ):
            with self.subTest(argv=argv):
                self.assertNotEqual(lab0a.problems_qemu(argv, rollback=True), [])


class HostAndGuest(unittest.TestCase):
    def test_host_ports_in_each_phase(self):
        self.assertEqual(
            lab0a.problems_host_ports(SS_HOST_FREE, UDP_FREE, "before"), []
        )
        self.assertEqual(
            lab0a.problems_host_ports(SS_HOST_DURING, UDP_FREE, "during"), []
        )
        self.assertEqual(lab0a.problems_host_ports(SS_HOST_FREE, UDP_FREE, "after"), [])
        self.assertNotEqual(
            lab0a.problems_host_ports(SS_HOST_DURING, UDP_FREE, "before"), []
        )
        self.assertNotEqual(
            lab0a.problems_host_ports(SS_HOST_DURING, UDP_FREE, "after"),
            [],
            "18181 must be closed after",
        )
        self.assertNotEqual(
            lab0a.problems_host_ports(SS_HOST_FREE, UDP_FREE, "during"), []
        )
        wide = SS_HOST_FREE + "LISTEN 0 4096 0.0.0.0:18181 0.0.0.0:*\n"
        self.assertNotEqual(
            lab0a.problems_host_ports(wide, UDP_FREE, "during"),
            [],
            "not only on loopback",
        )
        self.assertNotEqual(
            lab0a.problems_host_ports(
                SS_HOST_FREE + "LISTEN 0 1 [::]:18181 [::]:*\n", UDP_FREE, "during"
            ),
            [],
        )
        busy = UDP_FREE + "UNCONN 0 0 0.0.0.0:11025 0.0.0.0:*\n"
        self.assertNotEqual(
            lab0a.problems_host_ports(SS_HOST_FREE, busy, "before"),
            [],
            "a foreign UDP port in 11020-11029",
        )

    def test_guest_listeners_in_each_phase(self):
        self.assertEqual(lab0a.problems_guest_listeners(SS_GUEST_BEFORE, "before"), [])
        self.assertEqual(lab0a.problems_guest_listeners(SS_GUEST_DURING, "during"), [])
        self.assertEqual(lab0a.problems_guest_listeners(SS_GUEST_BEFORE, "after"), [])
        self.assertNotEqual(
            lab0a.problems_guest_listeners(SS_GUEST_DURING, "after"),
            [],
            "the NIC listener must be gone",
        )
        self.assertNotEqual(
            lab0a.problems_guest_listeners(SS_GUEST_BEFORE, "during"),
            [],
            "the proxy must listen",
        )
        for extra in (
            "LISTEN 0 128 10.0.2.15:22 0.0.0.0:*",
            "LISTEN 0 128 0.0.0.0:22 0.0.0.0:*",
            "LISTEN 0 128 10.0.2.15:18083 0.0.0.0:*",
            "LISTEN 0 128 [::]:80 [::]:*",
        ):
            with self.subTest(extra=extra):
                self.assertNotEqual(
                    lab0a.problems_guest_listeners(
                        SS_GUEST_DURING + extra + "\\n", "during"
                    ),
                    [],
                )

    def test_nft_before_during_after(self):
        saved = "table inet filter {\n  chain input { type filter hook input priority 0; policy accept; }\n}\n"
        during = saved + (RENDERED / "guest-rules.nftconf").read_text()
        self.assertEqual(lab0a.problems_nft(saved, saved, "before"), [])
        self.assertEqual(lab0a.problems_nft(saved, during, "during"), [])
        self.assertEqual(lab0a.problems_nft(saved, saved, "after"), [])
        self.assertNotEqual(
            lab0a.problems_nft(saved, during, "after"),
            [],
            "our table must be gone after",
        )
        self.assertNotEqual(
            lab0a.problems_nft(saved, saved + "table ip x {}\n", "after"),
            [],
            "ruleset must equal the saved one",
        )
        self.assertNotEqual(lab0a.problems_nft(saved, saved, "during"), [])
        weakened = during.replace(
            "tcp dport 18082 accept", "tcp dport 18082 accept # changed"
        ).replace("ip saddr 10.0.2.2 ", "")
        self.assertNotEqual(lab0a.problems_nft(saved, weakened, "during"), [])
        strict = (
            saved.replace("policy accept", "policy drop")
            + (RENDERED / "guest-rules.nftconf").read_text()
        )
        self.assertTrue(
            any("REVIEW" in p for p in lab0a.problems_nft(saved, strict, "during"))
        )


class TokensAndAdapter(unittest.TestCase):
    def entry(self, **change):
        return {
            **{"actor": "clipper-lab0", "role": "monitor", "digest": DIGEST},
            **change,
        }

    def test_a_valid_monitor_entry_and_every_invalid_one(self):
        self.assertEqual(lab0a.problems_token_entry(self.entry()), [])
        invalid = {
            "role manage": self.entry(role="manage"),
            "other actor": self.entry(actor="lab-monitor"),
            "short digest": self.entry(digest="a" * 63),
            "upper case": self.entry(digest="A" * 64),
            "not hex": self.entry(digest="g" * 64),
            "a token instead of its digest": self.entry(digest="secret-token"),
            "extra field": {**self.entry(), "token": "x"},
            "missing digest": {"actor": "clipper-lab0", "role": "monitor"},
        }
        for name, entry in invalid.items():
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_token_entry(entry), [])

    def test_duplicates_are_refused(self):
        other = {"actor": "lab-monitor", "role": "monitor", "digest": DIGEST}
        self.assertNotEqual(
            lab0a.problems_token_entry(self.entry(), [other]), [], "digest already used"
        )
        again = {"actor": "clipper-lab0", "role": "monitor", "digest": "b" * 64}
        self.assertNotEqual(
            lab0a.problems_token_entry(self.entry(), [again]),
            [],
            "a second clipper-lab0 entry",
        )

    def adapter(self, **change):
        config = json.loads((RENDERED / "adapter-config.example.json").read_text())
        config["allowed_channel_ids"] = [UID]
        config.update(change)
        return config

    def test_the_adapter_scope_is_one_uuid_get_only_and_exact(self):
        self.assertEqual(lab0a.problems_adapter(self.adapter(), UID), [])
        invalid = {
            "two uuids": self.adapter(
                allowed_channel_ids=[UID, "00000000-0000-4000-8000-000000000000"]
            ),
            "no uuid": self.adapter(allowed_channel_ids=[]),
            "wildcard": self.adapter(allowed_channel_ids=["*"]),
            "all": self.adapter(allowed_channel_ids="all"),
            "other base": self.adapter(base_url="http://localhost:18181"),
            "other port": self.adapter(base_url="http://127.0.0.1:18081"),
            "post": self.adapter(methods=["GET", "POST"]),
            "seventh route": self.adapter(
                routes=list(lab0a.ROUTES) + ["/api/v1/channels/{id}/start"]
            ),
            "fast polling": self.adapter(poll_interval_seconds=1),
            "other freshness": self.adapter(freshness_seconds=30),
            "inline token": {**self.adapter(), "token": "x"},
            "no token file": self.adapter(token_file=""),
        }
        for name, config in invalid.items():
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_adapter(config, UID), [])
        self.assertNotEqual(
            lab0a.problems_adapter(
                self.adapter(), "00000000-0000-4000-8000-000000000000"
            ),
            [],
            "not the discovered slot 01",
        )

    def test_the_server_is_not_claimed_to_restrict_a_monitor_to_one_channel(self):
        example = json.loads((RENDERED / "adapter-config.example.json").read_text())
        self.assertIn("Engine does not restrict", example["enforced_by"])


class ManifestAndClosure(unittest.TestCase):
    def test_a_complete_manifest_passes_and_each_gap_is_found(self):
        self.assertEqual(lab0a.problems_manifest(good_manifest()), [])
        self.assertEqual(
            lab0a.problems_manifest(json.loads(TEMPLATE.read_text()), final=False),
            [],
            "the empty template holds no secret",
        )
        self.assertNotEqual(
            lab0a.problems_manifest(json.loads(TEMPLATE.read_text())),
            [],
            "the empty template is not signable",
        )
        mutations = {
            "installed hash differs": lambda m: m["engine"]["files_installed"][
                "worker.py"
            ].update(installed="0" * 64),
            "package hash differs": lambda m: m["engine"].update(
                package_sha256_installed="0" * 64
            ),
            "auto recovery on": lambda m: m["engine"].update(auto_recovery=True),
            "no disk hash": lambda m: m["engine"].update(disk_sha256_before=None),
            "no clipper commit": lambda m: m["clipper"].update(commit=""),
            "no probe hash": lambda m: m["probe"].update(sha256=None),
            "uuid not shortened": lambda m: m["slot01"].update(id8=UID),
            "rotation after network": lambda m: m["rotation"].update(
                done_at_utc="2026-12-30T10:10:00Z"
            ),
            "rotation not done": lambda m: m["rotation"].update(
                sec_inc_lab_1_done_before_network=False
            ),
            "window 90 minutes": lambda m: m["window"].update(
                end_utc="2026-12-30T11:30:00Z"
            ),
            "unsigned": lambda m: m["signed_off_by"].update(clipper=None),
            "token field": lambda m: m["clipper"].update(token="x"),
            "password field": lambda m: m.update(guest_password="x"),
            "credential url": lambda m: m["clipper"].update(
                version="http://user:pw@host/x"
            ),
        }
        for name, mutate in mutations.items():
            manifest = copy.deepcopy(good_manifest())
            mutate(manifest)
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_manifest(manifest), [])

    def test_closure_needs_all_six_criteria(self):
        evidence = {
            k: True
            for k in (
                "a_entry_removed_and_old_token_401",
                "b_nic_none_and_18181_free",
                "c_units_and_rules_removed_ruleset_equal",
                "d_clipper_destroyed_token_file",
                "e_disk_hash_after_recorded",
                "f_closure_time_recorded",
            )
        }
        self.assertEqual(lab0a.problems_closure(evidence), [])
        for key in evidence:
            with self.subTest(missing=key):
                self.assertEqual(
                    len(lab0a.problems_closure({**evidence, key: False})), 1
                )
        self.assertEqual(len(lab0a.problems_closure({})), 6)

    def test_the_command_line_exit_codes(self):
        with TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps(good_manifest()))
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({**good_manifest(), "signed_off_by": {}}))

            def run(*a):
                return subprocess.run(
                    ["python3", "-I", str(MODULE), *a], capture_output=True, text=True
                ).returncode

            self.assertEqual(run("check", "manifest", str(good)), 0)
            self.assertEqual(run("check", "manifest", str(bad)), 1)


if __name__ == "__main__":
    unittest.main()
