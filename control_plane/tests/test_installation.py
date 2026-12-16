"""Offline lab regression checks. No system manager, guest or network required."""

from contextlib import chdir
import json
import os
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import urlopen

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

    def test_installer_guard_is_identical_and_pins_guest_check(self):
        install = Path("lab/install")
        guest = (install / "guest.sh").read_text()
        digest = sha256(guest.encode()).hexdigest()
        for tool in ("cat", "ls", "dpkg", "grep"):
            self.assertIn(f"/usr/bin/{tool} ", guest)
        blocks = set()
        for path in install.glob("*.sh"):
            subprocess.run(["bash", "-n", path], check=True)
            if path.name == "guest.sh":
                continue
            text = path.read_text()
            block = text[: text.index("# --- end guard ---")]
            blocks.add(block)
            self.assertTrue(text.startswith("#!/bin/bash -p\n"))
            self.assertIn(f"= {digest} ]]", block)
            self.assertNotIn("--clean-env", text)
            self.assertNotIn("systemctl start kliper-gw", text)
        self.assertEqual(len(blocks), 1)
        application = (install / "application.sh").read_text()
        self.assertIn("conf=/mnt/app/slot/kliper.conf\n", application)
        self.assertIn('systemd-sysusers "$conf"\n', application)
        self.assertNotIn("sysusers ./", application)
        db = (install / "database.sh").read_text()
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


# Ubuntu 24.04, the guest's distribution. CI pulls it before the tests run.
UBUNTU = "ubuntu:24.04@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18"
# The exact systemd build installed in the guest image, and the one library the container lacks.
SYSTEMD = {
    "libkmod2_31+20240202-2ubuntu7.2_amd64.deb": "a9cbdc424bc0a5c8af3d6445488a48de76df5ff4d76b7dab8aaf88f712358bbc",
    "libsystemd-shared_255.4-1ubuntu8.17_amd64.deb": "8722a69d99c1a7e6f72c5389e9c6d8053d95d2f5f4fede5dc83118f735812518",
    "systemd_255.4-1ubuntu8.17_amd64.deb": "250345b73e42a97ee71cae7c1e470897dfad3c639eb0a7aafe4f9a3a29871cb2",
}
ENTRYPOINTS = ("packages.sh", "application.sh", "runtime.sh", "database.sh")


def in_container(mounts, script, *args):
    """Throwaway offline container on the local engine. Nothing is pulled here."""
    command = ["docker", "-H", "unix:///var/run/docker.sock", "run", "--rm"]
    command += ["--pull", "never", "--network", "none"]
    command += ["--label", "io.kliper.control-test=true"]
    for source, target in [*mounts, (Path(script).resolve(), "/probe.sh")]:
        command += ["-v", f"{Path(source).resolve()}:{target}:ro"]
    return subprocess.check_output(
        [*command, UBUNTU, "bash", "/probe.sh", *args], text=True, timeout=600
    )


@unittest.skipUnless(
    os.environ.get("KLIPER_TEST_PG_CONTAINER"), "needs the isolated Docker test setup"
)
class InstallerContainerTests(unittest.TestCase):
    def test_guard_refuses_before_any_mutation(self):
        # Wrong or damaged guard, wrong guest, wrong argument: the guard's own exit code.
        refused = (
            "missing blank truncated altered replaced symlink directory owner writable "
            "vendor uuid network arch codename argument env_function env_shadow "
            "env_variable env_startup"
        ).split()
        # Caller-controlled arguments, functions, shell options and ways of starting.
        hostile = (
            "codex_pair marker_only function_only marker_function marker_uuid "
            "marker_network marker_arch marker_approved shellopts posix_environment "
            "startup_functions startup_sabotage direct_hostile bash_p_hostile "
            "clean_bash_wrong relative_hostile sh_hostile stdin_hostile dashc_hostile "
            "source_hostile interactive_hostile stdin_approved dashc_approved "
            "source_approved sh_approved newline_argument"
        ).split()
        accepted = (
            "good install ok_direct ok_bash_p ok_clean_bash ok_relative "
            "ok_hostile_environment"
        ).split()
        output = in_container(
            [("lab/install", "/src")],
            "control_plane/tests/guard_probe.sh",
            "/src",
            *accepted,
            *refused,
            *hostile,
        )
        results = {}
        for line in output.splitlines():
            if line.startswith("RESULT "):
                _, script, case, *fields = line.split()
                results[script, case] = dict(f.split("=") for f in fields)
        cases = len(accepted) + len(refused) + len(hostile)
        self.assertEqual(len(results), len(ENTRYPOINTS) * cases)
        untouched = dict(reached="0", mutations="0", files="0")
        for script in ENTRYPOINTS:
            for case in refused + hostile:
                with self.subTest(script=script, case=case):
                    result = dict(results[script, case])
                    code = result.pop("rc")
                    self.assertNotEqual(code, "0")
                    self.assertEqual(result, untouched)
                    if case in refused:
                        self.assertEqual(code, "70")
            for case in accepted:
                with self.subTest(script=script, case=case):
                    self.assertEqual(results[script, case]["rc"], "0")
                    self.assertNotEqual(results[script, case]["mutations"], "0")
        for line in output.splitlines():
            if line.startswith("SYSUSERS "):
                self.assertTrue(line.endswith(" /mnt/app/slot/kliper.conf"), line)

    def test_identities_with_the_guest_systemd_build(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            root = temp / "root"
            for name, digest in SYSTEMD.items():
                url = "https://launchpad.net/ubuntu/+archive/primary/+files/" + name
                with urlopen(url, timeout=120) as response:
                    data = response.read()
                self.assertEqual(sha256(data).hexdigest(), digest, name)
                (temp / name).write_bytes(data)
                subprocess.run(["dpkg-deb", "-x", temp / name, root], check=True)
            with chdir(temp):
                render(Path("slot"))
            output = in_container(
                [(root, "/x"), (temp / "slot", "/slot")],
                "control_plane/tests/sysusers_probe.sh",
            )
        lines = [line.split() for line in output.splitlines()]
        self.assertEqual([x[2] for x in lines if x[0] == "DRY"], ["0"] * 5)
        self.assertIn(["RELATIVE", "1"], lines)
        self.assertIn(["CREATE", "0"], lines)
        users = dict(api=24101, supervisor=24102, broker=24103, mtx=24104)
        users |= dict(authority=24105, reader=24106, source=24107, gw01=24201)
        self.assertEqual(
            {x[1]: (int(x[2]), int(x[3])) for x in lines if x[0] == "USER"},
            {f"kl-{name}": (uid, uid) for name, uid in users.items()},
        )
        groups = {f"kl-{name}": uid for name, uid in users.items()}
        groups |= {"kl-db": 24112, "kl-ipc": 24110, "kl-proof": 24111}
        self.assertEqual({x[1]: int(x[2]) for x in lines if x[0] == "GROUP"}, groups)
