"""Offline lab regression checks. No system manager, guest or network required."""

import json
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from control_plane.lab_gate import LabGate
from control_plane.runtime_integrity import verify_runtime
from lab.install.credentials import create
from lab.review.artifact_check import canonical, disk_records
from lab.review.render import render
from lab.vm.check_disk import check


class InstallationTests(unittest.TestCase):
    def test_changed_library_loader_executable_or_image_denies_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            root = parent / "alpine"
            targets = [
                root / name
                for name in (
                    "lib/ld-musl-x86_64.so.1",
                    "usr/lib/libsrt.so.1.5",
                    "usr/local/bin/kliper-gateway",
                )
            ]
            for path in targets:
                path.parent.mkdir(parents=True)
                path.write_bytes(b"reviewed")
                path.chmod(0o755)
            records = disk_records(root)
            manifest = parent / "runtime.json"
            manifest.write_text(json.dumps(records))
            image = parent / "runtime.sqfs"
            image.write_bytes(b"image")
            approval = dict(
                runtime_rootfs=canonical(records),
                squashfs_sha256=sha256(b"image").hexdigest(),
            )

            def probe():
                verify_runtime(root, approval, Path.read_bytes)
                return True

            gate = LabGate(True, [probe])
            with patch("control_plane.runtime_integrity.mounted_image"):
                self.assertTrue(gate.active())
                for path in [*targets, image, manifest]:
                    saved = path.read_bytes()
                    path.write_bytes(b"changed")
                    self.assertFalse(gate.active())
                    path.write_bytes(saved)
            self.assertFalse(gate.active())

    def test_private_credentials_only_once(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            template = "preview: ${READER_HASH}\npublish: ${PUBLISH01_HASH}"
            create(directory, template)
            self.assertNotIn(
                (directory / "publish").read_text(),
                (directory / "mediamtx.yml").read_text(),
            )
            self.assertIn(
                "Authorization: Basic", (directory / "preview.conf").read_text()
            )
            self.assertNotIn("Bearer", (directory / "tokens.json").read_text())
            self.assertFalse((directory / "verified-artifact").exists())
            for path in directory.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                create(directory, template)

    def test_guest_installers_fail_closed(self):
        for path in Path("lab/install").glob("*.sh"):
            subprocess.run(["bash", "-n", path], check=True)
            if path.name != "guest.sh":
                self.assertIn('source "$(dirname "$0")/guest.sh"', path.read_text())
                self.assertNotIn("systemctl start kliper-gw", path.read_text())
                self.assertNotEqual(
                    subprocess.run(["bash", path], capture_output=True).returncode, 0
                )
        db = Path("lab/install/database.sh").read_text()
        for check_text in (
            "pg_controldata",
            "system_identifier",
            "database_acl.sql",
            "check_readiness",
            "listen_addresses = ''",
            "scram-sha-256",
        ):
            self.assertIn(check_text, db)

    def test_no_environment_devices_or_foreign_chain(self):
        vm = Path("lab/vm")
        args = (vm / "common.sh").read_text() + (vm / "30-run.sh").read_text()
        for key in ("VM_MONITOR", "VM_AUDIO", "VM_DISPLAY", "export.img"):
            self.assertNotIn(key, args)
        self.assertIn("-nodefaults", args)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for file in ("base.qcow2", "lab01.qcow2"):
                (root / file).touch()
            info = {
                "virtual-size": 20 * 1024**3,
                "dirty-flag": False,
                "format-specific": {"data": {}},
            }
            wrong = info | {"backing-filename": "/other"}
            with patch(
                "subprocess.check_output",
                side_effect=[json.dumps(info), json.dumps(wrong)],
            ):
                with self.assertRaises(ValueError):
                    check(root)

    def test_service_boundaries(self):
        with tempfile.TemporaryDirectory() as temp:
            from contextlib import chdir

            with chdir(temp):
                out = Path("slot")
                render(out)
                api = (out / "kliper-api.service").read_text()
                for item in (
                    "User=kl-api",
                    "127.0.0.1",
                    "KLIPER_LAB_LIFECYCLE=1",
                    "/run/dbus",
                    "/run/systemd/private",
                    "LoadCredential=",
                    "wait_ready",
                    "MemoryMax=",
                    "CPUQuota=",
                ):
                    self.assertIn(item, api)
                live = (out / "kliper-live.service").read_text()
                for item in (
                    "kl-reader",
                    "--vo=drm",
                    "--ao=alsa",
                    "--include=%d/preview",
                    "/dev/tty7",
                ):
                    self.assertIn(item, live)
                self.assertNotIn("Authorization", live)
