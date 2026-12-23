"""LAB-0A network package: synthetic fixtures only. No network, VM, guest or credential is touched.

The package renders files and validates evidence the owner collects with read-only commands. These tests feed
the validators good and bad inputs (the negative network and authorisation scenarios) and prove that the
committed rendering is exactly what the generator produces.
"""

import copy
import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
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


NOW = "2026-12-30T12:00:00Z"


def adapter_config():
    config = json.loads((RENDERED / "adapter-config.example.json").read_text())
    config["allowed_channel_ids"] = [UID]
    return config


def draft_manifest():
    """What both parties can know before signing: everything, except signatures and the execution."""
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
        "probe_sha256": "f" * 64,
        "client_config_sha256": "e" * 64,
    }
    manifest["clipper"]["client_config_sha256"] = lab0a.config_digest(adapter_config())
    manifest["probe"]["sha256"] = "f" * 64
    manifest["probe"]["repo_commit"] = "1" * 40
    manifest["slot01"]["id8"] = UID[:8]
    manifest["slot01"]["uuid_sha256"] = lab0a.sha256(UID)
    manifest["package"] = {
        "git_commit": "2" * 40,
        "inventory_sha256": "3" * 64,
        "rendered_sha256": "4" * 64,
        "approval_ref": "APPROVAL-1",
    }
    manifest["window"]["start_utc"] = "2026-12-30T10:00:00Z"
    manifest["window"]["end_utc"] = "2026-12-30T11:00:00Z"
    manifest["rotation"] = {
        "sec_inc_lab_1_done_before_network": True,
        "done_at_utc": "2026-12-30T09:40:00Z",
        "network_enabled_at_utc": None,
    }
    manifest["identity_confirmed_by"] = {
        "engine": "clipper-person",
        "clipper": "engine-person",
    }
    manifest["signed_off_by"] = {}
    manifest["record"] = {}
    return manifest


def sign(manifest, engine_at="2026-12-30T09:50:00Z", clipper_at="2026-12-30T09:55:00Z"):
    digest = lab0a.consent_digest(manifest)
    manifest["signed_off_by"] = {
        "engine": {
            "signer": "engine-person",
            "signed_at_utc": engine_at,
            "statement_sha256": digest,
        },
        "clipper": {
            "signer": "clipper-person",
            "signed_at_utc": clipper_at,
            "statement_sha256": digest,
        },
    }
    return manifest


def good_manifest():
    """The complete manifest of a finished window: signed before, executed and closed inside the window."""
    manifest = sign(draft_manifest())
    manifest["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
    manifest["record"] = {"closed_at_utc": "2026-12-30T10:55:00Z"}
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
        for name in ("guest-rules.nftconf", "guest-rules.load.nftconf"):
            result = subprocess.run(
                ["unshare", "--map-root-user", "--mount", "--net", "nft", "-c", "-f", str(RENDERED / name)],
                capture_output=True, text=True, timeout=30,
            )  # fmt: skip
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_guest_scripts_default_to_a_plan_and_are_valid_shell(self):
        scripts = (
            "guest-apply.sh",
            "guest-rollback.sh",
            "guest-identity-add.sh",
            "guest-identity-remove.sh",
        )
        for name in scripts:
            self.assertEqual(
                subprocess.run(["sh", "-n", str(RENDERED / name)]).returncode, 0, name
            )
            self.assertIn("guest_ops.py", (RENDERED / name).read_text())
        ops = (RENDERED / "guest_ops.py").read_text()
        self.assertIn('if "--apply" not in arguments', ops)
        self.assertIn("LAB0A_APPROVAL_REF", ops)
        for name in scripts:  # without --apply: a plan, rc 0, nothing touched
            result = subprocess.run(
                ["sh", str(RENDERED / name)], capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 0, name)
            self.assertIn("PLAN (nothing changed)", result.stdout)
        if os.getuid() == 0:
            self.skipTest("never run the guest scripts with --apply as root")
        for name in scripts:  # not root: refuses first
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
        self.assertEqual(lab0a.problems_manifest(good_manifest(), now=NOW), [])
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
                self.assertNotEqual(lab0a.problems_manifest(manifest, now=NOW), [])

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

            when = ("--now", NOW)
            self.assertEqual(run("check", "manifest", str(good), *when), 0)
            self.assertEqual(run("check", "manifest", str(bad), *when), 1)
            self.assertEqual(
                run("check", "manifest", str(good)),
                1,
                "the real clock: these events are in the future",
            )
            consent = Path(tmp) / "consent.json"
            consent.write_text(json.dumps(sign(draft_manifest())))
            self.assertEqual(
                run("check", "manifest", str(consent), "--stage", "consent", *when), 0
            )
            self.assertEqual(
                run("check", "manifest", str(consent), "--stage", "record", *when), 1
            )


class ManifestStages(unittest.TestCase):
    """N1 and N2: what must exist when, and every agreed equality."""

    def problems(self, manifest, stage, now=NOW):
        return lab0a.problems_manifest(manifest, stage=stage, now=now)

    def test_the_three_stages_accept_exactly_what_exists_at_that_moment(self):
        self.assertEqual(self.problems(draft_manifest(), "draft"), [])
        self.assertEqual(self.problems(sign(draft_manifest()), "consent"), [])
        self.assertEqual(self.problems(good_manifest(), "record"), [])
        self.assertNotEqual(
            self.problems(draft_manifest(), "consent"),
            [],
            "consent needs both signatures",
        )
        self.assertNotEqual(self.problems(draft_manifest(), "record"), [])
        self.assertNotEqual(
            self.problems(sign(draft_manifest()), "draft"),
            [],
            "a draft carries no signature",
        )
        self.assertNotEqual(
            self.problems(sign(draft_manifest()), "record"),
            [],
            "no execution recorded yet",
        )

    def test_b6_is_signable_before_the_network_exists(self):
        """The order of 06/07/08: the network is enabled AFTER the signature, so the signed text cannot contain it."""
        signed = sign(draft_manifest())
        self.assertIsNone(signed["rotation"]["network_enabled_at_utc"])
        self.assertEqual(self.problems(signed, "consent"), [])
        executed = copy.deepcopy(signed)
        executed["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
        executed["record"] = {"closed_at_utc": "2026-12-30T10:55:00Z"}
        self.assertEqual(
            self.problems(executed, "record"),
            [],
            "the execution record does not invalidate the signature",
        )

    def test_no_future_time_is_accepted_as_a_real_event(self):
        early = "2026-12-30T09:30:00Z"
        for stage, manifest in (
            ("consent", sign(draft_manifest())),
            ("record", good_manifest()),
        ):
            self.assertNotEqual(self.problems(manifest, stage, now=early), [], stage)
        manifest = good_manifest()
        self.assertNotEqual(
            self.problems(manifest, "record", now="2026-12-30T10:30:00Z"),
            [],
            "closure in the future",
        )
        self.assertEqual(
            self.problems(manifest, "record", now="2026-12-30T11:00:00Z"), []
        )

    def test_the_network_cannot_be_recorded_before_the_signature_or_outside_the_window(
        self,
    ):
        for enabled in (
            "2026-12-30T09:54:00Z",
            "2026-12-30T09:30:00Z",
            "2026-12-30T11:30:00Z",
        ):
            manifest = good_manifest()
            manifest["rotation"]["network_enabled_at_utc"] = enabled
            with self.subTest(enabled=enabled):
                self.assertNotEqual(self.problems(manifest, "record"), [])
        early = good_manifest()
        early["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:00:00Z"
        early["record"]["closed_at_utc"] = "2026-12-30T09:59:00Z"
        self.assertNotEqual(self.problems(early, "record"), [])

    def test_a_signature_is_bound_to_content_and_to_a_confirmed_identity(self):
        changed = sign(draft_manifest())
        changed["clipper"]["version"] = "9.9.9"
        self.assertTrue(
            any("different content" in p for p in self.problems(changed, "consent"))
        )
        for side in ("engine", "clipper"):
            self_confirmed = sign(draft_manifest())
            self_confirmed["identity_confirmed_by"][side] = self_confirmed[
                "signed_off_by"
            ][side]["signer"]
            with self.subTest(side=side, case="self confirmed"):
                self.assertNotEqual(self.problems(self_confirmed, "consent"), [])
            names_only = sign(draft_manifest())
            names_only["signed_off_by"][side] = "just-a-name"
            with self.subTest(side=side, case="only a name"):
                self.assertNotEqual(self.problems(names_only, "consent"), [])
            unconfirmed = sign(draft_manifest())
            unconfirmed["identity_confirmed_by"].pop(side)
            with self.subTest(side=side, case="unconfirmed"):
                self.assertNotEqual(self.problems(unconfirmed, "consent"), [])
        late = sign(draft_manifest(), clipper_at="2026-12-30T10:01:00Z")
        self.assertNotEqual(
            self.problems(late, "consent"), [], "signed after the window started"
        )
        before_rotation = sign(draft_manifest(), engine_at="2026-12-30T09:30:00Z")
        self.assertNotEqual(
            self.problems(before_rotation, "consent"), [], "signed before the rotation"
        )

    def test_every_contracted_equality_is_enforced(self):
        mutations = {
            "phases 15/20/15/10": lambda m: m["window"]["phases_minutes"].update(
                communication=20, monitoring=15
            ),
            "phases total 60 but different": lambda m: m["window"][
                "phases_minutes"
            ].update(preflight=20, closure=5),
            "an extra phase": lambda m: m["window"]["phases_minutes"].update(extra=0),
            "a phase as bool": lambda m: m["window"]["phases_minutes"].update(
                preflight=True
            ),
            "window 61 minutes": lambda m: m["window"].update(
                end_utc="2026-12-30T11:01:00Z"
            ),
            "two different probe digests": lambda m: m["clipper"].update(
                probe_sha256="1" * 64
            ),
            "probe digest malformed": lambda m: (
                m["probe"].update(sha256="x"),
                m["clipper"].update(probe_sha256="x"),
            ),
            "probe commit short": lambda m: m["probe"].update(repo_commit="abc"),
            "clipper commit short": lambda m: m["clipper"].update(commit="09af193"),
            "package commit missing": lambda m: m["package"].pop("git_commit"),
            "inventory hash missing": lambda m: m["package"].update(
                inventory_sha256=None
            ),
            "approval reference empty": lambda m: m["package"].update(approval_ref=""),
            "package digest expected changed": lambda m: m["engine"].update(
                package_sha256_expected="0" * 64, package_sha256_installed="0" * 64
            ),
            "source commit changed": lambda m: m["engine"].update(
                source_commit="0" * 40
            ),
            "expected hash changed with installed": lambda m: m["engine"][
                "files_installed"
            ]["gateway_elf"].update(expected="0" * 64, installed="0" * 64),
            "a file missing": lambda m: m["engine"]["files_installed"].pop("mediamtx"),
            "an extra file": lambda m: m["engine"]["files_installed"].update(
                other={"expected": "0" * 64, "installed": "0" * 64}
            ),
            "installed null": lambda m: m["engine"]["files_installed"][
                "worker.py"
            ].update(installed=None),
            "disk hash short": lambda m: m["engine"].update(
                disk_sha256_before="b" * 63
            ),
            "slot uuid hash missing": lambda m: m["slot01"].pop("uuid_sha256"),
            "slot mode changed": lambda m: m["slot01"].update(expected_mode="caller"),
            "rotation at window start": lambda m: m["rotation"].update(
                done_at_utc="2026-12-30T10:00:00Z"
            ),
            "timestamp without Z": lambda m: m["rotation"].update(
                done_at_utc="2026-12-30T09:40:00+01:00"
            ),
            "timestamp not a string": lambda m: m["rotation"].update(done_at_utc=1),
            "section not an object": lambda m: m.update(engine=[]),
            "engine missing": lambda m: m.pop("engine"),
            "files_installed not an object": lambda m: m["engine"].update(
                files_installed="x"
            ),
            "phases not an object": lambda m: m["window"].update(
                phases_minutes=[15, 15, 20, 10]
            ),
        }
        for name, mutate in mutations.items():
            manifest = draft_manifest()
            mutate(manifest)
            with self.subTest(name):
                found = self.problems(manifest, "draft")
                self.assertNotEqual(found, [])
        self.assertEqual(
            self.problems(draft_manifest(), "draft"),
            [],
            "the unmutated draft stays valid",
        )

    def test_a_malformed_manifest_is_a_controlled_failure_never_an_exception(self):
        for junk in (
            None,
            [],
            "x",
            1,
            {"engine": None},
            {"window": {"phases_minutes": None}},
            {"rotation": {"done_at_utc": {}}},
        ):
            with self.subTest(junk=junk):
                self.assertNotEqual(self.problems(junk, "consent"), [])

    def test_the_pinned_values_equal_the_accepted_template_and_the_build_document(self):
        template = json.loads(TEMPLATE.read_text())["engine"]
        self.assertEqual(
            template["package_sha256_expected"],
            lab0a.PINNED_ENGINE["package_sha256_expected"],
        )
        self.assertEqual(
            template["source_commit"], lab0a.PINNED_ENGINE["source_commit"]
        )
        for name, entry in template["files_installed"].items():
            self.assertEqual(
                entry["expected"], lab0a.PINNED_ENGINE["files"][name], name
            )
        build = (
            ROOT / "docs/integration/clipper-lab0/01-build-i-artefakti.md"
        ).read_text()
        for digest in (
            *lab0a.PINNED_ENGINE["files"].values(),
            lab0a.PINNED_ENGINE["package_sha256_expected"],
        ):
            self.assertIn(digest, build)


FAKE = """#!{python}
import os, pathlib, re, sys
root = pathlib.Path(os.environ["LAB0A_ROOT"]) / "fake"
root.mkdir(parents=True, exist_ok=True)
tool, args = pathlib.Path(sys.argv[0]).name, sys.argv[1:]
def read(name, default=""):
    f = root / name
    return f.read_text() if f.exists() else default
def write(name, text):
    (root / name).write_text(text)
with open(root / "calls.log", "a") as log:
    log.write(tool + " " + " ".join(args) + "\\n")
TABLE = re.compile(r"table inet kliper_lab0a \\{.*?\\n\\}\\n", re.S)
if tool == "nft":
    rules = read("ruleset")
    if args[:2] == ["list", "ruleset"]:
        print(rules, end="")
    elif args[:1] == ["-f"]:
        text = pathlib.Path(args[1]).read_text()
        if os.environ.get("FAKE_FOREIGN_APPEARS") and text.startswith("create table"):
            rules += "table inet kliper_lab0a {\\n\\tchain foreign { }\\n}\\n"  # created by someone else in the gap
            write("ruleset", rules)
        if text.startswith("create table inet kliper_lab0a") and TABLE.search(rules):
            sys.stderr.write("Error: File exists\\n")
            sys.exit(1)
        if "delete table inet kliper_lab0a" in text:
            rules = TABLE.sub("", rules)
        found = TABLE.search(text)
        if found and not TABLE.search(rules):
            rules += found.group(0)
        write("ruleset", rules)
    elif args[:3] == ["list", "table", "inet"]:
        found = TABLE.search(rules)
        if not found:
            sys.exit(1)
        print(found.group(0).replace("priority -10", "priority filter - 10"), end="")
    elif args[:3] == ["delete", "table", "inet"]:
        write("ruleset", TABLE.sub("", rules))
elif tool == "ss":
    print("State Recv-Q Send-Q Local Address:Port Peer Address:Port")
    print("LISTEN 0 128 127.0.0.1:18081 0.0.0.0:*")
    if read("active") == "1":
        print("LISTEN 0 128 10.0.2.15:18082 0.0.0.0:*")
elif tool == "systemctl":
    if "enable" in args:
        write("active", "1")
    elif "disable" in args:
        write("active", "0")
"""


class GuestOps(unittest.TestCase):
    """N3: interruption, partial application and repetition, with real file effects in a throwaway root.

    The real guest_ops.py runs against a temporary root with fake nft, ss and systemctl that keep their state in files.
    Real commands are unreachable: guest_ops refuses LAB0A_ROOT without LAB0A_SHIM_DIR and searches only that directory.
    """

    BASE_RULES = "table inet filter {\n\tchain input { type filter hook input priority 0; policy accept; }\n}\n"
    TOKENS = [
        {"actor": "lab-monitor", "role": "monitor", "digest": "1" * 64},
        {"actor": "lab-manage", "role": "manage", "digest": "2" * 64},
    ]

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shim = self.root / "shim"
        shim.mkdir()
        for tool in ("nft", "ss", "systemctl"):
            (shim / tool).write_text(FAKE.replace("{python}", sys.executable))
            (shim / tool).chmod(0o755)
        (self.root / "fake").mkdir()
        (self.root / "fake" / "ruleset").write_text(self.BASE_RULES)
        (self.root / "etc" / "systemd" / "system").mkdir(parents=True)
        (self.root / "srv").mkdir()
        self.tokens = self.root / "srv" / "tokens.json"
        self.tokens.write_text(json.dumps(self.TOKENS, indent=2))
        (self.root / "digest").write_text(DIGEST + "\n")
        self.shim = shim

    def env(self, interrupt=None, **extra):
        env = {
            "PATH": "/nonexistent", "LAB0A_ROOT": str(self.root), "LAB0A_SHIM_DIR": str(self.shim),
            "LAB0A_ATTEMPT_ID": "attempt-0001", "LAB0A_APPROVAL_REF": "APPROVAL-1",
            "LAB0A_PACKAGE_SHA": lab0a.sha256((RENDERED / "SHA256SUMS").read_bytes()),
            "LAB0A_REVIEWED_COMMIT": "2" * 40,
            "LAB0A_INVENTORY_SHA": "3" * 64,
            "LAB0A_TOKENS_JSON": "/srv/tokens.json", "LAB0A_DIGEST_FILE": str(self.root / "digest"),
        }  # fmt: skip
        if interrupt is not None:
            env["LAB0A_INTERRUPT_AFTER"] = str(interrupt)
        env.update(extra)
        return env

    def ops(self, command, interrupt=None, args=("--apply",), **extra):
        result = subprocess.run(
            [sys.executable, "-I", str(RENDERED / "guest_ops.py"), command, *args],
            capture_output=True, text=True, env=self.env(interrupt, **extra),
        )  # fmt: skip
        points = re.search(r"POINTS (\d+)", result.stderr)
        result.points = int(points.group(1)) if points else None
        return result

    def snapshot(self):
        units = {
            p.name: p.read_text() for p in (self.root / "etc/systemd/system").iterdir()
        }
        fake = self.root / "fake"
        calls = (
            (fake / "calls.log").read_text().splitlines()
            if (fake / "calls.log").exists()
            else []
        )
        return {
            "units": units,
            "ruleset": (fake / "ruleset").read_text(),
            "active": (fake / "active").read_text()
            if (fake / "active").exists()
            else "0",
            "tokens": json.loads(self.tokens.read_text()),
            "api_restarts": sum(1 for c in calls if c.startswith("systemctl restart")),
        }

    def baseline_bytes(self):
        base = self.root / "var/lib/kliper-lab0a/attempts/attempt-0001/baseline"
        return (
            {p.name: p.read_bytes() for p in sorted(base.iterdir())}
            if base.exists()
            else {}
        )

    def test_apply_identity_and_rollback_complete_cleanly(self):
        pristine = self.snapshot()
        applied = self.ops("apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertEqual(self.ops("identity-add").returncode, 0)
        done = self.snapshot()
        self.assertEqual(
            sorted(done["units"]),
            ["kliper-lab0a-proxy.service", "kliper-lab0a-proxy.socket"],
        )
        self.assertIn("table inet kliper_lab0a", done["ruleset"])
        self.assertIn(
            self.BASE_RULES.strip(), done["ruleset"], "the existing rules are kept"
        )
        self.assertEqual(done["active"], "1")
        self.assertEqual(
            [e["actor"] for e in done["tokens"]],
            ["lab-monitor", "lab-manage", "clipper-lab0"],
        )
        self.assertEqual(done["api_restarts"], 1, "only kliper-api, once")
        back = self.ops("rollback")
        self.assertEqual(back.returncode, 0, back.stderr)
        self.assertIn("BASELINE-EQUAL", back.stdout)
        after = self.snapshot()
        for key in ("units", "ruleset", "active", "tokens"):
            self.assertEqual(after[key], pristine[key], key)

    def test_every_interruption_of_apply_and_identity_recovers_by_repeating_or_by_rolling_back(
        self,
    ):
        clean = self.ops("apply")
        self.assertEqual(clean.returncode, 0, clean.stderr)
        apply_points = clean.points
        identity = self.ops("identity-add")
        identity_points = identity.points
        final = self.snapshot()
        for command, total in (
            ("apply", apply_points),
            ("identity-add", identity_points),
        ):
            for point in range(1, total + 1):
                with self.subTest(
                    command=command, interrupted_after=point, outcome="repeat"
                ):
                    self.tearDown_setUp()
                    if command == "identity-add":
                        self.assertEqual(self.ops("apply").returncode, 0)
                    first = self.ops(command, interrupt=point)
                    self.assertEqual(first.returncode, 75, first.stderr)
                    kept = self.baseline_bytes()
                    again = self.ops(command)
                    self.assertEqual(again.returncode, 0, again.stderr)
                    if command == "apply":
                        self.assertEqual(self.ops("identity-add").returncode, 0)
                    state = self.snapshot()
                    self.assertEqual(
                        {k: v for k, v in state.items() if k != "api_restarts"},
                        {k: v for k, v in final.items() if k != "api_restarts"},
                    )
                    for name, data in kept.items():
                        self.assertEqual(
                            self.baseline_bytes()[name],
                            data,
                            f"baseline {name} was rewritten",
                        )
                    twice = self.ops(command)  # a third run changes nothing
                    self.assertEqual(twice.returncode, 0)
                    self.assertEqual(self.snapshot()["units"], state["units"])
                with self.subTest(
                    command=command, interrupted_after=point, outcome="rollback"
                ):
                    self.tearDown_setUp()
                    pristine = self.snapshot()
                    if command == "identity-add":
                        self.assertEqual(self.ops("apply").returncode, 0)
                    self.assertEqual(self.ops(command, interrupt=point).returncode, 75)
                    back = self.ops("rollback")
                    self.assertEqual(back.returncode, 0, back.stderr)
                    after = self.snapshot()
                    for key in ("units", "ruleset", "active", "tokens"):
                        self.assertEqual(after[key], pristine[key], key)
                    again = self.ops("rollback")  # repeated rollback is a no-op
                    self.assertEqual(again.returncode, 0)
                    self.assertEqual(
                        {
                            k: v
                            for k, v in self.snapshot().items()
                            if k != "api_restarts"
                        },
                        {k: v for k, v in after.items() if k != "api_restarts"},
                    )

    def tearDown_setUp(self):
        self.tmp.cleanup()
        self.setUp()

    def test_an_interrupted_rollback_is_finished_by_repeating_it(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(self.ops("identity-add").returncode, 0)
        pristine = {"ruleset": self.BASE_RULES, "tokens": self.TOKENS}
        total = self.ops("rollback").points
        for point in range(1, total + 1):
            with self.subTest(interrupted_after=point):
                self.tearDown_setUp()
                self.assertEqual(self.ops("apply").returncode, 0)
                self.assertEqual(self.ops("identity-add").returncode, 0)
                self.assertEqual(self.ops("rollback", interrupt=point).returncode, 75)
                finished = self.ops("rollback")
                self.assertEqual(finished.returncode, 0, finished.stderr)
                state = self.snapshot()
                self.assertEqual(state["units"], {})
                self.assertEqual(state["ruleset"], pristine["ruleset"])
                self.assertEqual(state["tokens"], pristine["tokens"])
                self.assertEqual(state["active"], "0")

    def test_a_repeated_apply_never_rewrites_the_baseline_and_a_new_attempt_has_its_own(
        self,
    ):
        self.assertEqual(self.ops("apply").returncode, 0)
        first = self.baseline_bytes()
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(self.baseline_bytes(), first)
        reused = self.ops("apply", LAB0A_ATTEMPT_ID="attempt-0002")
        self.assertEqual(reused.returncode, 5, "the approval belongs to attempt-0001")
        other = self.ops(
            "apply", LAB0A_ATTEMPT_ID="attempt-0002", LAB0A_APPROVAL_REF="APPROVAL-2"
        )
        self.assertEqual(
            other.returncode, 4, "the objects of attempt-0001 are not its own"
        )
        self.assertFalse(
            (self.root / "var/lib/kliper-lab0a/attempts/attempt-0002/baseline").exists()
        )
        self.assertEqual(
            self.baseline_bytes(), first, "the first attempt's baseline is untouched"
        )

    def test_foreign_objects_stop_everything_before_any_change_and_are_never_removed(
        self,
    ):
        pristine = self.snapshot()
        foreign_unit = self.root / "etc/systemd/system/kliper-lab0a-proxy.socket"
        foreign_unit.write_text("[Socket]\nListenStream=0.0.0.0:9\n")
        stopped = self.ops("apply")
        self.assertEqual(stopped.returncode, 4, stopped.stderr)
        self.assertEqual(self.snapshot()["ruleset"], pristine["ruleset"])
        self.assertFalse(
            (self.root / "etc/systemd/system/kliper-lab0a-proxy.service").exists()
        )
        self.assertEqual(foreign_unit.read_text(), "[Socket]\nListenStream=0.0.0.0:9\n")
        back = self.ops("rollback")
        self.assertEqual(back.returncode, 6, "reports what it left alone")
        self.assertTrue(
            foreign_unit.exists(), "a unit without the marker is never removed"
        )
        foreign_unit.unlink()
        (self.root / "fake/ruleset").write_text(
            self.BASE_RULES + "table inet kliper_lab0a {\n\tchain x {}\n}\n"
        )
        stopped = self.ops("apply")
        self.assertEqual(stopped.returncode, 4, stopped.stderr)
        self.assertEqual(
            sorted(p.name for p in (self.root / "etc/systemd/system").iterdir()), []
        )

    def test_the_identity_is_added_once_and_a_conflicting_entry_stops_it(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(self.ops("identity-add").returncode, 0)
        before = self.tokens.read_text()
        self.assertEqual(self.ops("identity-add").returncode, 0)
        self.assertEqual(
            self.tokens.read_text(), before, "the same entry again is a no-op"
        )
        (self.root / "digest").write_text("b" * 64 + "\n")
        refused = self.ops("identity-add")
        self.assertEqual(refused.returncode, 4)
        self.assertEqual(
            self.tokens.read_text(),
            before,
            "an entry with another digest is never replaced",
        )
        (self.root / "digest").write_text("1" * 64 + "\n")
        self.assertEqual(
            self.ops("identity-add").returncode,
            4,
            "a digest that belongs to another actor",
        )
        for bad in ("short", "A" * 64, "secret-token-value"):
            (self.root / "digest").write_text(bad)
            self.assertEqual(self.ops("identity-add").returncode, 2)
        self.assertNotIn(
            "secret-token-value",
            self.ops("identity-add").stderr + self.ops("identity-add").stdout,
        )

    def test_authorisation_is_separate_for_opening_and_for_closing(self):
        pristine = self.snapshot()
        plan = self.ops("apply", args=())
        self.assertEqual(
            (plan.returncode, "PLAN (nothing changed)" in plan.stdout), (0, True)
        )
        for missing in ("LAB0A_APPROVAL_REF",):
            result = self.ops("apply", **{missing: ""})
            self.assertEqual(result.returncode, 2, missing)
        self.assertEqual(
            self.ops("apply", LAB0A_PACKAGE_SHA="0" * 64).returncode,
            3,
            "another package version",
        )
        self.assertEqual(
            self.ops("apply", LAB0A_ATTEMPT_ID="x").returncode,
            2,
            "an attempt id is required",
        )
        self.assertEqual(self.snapshot(), pristine, "a refused opening changes nothing")
        # closing is never gated by an approval or a package hash: it needs only --apply
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(self.ops("identity-add").returncode, 0)
        emergency = self.ops(
            "rollback", LAB0A_APPROVAL_REF="", LAB0A_PACKAGE_SHA="", LAB0A_ATTEMPT_ID=""
        )
        self.assertEqual(emergency.returncode, 0, emergency.stderr)
        self.assertEqual(self.snapshot()["units"], {})
        self.assertEqual(
            self.ops("rollback", args=()).returncode, 0, "without --apply it is a plan"
        )

    def test_a_changed_package_file_is_refused(self):
        with TemporaryDirectory() as copy_dir:
            shutil.copytree(RENDERED, Path(copy_dir) / "r")
            (Path(copy_dir) / "r" / "kliper-lab0a-proxy.socket").write_text(
                "# kliper-lab0a-package\n[Socket]\nListenStream=0.0.0.0:1\n"
            )
            result = subprocess.run(
                [sys.executable, "-I", str(Path(copy_dir) / "r" / "guest_ops.py"), "apply", "--apply"],
                capture_output=True, text=True, env=self.env(),
            )  # fmt: skip
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertEqual(
                sorted(p.name for p in (self.root / "etc/systemd/system").iterdir()), []
            )

    def test_real_commands_are_unreachable_in_a_test(self):
        env = self.env()
        env.pop("LAB0A_SHIM_DIR")
        result = subprocess.run(
            [sys.executable, "-I", str(RENDERED / "guest_ops.py"), "apply", "--apply"],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 2)


class ClosureRecord(unittest.TestCase):
    """N4: the agreed order and a proof for each step; the old token's refusal is proven before the path is closed."""

    TIMES = dict(
        zip(
            getattr(lab0a, "CLOSURE_ORDER", ()),
            (
                "10:50:00",
                "10:50:30",
                "10:51:00",
                "10:52:00",
                "10:53:00",
                "10:54:00",
                "10:55:00",
                "10:55:30",
                "10:56:00",
                "10:56:30",
                "10:57:00",
            ),
        )
    )

    def record(self):
        return {
            "steps": {n: {"at_utc": f"2026-12-30T{t}Z", "evidence_sha256": "a" * 64} for n, t in self.TIMES.items()},
            "revocation": {"requested_at_utc": "2026-12-30T10:51:00Z", "route": "/api/v1/channels", "status": 401, "body": {"detail": "Authentication required"}},
            "disk_restored_from_copy": False,
            "closed_at_utc": "2026-12-30T10:58:00Z",
        }  # fmt: skip

    def problems(self, record, now=NOW):
        return lab0a.problems_closure_record(record, now=now)

    def test_a_complete_ordered_proven_closure_passes(self):
        self.assertEqual(self.problems(self.record()), [])

    def test_a_missing_or_unproven_step_fails_each_alone(self):
        for name in lab0a.CLOSURE_ORDER:
            for case in ("missing", "no hash", "bad time"):
                record = self.record()
                if case == "missing":
                    record["steps"].pop(name)
                elif case == "no hash":
                    record["steps"][name]["evidence_sha256"] = "z"
                else:
                    record["steps"][name]["at_utc"] = "yesterday"
                with self.subTest(step=name, case=case):
                    self.assertNotEqual(self.problems(record), [])

    def test_the_agreed_order_is_enforced(self):
        swapped = self.record()
        swapped["steps"]["units_and_rules_removed"]["at_utc"] = (
            "2026-12-30T10:50:10Z"  # path closed before the identity was withdrawn
        )
        self.assertTrue(any("order" in p for p in self.problems(swapped)))
        late_proof = self.record()
        late_proof["revocation"]["requested_at_utc"] = (
            "2026-12-30T10:53:30Z"  # after the path was closed
        )
        self.assertNotEqual(self.problems(late_proof), [])
        before_reload = self.record()
        before_reload["revocation"]["requested_at_utc"] = "2026-12-30T10:50:10Z"
        self.assertNotEqual(self.problems(before_reload), [])
        future = self.record()
        self.assertNotEqual(self.problems(future, now="2026-12-30T10:40:00Z"), [])

    def test_the_refusal_must_be_a_real_401_not_a_closed_connection(self):
        for change in (
            {"status": 0},
            {"status": 403},
            {"status": True},
            {"body": {}},
            {"body": {"detail": "other"}},
            {"route": "/health/live"},
        ):
            record = self.record()
            record["revocation"].update(change)
            with self.subTest(change=change):
                self.assertNotEqual(self.problems(record), [])
        record = self.record()
        record["revocation"]["token"] = "x"
        self.assertNotEqual(
            self.problems(record),
            [],
            "the report holds only the outcome, never a token",
        )

    def test_unproven_revocation_is_an_incident_not_a_pass(self):
        record = self.record()
        record["revocation"] = None
        found = self.problems(record)
        self.assertTrue(any("incident" in p for p in found))

    def test_a_disk_restored_from_a_copy_loses_the_rotation_status(self):
        record = self.record()
        record["disk_restored_from_copy"] = True
        self.assertTrue(any("B2" in p for p in self.problems(record)))
        record["rotation_reconfirmed_at_utc"] = "2026-12-30T11:30:00Z"
        self.assertEqual(self.problems(record), [])

    def test_the_script_exit_code_is_not_a_step(self):
        record = self.record()
        record["steps"]["units_and_rules_removed"] = {
            "at_utc": "2026-12-30T10:53:00Z",
            "exit_code": 0,
        }
        self.assertNotEqual(self.problems(record), [])


class Binding(unittest.TestCase):
    """N5: package, manifest, approval and evidence tie to one reviewed version; nothing private is exported."""

    def test_the_inventory_covers_every_delivered_file_with_its_current_hash(self):
        listed = (
            ROOT / "docs/integration/clipper-lab0/network-package/PACKAGE-SHA256SUMS"
        ).read_text()
        self.assertEqual(lab0a.problems_inventory(ROOT, listed), [])
        names = [line.split("  ", 1)[1] for line in listed.splitlines()]
        for must in (
            "README.md",
            "06-preflight-i-verifikacija-builda.md",
            "07-zajednicki-runbook.md",
            "08-b2-b6-preduslovi.md",
            "09-poruka-clipper-quick.md",
            "10-preostali-preduslovi.md",
            "lab/network/lab0a/lab0a.py",
            "lab/network/lab0a/guest_ops.py",
            "control_plane/tests/test_lab0a_network.py",
        ):
            self.assertTrue(any(n.endswith(must) for n in names), must)
        self.assertTrue(any(n.endswith("rendered/guest_ops.py") for n in names))

    def test_an_edited_extra_or_missing_file_breaks_the_inventory(self):
        listed = (
            (ROOT / "docs/integration/clipper-lab0/network-package/PACKAGE-SHA256SUMS")
            .read_text()
            .splitlines()
        )
        edited = [
            ("0" * 64 + "  " + entry.split("  ", 1)[1]) if i == 0 else entry
            for i, entry in enumerate(listed)
        ]
        self.assertTrue(
            any(
                "hash differs" in p
                for p in lab0a.problems_inventory(ROOT, "\n".join(edited))
            )
        )
        self.assertTrue(
            any(
                "not listed" in p
                for p in lab0a.problems_inventory(ROOT, "\n".join(listed[1:]))
            )
        )
        self.assertTrue(
            any(
                "not delivered" in p
                for p in lab0a.problems_inventory(
                    ROOT, "\n".join(listed + ["a" * 64 + "  extra.md"])
                )
            )
        )

    def test_manifest_adapter_and_discovered_uuid_are_one_identity(self):
        adapter = TokensAndAdapter().adapter()
        manifest = draft_manifest()
        self.assertEqual(lab0a.problems_identity_binding(manifest, adapter, UID), [])
        other = "00000000-0000-4000-8000-000000000000"
        self.assertNotEqual(
            lab0a.problems_identity_binding(manifest, adapter, other), []
        )
        wrong_hash = copy.deepcopy(manifest)
        wrong_hash["slot01"]["uuid_sha256"] = "0" * 64
        self.assertNotEqual(
            lab0a.problems_identity_binding(wrong_hash, adapter, UID), []
        )
        wrong_prefix = copy.deepcopy(manifest)
        wrong_prefix["slot01"]["id8"] = "deadbeef"
        self.assertNotEqual(
            lab0a.problems_identity_binding(wrong_prefix, adapter, UID), []
        )
        self.assertNotEqual(
            lab0a.problems_identity_binding(manifest, adapter, "not-a-uuid"), []
        )

    def test_the_token_file_must_be_private_and_owned_by_the_checker(self):
        with TemporaryDirectory() as tmp:
            good = Path(tmp) / "token"
            good.write_text("x")
            good.chmod(0o600)
            self.assertEqual(lab0a.problems_token_file(str(good)), [])
            for mode in (0o640, 0o644, 0o400, 0o666):
                good.chmod(mode)
                with self.subTest(mode=oct(mode)):
                    self.assertNotEqual(lab0a.problems_token_file(str(good)), [])
            link = Path(tmp) / "link"
            link.symlink_to(good)
            good.chmod(0o600)
            self.assertNotEqual(
                lab0a.problems_token_file(str(link)), [], "a link is not the file"
            )
            self.assertNotEqual(lab0a.problems_token_file(tmp), [], "a directory")
            self.assertNotEqual(
                lab0a.problems_token_file(str(Path(tmp) / "missing")), []
            )

    def test_an_export_carries_no_credential_no_full_uuid_and_no_unknown_hash(self):
        allowed = {"a" * 64}
        self.assertEqual(
            lab0a.problems_export(
                {"ok.json": json.dumps({"id8": UID[:8], "probe_sha256": "a" * 64})},
                allowed,
            ),
            [],
        )
        bad = {
            "uuid": f"channel {UID}",
            "bearer": "Authorization: Bearer abcdefghijklmnop",
            "password": "password=hunter2",
            "unknown hash": "digest " + "d" * 64,
            "token": "token: " + "z" * 20,
        }
        for name, text in bad.items():
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_export({name: text}, allowed), [])

    def test_the_committed_package_and_documents_export_clean(self):
        base = ROOT / "docs/integration/clipper-lab0/network-package"
        texts = {
            str(p.relative_to(ROOT)): p.read_text()
            for p in sorted(base.rglob("*"))
            if p.is_file()
        }
        allowed = {
            w
            for t in (base / "PACKAGE-SHA256SUMS", base / "rendered/SHA256SUMS")
            for w in t.read_text().split()
            if len(w) == 64
        }
        pinned = {
            *lab0a.PINNED_ENGINE["files"].values(),
            lab0a.PINNED_ENGINE["package_sha256_expected"],
        }
        found = [
            p
            for p in lab0a.problems_export(texts, allowed | pinned)
            if "SHA256SUMS" not in p
            # captured outputs of reproductions print the package's own derived digests (they change with every
            # commit); credentials and full UUIDs are still refused in them
            and not ("/evidence/" in p and "unknown 64-hex" in p)
        ]
        self.assertEqual(found, [])

    def test_the_digest_command_matches_what_a_signature_must_carry(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            manifest = draft_manifest()
            path.write_text(json.dumps(manifest))
            shown = subprocess.run(
                ["python3", "-I", str(MODULE), "digest", str(path)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(shown.stdout.strip(), lab0a.consent_digest(manifest))
            self.assertEqual(
                lab0a.consent_digest(sign(copy.deepcopy(manifest))),
                shown.stdout.strip(),
                "signing does not change the digest",
            )
        template = json.loads(
            (
                ROOT
                / "docs/integration/clipper-lab0/network-package/manifest.template.json"
            ).read_text()
        )
        self.assertNotEqual(
            lab0a.problems_manifest(template, stage="draft", now=NOW),
            [],
            "the empty template is not a manifest",
        )
        keys = re.findall(r'"([^"]+)":', json.dumps(template))
        self.assertEqual(
            [k for k in keys if re.search("token|password|secret", k, re.I)], []
        )

    def test_the_documents_name_the_binding_and_the_order(self):
        base = ROOT / "docs/integration/clipper-lab0/network-package"
        text = "\n".join(p.read_text() for p in base.glob("*.md"))
        for needle in (
            "PACKAGE-SHA256SUMS",
            "LAB0A_PACKAGE_SHA",
            "LAB0A_ATTEMPT_ID",
            "draft",
            "consent",
            "record",
            "revocation",
        ):
            self.assertIn(needle, text, needle)


# ============ Phase 3A.2.5: the whole class of each defect, not only the four reproductions ============

CONFUSED = (None, True, False, 0, 1, -1, 1.5, "", " ", "\t", [], ["x"], {}, {"x": 1})


def leaves(value, path=()):
    """Every scalar position of a JSON document, with the path to it."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from leaves(item, path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from leaves(item, path + (index,))
    else:
        yield path, value


def nodes(value, path=()):
    """Every dict position (the document itself included)."""
    if isinstance(value, dict):
        yield path, value
        for key, item in value.items():
            yield from nodes(item, path + (key,))


def put(document, path, new):
    clone = copy.deepcopy(document)
    target = clone
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = new
    return clone


def strict_mutations(document, free_text=(), flip=lambda path: False):
    """Systematic negative controls for a document whose every field has an exact type and shape: each scalar replaced by
    every confused value of another type (a boolean for a text, a text for a number, an object for a version...), each
    object given an unknown field, each field removed, and each text field blanked. free_text names the paths whose
    only requirement is to be a non-blank text (a signer's name), where a same-type change is legitimately valid."""
    for path, original in leaves(document):
        for bad in CONFUSED:
            if type(bad) is type(original) and (
                bad == original or not isinstance(bad, str)
            ):
                continue
            yield f"{'.'.join(map(str, path))} = {bad!r}", put(document, path, bad)
        if isinstance(original, str) and path not in free_text:
            if re.fullmatch(r"[0-9a-f]{8,64}", original):
                name = ".".join(map(str, path))
                if original.upper() != original:
                    yield f"{name} upper", put(document, path, original.upper())
                if flip(
                    path
                ):  # a changed value that is bound by a pin, a signature or an equality
                    flipped = original[:-1] + ("0" if original[-1] != "0" else "1")
                    yield f"{name} flipped", put(document, path, flipped)
    for path, node in nodes(document):
        extra = copy.deepcopy(document)
        target = extra
        for step in path:
            target = target[step]
        target["unknown_field"] = 1
        yield f"{'.'.join(map(str, path)) or 'root'} + unknown field", extra
        for key in node:
            if key in ("_comment", "_note"):
                continue
            removed = copy.deepcopy(document)
            target = removed
            for step in path:
                target = target[step]
            del target[key]
            yield f"{'.'.join(map(str, path + (key,)))} removed", removed


FREE_TEXT = {
    ("signed_off_by", "engine", "signer"),
    ("signed_off_by", "clipper", "signer"),
    ("identity_confirmed_by", "engine"),
    ("identity_confirmed_by", "clipper"),
    ("_comment",),
    ("_note",),
}


def bound(path):
    """Hex values whose value is pinned (engine), tied to another field (probe) or covered by a signature."""
    return (
        (path[0] == "engine" and path[1] != "disk_sha256_before")
        or path[-1] == "statement_sha256"
        or path in (("probe", "sha256"), ("clipper", "probe_sha256"))
    )


def stage_manifest(stage):
    manifest = {
        "draft": draft_manifest,
        "consent": lambda: sign(draft_manifest()),
        "record": good_manifest,
    }[stage]()
    return manifest


class StrictTypes(unittest.TestCase):
    """N2: every field of every document has an exact type and value in every stage; a boolean is never a version."""

    def test_the_reviewers_cases_in_all_three_phases(self):
        for stage in lab0a.STAGES:
            for name, version in {
                "boolean true": True,
                "boolean false": False,
                "object": {"value": "1.2"},
                "array": ["1.2"],
                "null": None,
                "number": 12,
                "float": 1.2,
                "empty": "",
                "blank": "   ",
                "newline": "1.2\n3",
                "very long": "1" * 65,
            }.items():
                manifest = stage_manifest(stage)
                manifest["clipper"]["version"] = version
                if stage != "draft":
                    manifest = (
                        sign(manifest)
                        if stage == "consent"
                        else resign_record(manifest)
                    )
                found = lab0a.problems_manifest(manifest, stage=stage, now=NOW)
                with self.subTest(stage=stage, version=name):
                    self.assertTrue(any("clipper.version" in p for p in found), found)
            for good in ("1.2.3", "2.0.0-rc1", "v1"):
                manifest = stage_manifest(stage)
                manifest["clipper"]["version"] = good
                manifest = {
                    "draft": lambda m: m,
                    "consent": sign,
                    "record": resign_record,
                }[stage](manifest)
                with self.subTest(stage=stage, good=good):
                    self.assertEqual(
                        lab0a.problems_manifest(manifest, stage=stage, now=NOW), []
                    )

    def test_every_field_of_the_manifest_rejects_every_confused_value_in_every_stage(
        self,
    ):
        count = 0
        for stage in lab0a.STAGES:
            base = stage_manifest(stage)
            self.assertEqual(
                lab0a.problems_manifest(base, stage=stage, now=NOW), [], stage
            )
            for name, mutated in strict_mutations(base, FREE_TEXT, bound):
                count += 1
                with self.subTest(stage=stage, change=name):
                    found = lab0a.problems_manifest(mutated, stage=stage, now=NOW)
                    self.assertNotEqual(found, [], "accepted")
        self.assertGreater(
            count, 1500, "the matrix must be systematic, not a handful of cases"
        )

    def test_a_signature_can_not_hide_a_changed_field(self):
        """Signing digests are computed over the content: a changed field under an old signature is a different manifest."""
        for stage in ("consent", "record"):
            for name, mutated in strict_mutations(
                stage_manifest(stage), FREE_TEXT, bound
            ):
                if not name.startswith(("package.", "clipper.", "slot01.")):
                    continue
                with self.subTest(stage=stage, change=name):
                    self.assertNotEqual(
                        lab0a.problems_manifest(mutated, stage=stage, now=NOW), []
                    )

    def test_stage_specific_fields_have_stage_specific_shapes(self):
        draft, consent, record = (stage_manifest(s) for s in lab0a.STAGES)
        self.assertNotEqual(lab0a.problems_manifest(draft, stage="record", now=NOW), [])
        executed = copy.deepcopy(consent)
        executed["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
        self.assertNotEqual(
            lab0a.problems_manifest(executed, stage="consent", now=NOW),
            [],
            "an event before the change",
        )
        for bad in (True, 1, "x", [], {}):
            changed = copy.deepcopy(record)
            changed["record"]["closed_at_utc"] = bad
            self.assertNotEqual(
                lab0a.problems_manifest(changed, stage="record", now=NOW), []
            )

    def test_the_closure_record_and_the_revocation_report_are_equally_strict(self):
        record = ClosureRecord().record()
        self.assertEqual(lab0a.problems_closure_record(record, now=NOW), [])
        count = 0
        for name, mutated in strict_mutations(record, free_text=()):
            if name.startswith("revocation") and mutated.get("revocation") is None:
                continue
            count += 1
            with self.subTest(change=name):
                self.assertNotEqual(
                    lab0a.problems_closure_record(mutated, now=NOW), [], "accepted"
                )
        self.assertGreater(count, 150)
        for status in (0, 403, 200, True, "401", 401.0):
            changed = copy.deepcopy(record)
            changed["revocation"]["status"] = status
            with self.subTest(status=status):
                self.assertNotEqual(lab0a.problems_closure_record(changed, now=NOW), [])

    def test_the_approval_record_and_the_adapter_are_equally_strict(self):
        approval = {
            "attempt": "attempt-0001",
            "approval_ref": "APPROVAL-1",
            "reviewed_commit": "2" * 40,
            "inventory_sha256": "3" * 64,
            "rendered_sha256": "4" * 64,
        }
        manifest = draft_manifest()
        manifest["package"]["rendered_sha256"] = "4" * 64
        self.assertEqual(lab0a.problems_approval(manifest, approval), [])
        for name, mutated in strict_mutations(approval, free_text=()):
            with self.subTest(change=name):
                self.assertNotEqual(lab0a.problems_approval(manifest, mutated), [])
        config = adapter_config()
        self.assertEqual(lab0a.problems_adapter(config, UID), [])
        for field, bad in (
            ("poll_interval_seconds", 5.0),
            ("poll_interval_seconds", "5"),
            ("poll_interval_seconds", True),
            ("freshness_seconds", 15.0),
            ("freshness_seconds", [15]),
            ("methods", ["GET", "GET"]),
            ("methods", [True]),
            ("base_url", ["http://127.0.0.1:18181"]),
            ("routes", [*config["routes"][:-1], 7]),
        ):
            changed = {**config, field: bad}
            with self.subTest(field=field, bad=bad):
                self.assertNotEqual(lab0a.problems_adapter(changed, UID), [])
        for entry in (
            {"actor": True, "role": "monitor", "digest": "a" * 64},
            {"actor": "clipper-lab0", "role": ["monitor"], "digest": "a" * 64},
            {"actor": "clipper-lab0", "role": "monitor", "digest": 7},
        ):
            self.assertNotEqual(lab0a.problems_token_entry(entry), [])

    def test_the_command_line_fails_in_a_controlled_way_on_unusable_input(self):
        with TemporaryDirectory() as tmp:
            files = {
                "duplicate.json": '{"engine": {}, "engine": {}}',
                "nan.json": '{"clipper": {"version": NaN}}',
                "junk.json": "this is not json",
                "empty.json": "",
                "list.json": "[1, 2]",
                "null.json": "null",
            }
            for name, text in files.items():
                (Path(tmp) / name).write_text(text)
            for kind in ("manifest", "closure", "token-entry", "adapter"):
                for name in files:
                    result = subprocess.run(
                        ["python3", "-I", str(MODULE), "check", kind, str(Path(tmp) / name), "--now", NOW],
                        capture_output=True, text=True,
                    )  # fmt: skip
                    with self.subTest(kind=kind, file=name):
                        self.assertEqual(result.returncode, 1, result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
                        self.assertFalse(json.loads(result.stdout)["ok"])
            missing = subprocess.run(
                [
                    "python3",
                    "-I",
                    str(MODULE),
                    "check",
                    "manifest",
                    str(Path(tmp) / "none"),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(missing.returncode, 1)
            self.assertNotIn("Traceback", missing.stderr)


def resign_record(manifest):
    """A record-stage manifest whose signatures cover its current content (a changed field is then a deliberate change)."""
    manifest = sign(manifest)
    manifest["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
    manifest["record"] = {"closed_at_utc": "2026-12-30T10:55:00Z"}
    return manifest


class CausalClosure(unittest.TestCase):
    """N4: the complete temporal and causal order of the revocation, not only some pairs."""

    def test_the_reviewers_record_is_rejected(self):
        record = ClosureRecord().record()
        record["steps"]["units_and_rules_removed"]["at_utc"] = "2026-12-30T10:53:00Z"
        record["steps"]["token_file_destroyed"]["at_utc"] = "2026-12-30T10:52:00Z"
        record["steps"]["revocation_proof"]["at_utc"] = "2026-12-30T10:51:00Z"
        record["revocation"]["requested_at_utc"] = "2026-12-30T10:52:30Z"
        found = lab0a.problems_closure_record(record, now=NOW)
        self.assertTrue(
            any("token file" in p or "before the request" in p for p in found), found
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "closure.json"
            path.write_text(json.dumps(record))
            shown = subprocess.run(
                [
                    "python3",
                    "-I",
                    str(MODULE),
                    "check",
                    "closure",
                    str(path),
                    "--now",
                    NOW,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(shown.returncode, 1)

    def test_every_ordered_pair_of_steps_is_enforced(self):
        names = lab0a.CLOSURE_ORDER
        pairs = 0
        for i, earlier in enumerate(names):
            for later in names[i + 1 :]:
                for relation, at in (("equal", None), ("before", "-")):
                    record = ClosureRecord().record()
                    moved = record["steps"][earlier]["at_utc"]
                    if relation == "equal":
                        record["steps"][later]["at_utc"] = moved
                    else:
                        base = lab0a._utc(moved) - datetime.timedelta(seconds=1)
                        record["steps"][later]["at_utc"] = base.strftime(
                            "%Y-%m-%dT%H:%M:%SZ"
                        )
                    pairs += 1
                    with self.subTest(earlier=earlier, later=later, relation=relation):
                        self.assertNotEqual(
                            lab0a.problems_closure_record(record, now=NOW), []
                        )
        self.assertEqual(pairs, 110)

    def test_the_request_sits_strictly_between_reload_and_destruction(self):
        record = ClosureRecord()
        steps = record.record()["steps"]
        reload_at, proof_at, destroyed_at, removed_at = (
            steps[n]["at_utc"]
            for n in (
                "api_reloaded",
                "revocation_proof",
                "token_file_destroyed",
                "units_and_rules_removed",
            )
        )
        for label, requested, ok in (
            ("at the reload", reload_at, False),
            ("before the reload", "2026-12-30T10:50:10Z", False),
            ("just after the reload", "2026-12-30T10:50:31Z", True),
            ("at the proof", proof_at, True),
            ("after the proof", "2026-12-30T10:51:30Z", False),
            ("at the destruction", destroyed_at, False),
            ("after the destruction", "2026-12-30T10:52:30Z", False),
            ("at the closing of the path", removed_at, False),
        ):
            r = record.record()
            r["revocation"]["requested_at_utc"] = requested
            with self.subTest(label):
                self.assertEqual(lab0a.problems_closure_record(r, now=NOW) == [], ok)

    def test_the_restore_status_is_an_explicit_boolean_with_a_later_reconfirmation(
        self,
    ):
        record = ClosureRecord()
        base = record.record()
        self.assertEqual(lab0a.problems_closure_record(base, now=NOW), [])
        cases = {
            "unspecified": lambda r: r.pop("disk_restored_from_copy"),
            "number one": lambda r: r.update(disk_restored_from_copy=1),
            "text": lambda r: r.update(disk_restored_from_copy="true"),
            "null": lambda r: r.update(disk_restored_from_copy=None),
            "restored without reconfirmation": lambda r: r.update(
                disk_restored_from_copy=True
            ),
            "reconfirmation without restore": lambda r: r.update(
                rotation_reconfirmed_at_utc="2026-12-30T11:30:00Z"
            ),
            "reconfirmed before the closure ended": lambda r: r.update(
                disk_restored_from_copy=True,
                rotation_reconfirmed_at_utc="2026-12-30T10:56:00Z",
            ),
            "reconfirmed in the future": lambda r: r.update(
                disk_restored_from_copy=True,
                rotation_reconfirmed_at_utc="2026-12-31T10:00:00Z",
            ),
            "old boolean reconfirmation": lambda r: r.update(
                disk_restored_from_copy=True, rotation_reconfirmed=True
            ),
        }
        for name, change in cases.items():
            r = record.record()
            change(r)
            with self.subTest(name):
                self.assertNotEqual(lab0a.problems_closure_record(r, now=NOW), [])
        r = record.record()
        r.update(
            disk_restored_from_copy=True,
            rotation_reconfirmed_at_utc="2026-12-30T11:30:00Z",
        )
        self.assertEqual(lab0a.problems_closure_record(r, now=NOW), [])

    def test_an_unconfirmed_revocation_stays_an_incident_and_is_never_a_pass(self):
        for missing in ("none", "absent"):
            r = ClosureRecord().record()
            if missing == "none":
                r["revocation"] = None
            else:
                r.pop("revocation")
            found = lab0a.problems_closure_record(r, now=NOW)
            self.assertTrue(
                any("incident" in p for p in found)
                or any("revocation" in p for p in found),
                missing,
            )


class GuestOwnership(unittest.TestCase):
    """N3 and N5 on the real guest_ops.py: only what this attempt provably created is removed; one approval per attempt."""

    ops = GuestOps.ops
    env = GuestOps.env
    snapshot = GuestOps.snapshot
    baseline_bytes = GuestOps.baseline_bytes
    setUp = GuestOps.setUp
    BASE_RULES = GuestOps.BASE_RULES
    TOKENS = GuestOps.TOKENS
    FOREIGN_TABLE = "table inet kliper_lab0a {\n\tchain x {}\n}\n"

    def unit_dir(self):
        return self.root / "etc/systemd/system"

    def calls(self):
        log = self.root / "fake" / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def untouched(self, ruleset, units):
        self.assertEqual((self.root / "fake/ruleset").read_text(), ruleset)
        self.assertEqual(
            {p.name: p.read_text() for p in self.unit_dir().iterdir()}, units
        )
        self.assertFalse(
            [
                c
                for c in self.calls()
                if "delete table" in c or "disable" in c or "daemon-reload" in c
            ],
            self.calls(),
        )

    def test_the_reviewers_foreign_table_survives_a_refused_apply_and_both_rollbacks(
        self,
    ):
        ruleset = self.BASE_RULES + self.FOREIGN_TABLE
        (self.root / "fake/ruleset").write_text(ruleset)
        self.assertEqual(self.ops("apply").returncode, 4)
        for rollback in (
            self.ops("rollback"),
            self.ops("rollback"),
            self.ops("rollback", LAB0A_ATTEMPT_ID="attempt-0001"),
            self.ops("rollback", LAB0A_ATTEMPT_ID="attempt-0001"),
        ):
            self.assertEqual(rollback.returncode, 6, rollback.stderr)
            self.assertIn("left alone", rollback.stderr)
            self.assertIn("kliper_lab0a", rollback.stderr)
        self.untouched(ruleset, {})
        self.assertEqual(json.loads(self.tokens.read_text()), self.TOKENS)

    def test_every_kind_of_foreign_object_is_kept_through_refusal_and_every_closing_command(
        self,
    ):
        text = (RENDERED / "kliper-lab0a-proxy.socket").read_text()
        foreign_objects = {
            "table": lambda: (self.root / "fake/ruleset").write_text(
                self.BASE_RULES + self.FOREIGN_TABLE
            ),
            "socket without marker": lambda: (
                self.unit_dir() / "kliper-lab0a-proxy.socket"
            ).write_text("[Socket]\nListenStream=0.0.0.0:9\n"),
            "service without marker": lambda: (
                self.unit_dir() / "kliper-lab0a-proxy.service"
            ).write_text("[Service]\nExecStart=/bin/true\n"),
            "socket carrying our marker but no creation record": lambda: (
                self.unit_dir() / "kliper-lab0a-proxy.socket"
            ).write_text(text),
        }
        for name, create in foreign_objects.items():
            with self.subTest(name):
                self.tearDown_setUp()
                create()
                ruleset = (self.root / "fake/ruleset").read_text()
                units = {p.name: p.read_text() for p in self.unit_dir().iterdir()}
                refused = self.ops("apply")
                self.assertEqual(refused.returncode, 4, refused.stderr)
                for variant in (
                    {},
                    {"LAB0A_ATTEMPT_ID": "attempt-0001"},
                    {"LAB0A_TOKENS_JSON": "/srv/tokens.json"},
                ):
                    for _ in range(2):
                        closed = self.ops("rollback", **variant)
                        self.assertEqual(closed.returncode, 6, closed.stderr)
                        self.assertIn("left alone", closed.stderr)
                self.untouched(ruleset, units)

    def test_the_foreign_identity_entry_is_never_removed_or_adopted(self):
        for name, entry in {
            "other digest": {
                "actor": "clipper-lab0",
                "role": "monitor",
                "digest": "9" * 64,
            },
            "same digest, no creation record": {
                "actor": "clipper-lab0",
                "role": "monitor",
                "digest": DIGEST,
            },
            "other role": {"actor": "clipper-lab0", "role": "manage", "digest": DIGEST},
        }.items():
            with self.subTest(name):
                self.tearDown_setUp()
                self.tokens.write_text(json.dumps([*self.TOKENS, entry], indent=2))
                before = self.tokens.read_text()
                self.assertEqual(self.ops("apply").returncode, 0)
                self.assertEqual(self.ops("identity-add").returncode, 4)
                self.assertEqual(self.tokens.read_text(), before)
                for variant in ({}, {"LAB0A_ATTEMPT_ID": "attempt-0001"}):
                    closed = self.ops("rollback", **variant)
                    self.assertEqual(closed.returncode, 6, closed.stderr)
                    self.assertEqual(
                        self.tokens.read_text(),
                        before,
                        "the foreign entry survives every rollback",
                    )
                self.assertEqual(self.ops("identity-remove").returncode, 6)
                self.assertEqual(self.tokens.read_text(), before)

    def test_a_partly_applied_attempt_removes_exactly_what_it_created(self):
        """Interrupted at every mutation point, with an unrelated foreign unit beside it: rollback keeps the foreign one."""
        clean = self.ops("apply")
        total = clean.points
        for point in range(1, total + 1):
            with self.subTest(interrupted_after=point):
                self.tearDown_setUp()
                unrelated = self.unit_dir() / "kliper-lab0a-unrelated.service"
                unrelated.write_text("[Service]\nExecStart=/bin/true\n")
                ruleset = (self.root / "fake/ruleset").read_text()
                self.assertEqual(self.ops("apply", interrupt=point).returncode, 75)
                for variant in ({"LAB0A_ATTEMPT_ID": "attempt-0001"}, {}):
                    closed = self.ops("rollback", **variant)
                    self.assertEqual(closed.returncode, 0, closed.stderr)
                self.assertEqual(
                    unrelated.read_text(), "[Service]\nExecStart=/bin/true\n"
                )
                self.assertEqual((self.root / "fake/ruleset").read_text(), ruleset)
                self.assertEqual(
                    sorted(p.name for p in self.unit_dir().iterdir()),
                    ["kliper-lab0a-unrelated.service"],
                )

    def test_a_unit_changed_after_creation_and_another_attempts_objects_are_left_alone(
        self,
    ):
        self.assertEqual(self.ops("apply").returncode, 0)
        service = self.unit_dir() / "kliper-lab0a-proxy.service"
        edited = service.read_text() + "\n# edited by someone else\n"
        service.write_text(edited)
        other = self.ops("rollback", LAB0A_ATTEMPT_ID="attempt-0009")
        self.assertEqual(
            other.returncode, 6, "an attempt that created nothing removes nothing"
        )
        self.assertTrue((self.unit_dir() / "kliper-lab0a-proxy.socket").exists())
        self.assertIn(
            "table inet kliper_lab0a", (self.root / "fake/ruleset").read_text()
        )
        mine = self.ops("rollback", LAB0A_ATTEMPT_ID="attempt-0001")
        self.assertEqual(mine.returncode, 6, "the edited unit is not what was created")
        self.assertEqual(service.read_text(), edited)
        self.assertFalse((self.unit_dir() / "kliper-lab0a-proxy.socket").exists())
        self.assertNotIn(
            "table inet kliper_lab0a", (self.root / "fake/ruleset").read_text()
        )

    def test_emergency_closure_needs_no_attempt_and_no_approval_but_only_removes_proven_objects(
        self,
    ):
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(self.ops("identity-add").returncode, 0)
        closed = self.ops(
            "rollback",
            LAB0A_ATTEMPT_ID="",
            LAB0A_APPROVAL_REF="",
            LAB0A_PACKAGE_SHA="",
            LAB0A_TOKENS_JSON="/srv/tokens.json",
        )
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.snapshot()["units"], {})
        self.assertEqual(self.snapshot()["tokens"], self.TOKENS)
        (self.root / "fake/ruleset").write_text(self.BASE_RULES + self.FOREIGN_TABLE)
        later = self.ops("rollback", LAB0A_ATTEMPT_ID="")
        self.assertEqual(
            later.returncode,
            6,
            "the attempt is closed: a table that appears later is foreign",
        )
        self.assertIn("kliper_lab0a", (self.root / "fake/ruleset").read_text())

    def tearDown_setUp(self):
        self.tmp.cleanup()
        self.setUp()

    # ---- N5 -----------------------------------------------------------------------------------------------------
    def journal(self, attempt="attempt-0001"):
        return (
            (self.root / "var/lib/kliper-lab0a/attempts" / attempt / "journal")
            .read_text()
            .splitlines()
        )

    def test_the_approval_is_bound_recorded_and_the_same_values_continue(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        record = json.loads(
            (
                self.root / "var/lib/kliper-lab0a/attempts/attempt-0001/approval.json"
            ).read_text()
        )
        self.assertEqual(
            record,
            {
                "attempt": "attempt-0001",
                "approval_ref": "APPROVAL-1",
                "reviewed_commit": "2" * 40,
                "inventory_sha256": "3" * 64,
                "rendered_sha256": lab0a.sha256((RENDERED / "SHA256SUMS").read_bytes()),
            },
        )
        self.assertIn("approval:APPROVAL-1", self.journal())
        self.assertEqual(
            (self.root / "var/lib/kliper-lab0a/approvals/APPROVAL-1")
            .read_text()
            .strip(),
            "attempt-0001",
        )
        self.assertEqual(
            self.ops("apply").returncode, 0, "the same reference continues"
        )
        self.assertEqual(
            self.ops("identity-add").returncode,
            0,
            "identity-add belongs to the same approval",
        )
        self.assertNotIn("APPROVAL-2", "\n".join(self.journal()))
        manifest = draft_manifest()
        manifest["package"].update(rendered_sha256=record["rendered_sha256"])
        self.assertEqual(lab0a.problems_approval(manifest, record), [])

    def test_a_contradictory_approval_is_refused_before_any_change_by_apply_and_identity_add(
        self,
    ):
        self.assertEqual(self.ops("apply").returncode, 0)
        before = self.snapshot()
        journal = self.journal()
        for command in ("apply", "identity-add"):
            for name, change in {
                "other reference": {"LAB0A_APPROVAL_REF": "APPROVAL-2"},
                "other commit": {"LAB0A_REVIEWED_COMMIT": "5" * 40},
                "other inventory": {"LAB0A_INVENTORY_SHA": "6" * 64},
            }.items():
                with self.subTest(command=command, change=name):
                    refused = self.ops(command, **change)
                    self.assertEqual(refused.returncode, 5, refused.stderr)
                    self.assertEqual(self.snapshot(), before)
                    self.assertEqual(self.journal(), journal)
        other_package = self.ops("apply", LAB0A_PACKAGE_SHA="0" * 64)
        self.assertEqual(other_package.returncode, 3)
        self.assertEqual(self.snapshot(), before)

    def test_malformed_approval_values_are_refused_before_any_change(self):
        pristine = self.snapshot()
        for variable in (
            "LAB0A_APPROVAL_REF",
            "LAB0A_REVIEWED_COMMIT",
            "LAB0A_INVENTORY_SHA",
            "LAB0A_PACKAGE_SHA",
        ):
            for bad in ("", " ", "x", "A" * 64, "../../etc", "a b c", "ab"):
                if variable == "LAB0A_APPROVAL_REF" and bad == "A" * 64:
                    continue  # a valid reference
                with self.subTest(variable=variable, bad=bad):
                    self.assertEqual(
                        self.ops("apply", **{variable: bad}).returncode in (2, 3), True
                    )
                    self.assertEqual(self.snapshot(), pristine)
        self.assertFalse(
            (self.root / "var/lib/kliper-lab0a").exists(),
            "a refused start leaves no state",
        )

    def test_one_reference_one_attempt_and_a_rolled_back_attempt_is_closed(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        self.assertEqual(
            self.ops("apply", LAB0A_ATTEMPT_ID="attempt-0002").returncode,
            5,
            "the reference is attempt-0001's",
        )
        self.assertEqual(
            self.ops("rollback", LAB0A_ATTEMPT_ID="attempt-0001").returncode, 0
        )
        reopened = self.ops("apply")
        self.assertEqual(
            reopened.returncode, 5, "a closed attempt cannot be applied again"
        )
        self.assertEqual(
            self.ops("apply", LAB0A_ATTEMPT_ID="attempt-0002").returncode,
            5,
            "its reference is spent",
        )
        fresh = self.ops(
            "apply", LAB0A_ATTEMPT_ID="attempt-0002", LAB0A_APPROVAL_REF="APPROVAL-2"
        )
        self.assertEqual(fresh.returncode, 0, fresh.stderr)

    def test_the_approval_check_compares_every_field_with_the_signed_manifest(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        path = self.root / "var/lib/kliper-lab0a/attempts/attempt-0001/approval.json"
        record = json.loads(path.read_text())
        manifest = draft_manifest()
        manifest["package"].update(
            rendered_sha256=record["rendered_sha256"],
            inventory_sha256="3" * 64,
            git_commit="2" * 40,
            approval_ref="APPROVAL-1",
        )
        for field, source in (
            ("approval_ref", "approval_ref"),
            ("reviewed_commit", "git_commit"),
            ("inventory_sha256", "inventory_sha256"),
            ("rendered_sha256", "rendered_sha256"),
        ):
            changed = copy.deepcopy(manifest)
            changed["package"][source] = (
                "APPROVAL-9"
                if field == "approval_ref"
                else ("7" * 40 if "commit" in field else "7" * 64)
            )
            with self.subTest(field=field):
                found = lab0a.problems_approval(changed, record)
                self.assertTrue(any(field in p for p in found), found)
        with TemporaryDirectory() as tmp:
            files = []
            for name, document in (
                ("manifest.json", manifest),
                ("approval.json", record),
            ):
                (Path(tmp) / name).write_text(json.dumps(document))
                files.append(str(Path(tmp) / name))
            ok = subprocess.run(
                ["python3", "-I", str(MODULE), "check", "approval", *files],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stdout)
            manifest["package"]["git_commit"] = "8" * 40
            Path(files[0]).write_text(json.dumps(manifest))
            bad = subprocess.run(
                ["python3", "-I", str(MODULE), "check", "approval", *files],
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad.returncode, 1)

    def test_the_named_client_configuration_is_exactly_the_adapter_file(self):
        adapter = adapter_config()
        manifest = draft_manifest()
        self.assertEqual(
            manifest["clipper"]["client_config_sha256"], lab0a.config_digest(adapter)
        )
        self.assertEqual(lab0a.problems_identity_binding(manifest, adapter, UID), [])
        other = copy.deepcopy(manifest)
        other["clipper"]["client_config_sha256"] = "7" * 64
        self.assertTrue(
            any(
                "client_config_sha256" in p
                for p in lab0a.problems_identity_binding(other, adapter, UID)
            )
        )
        edited = {**adapter, "poll_interval_seconds": 5.0}
        self.assertNotEqual(lab0a.problems_identity_binding(manifest, edited, UID), [])
        reordered = dict(reversed(list(adapter.items())))
        self.assertEqual(
            lab0a.config_digest(reordered),
            lab0a.config_digest(adapter),
            "key order is not content",
        )


class GuestCorrections(unittest.TestCase):
    """Phase 3A.2.7: F-1 (tokens.json owner and mode) and F-2 (no foreign nftables table is ever deleted)."""

    ops = GuestOps.ops
    env = GuestOps.env
    snapshot = GuestOps.snapshot
    setUp = GuestOps.setUp
    BASE_RULES = GuestOps.BASE_RULES
    TOKENS = GuestOps.TOKENS
    calls = GuestOwnership.calls
    FOREIGN_TABLE = GuestOwnership.FOREIGN_TABLE

    def ruleset(self):
        return (self.root / "fake/ruleset").read_text()

    def other_group(self):
        mine = os.stat(self.tokens).st_gid
        return next((g for g in os.getgroups() if g != mine), None)

    def test_f1_tokens_json_keeps_owner_group_and_mode_through_apply_identity_and_rollback(
        self,
    ):
        group = self.other_group()
        if group is not None:
            os.chown(self.tokens, -1, group)
        self.tokens.chmod(0o640)
        before = os.stat(self.tokens)
        self.assertEqual(self.ops("apply").returncode, 0)
        added = self.ops("identity-add")
        self.assertEqual(added.returncode, 0, added.stderr)
        for stage in ("after identity-add",):
            now = os.stat(self.tokens)
            self.assertEqual(
                (now.st_uid, now.st_gid, stat.S_IMODE(now.st_mode)),
                (before.st_uid, before.st_gid, 0o640),
                stage,
            )
        self.assertEqual(self.ops("rollback").returncode, 0)
        now = os.stat(self.tokens)
        self.assertEqual(
            (now.st_uid, now.st_gid, stat.S_IMODE(now.st_mode)),
            (before.st_uid, before.st_gid, 0o640),
        )
        self.assertEqual(json.loads(self.tokens.read_text()), self.TOKENS)
        self.assertEqual(
            sorted(p.name for p in self.tokens.parent.iterdir()), ["tokens.json"]
        )

    def test_f1_a_file_that_cannot_keep_its_ownership_is_left_untouched(self):
        self.tokens.chmod(0o640)
        original = self.tokens.read_bytes()
        self.assertEqual(self.ops("apply").returncode, 0)
        # An owner we cannot reproduce (not root): the replacement must stop before the original is touched.
        code = (
            "import os,sys;sys.path.insert(0,sys.argv[1]);import guest_ops as g;"
            "os.fchown=lambda *a:(_ for _ in ()).throw(PermissionError(1,'Operation not permitted'));"
            "g.atomic_write(sys.argv[2],'x',0o600,keep=True)"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", code, str(RENDERED), str(self.tokens)],
            capture_output=True, text=True,
            env={**self.env(), "LAB0A_ROOT": str(self.root), "LAB0A_SHIM_DIR": str(self.shim)},
        )  # fmt: skip
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(self.tokens.read_bytes(), original)
        self.assertEqual(stat.S_IMODE(os.stat(self.tokens).st_mode), 0o640)
        self.assertEqual(
            sorted(p.name for p in self.tokens.parent.iterdir()), ["tokens.json"]
        )

    def test_f2_a_table_created_in_the_gap_is_never_deleted_or_merged(self):
        refused = self.ops("apply", FAKE_FOREIGN_APPEARS="1")
        self.assertEqual(refused.returncode, 4, refused.stderr)
        self.assertIn("not ours", refused.stderr)
        foreign = (
            self.BASE_RULES + "table inet kliper_lab0a {\n\tchain foreign { }\n}\n"
        )
        self.assertEqual(self.ruleset(), foreign)
        for command in ("apply", "rollback", "rollback"):
            result = self.ops(command)
            self.assertIn(result.returncode, (4, 6), (command, result.stderr))
            self.assertEqual(self.ruleset(), foreign, command)
        self.assertFalse(
            [c for c in self.calls() if c.startswith("nft delete")], self.calls()
        )
        self.assertFalse(any("delete table" in c for c in self.calls()))
        journal = (
            self.root / "var/lib/kliper-lab0a/attempts/attempt-0001/journal"
        ).read_text()
        self.assertIn("rules:void", journal)

    def test_f2_repeated_apply_of_our_own_table_loads_nothing_and_deletes_nothing(self):
        self.assertEqual(self.ops("apply").returncode, 0)
        loaded = self.ruleset()
        loads = [c for c in self.calls() if c.startswith("nft -f")]
        for _ in range(2):
            again = self.ops("apply")
            self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.ruleset(), loaded)
        self.assertEqual([c for c in self.calls() if c.startswith("nft -f")], loads)
        self.assertEqual(self.ops("rollback").returncode, 0)
        self.assertEqual(self.ruleset(), self.BASE_RULES)

    def test_f2_our_table_changed_by_someone_else_is_left_alone_by_apply_and_rollback(
        self,
    ):
        self.assertEqual(self.ops("apply").returncode, 0)
        changed = self.ruleset().replace('iifname "lo" accept', 'iifname "lo" drop', 1)
        (self.root / "fake/ruleset").write_text(changed)
        self.assertEqual(self.ops("apply").returncode, 4)
        rolled = self.ops("rollback")
        self.assertEqual(rolled.returncode, 6, rolled.stderr)
        self.assertEqual(self.ruleset(), changed)
        self.assertFalse([c for c in self.calls() if c.startswith("nft delete")])

    def test_f2_the_load_file_creates_exclusively_and_never_deletes(self):
        text = (RENDERED / "guest-rules.load.nftconf").read_text()
        self.assertTrue(text.startswith(f"create table inet {lab0a.TABLE}\n"))
        self.assertNotIn("delete", text)
        self.assertNotIn("flush", text)

    def test_f2_with_the_real_nft_the_load_fails_as_a_whole_and_keeps_a_foreign_table(
        self,
    ):
        if (
            os.environ.get("KLIPER_TEST_NETNS") != "user"
            or not shutil.which("nft")
            or not shutil.which("unshare")
        ):
            self.skipTest("needs KLIPER_TEST_NETNS=user, nft and unshare")
        script = (
            f"nft add table inet {lab0a.TABLE} && nft add chain inet {lab0a.TABLE} foreign && "
            f"before=$(nft list ruleset) && ! nft -f {RENDERED / 'guest-rules.load.nftconf'} 2>/dev/null && "
            '[ "$before" = "$(nft list ruleset)" ] && echo KEPT'
        )
        result = subprocess.run(
            ["unshare", "--map-root-user", "--mount", "--net", "sh", "-c", script],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        self.assertIn("KEPT", result.stdout, result.stderr)
        script = f"nft -f {RENDERED / 'guest-rules.load.nftconf'} && nft list table inet {lab0a.TABLE} | grep -c 'tcp dport'"
        result = subprocess.run(
            ["unshare", "--map-root-user", "--mount", "--net", "sh", "-c", script],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        self.assertEqual(result.stdout.strip(), "1", result.stderr)


if __name__ == "__main__":
    unittest.main()
