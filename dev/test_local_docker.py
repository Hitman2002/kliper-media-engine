"""Run with python3 -m unittest discover -s dev."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import local_docker as local

NOTHING = [""] * 6  # Empty ps/network/volume listings for both server projects.


class LocalDockerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.socket = self.enterContext(patch.object(local, "SOCKET"))
        self.socket.resolve.return_value = Path("/run/docker.sock")
        self.socket.stat.return_value.st_mode = 0o660
        self.output = self.enterContext(patch.object(local, "output"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = root / "config" / "dev-host.json"
        self.machine_id = root / "machine-id"
        self.machine_id.write_text("0123456789abcdef\n")
        self.server_root = root / "srv" / "kliper-engine-staging"
        self.enterContext(patch.object(local, "MARKER", self.marker))
        self.enterContext(patch.object(local, "MACHINE_ID", self.machine_id))
        self.enterContext(patch.object(local, "SERVER_ROOTS", (self.server_root,)))

    def engine(self, name="linux/zorin", listings=NOTHING):
        self.output.side_effect = ["default", local.HOST, name, *listings]

    def authorize(self):
        self.engine()
        local.authorize()

    def assert_rejected(self, text):
        with self.assertRaises(SystemExit) as caught:
            local.require_local()
        self.assertIn(text, str(caught.exception))

    def test_authorized_native(self):
        self.authorize()
        self.assertEqual(stat.S_IMODE(self.marker.stat().st_mode), 0o600)
        self.assertNotIn("0123456789abcdef", self.marker.read_text())
        self.engine()
        local.require_local()

    def test_check_never_creates_opt_in(self):
        self.engine()
        self.assert_rejected("not authorized")
        self.assertFalse(self.marker.exists())

    def test_other_machine(self):
        self.authorize()
        self.machine_id.write_text("another-machine\n")
        self.engine()
        self.assert_rejected("another machine")

    def test_missing_machine_identity(self):
        self.authorize()
        self.machine_id.unlink()
        self.engine()
        self.assert_rejected("identity unavailable")

    def test_unsafe_or_damaged_marker(self):
        self.authorize()
        self.marker.chmod(0o644)
        self.engine()
        self.assert_rejected("unsafe")
        self.marker.chmod(0o600)
        self.marker.write_text("not json")
        self.engine()
        self.assert_rejected("unreadable")
        target = self.marker.with_name("copy")
        self.marker.rename(target)
        self.marker.symlink_to(target)
        self.engine()
        self.assert_rejected("symlink")

    def test_server_directory(self):
        self.authorize()
        self.server_root.mkdir(parents=True)
        self.engine()
        self.assert_rejected("server environment")
        self.engine()
        with self.assertRaises(SystemExit):
            local.authorize()

    def test_server_docker_resources(self):
        self.authorize()
        for index in range(len(NOTHING)):
            with self.subTest(listing=index):
                listings = list(NOTHING)
                listings[index] = "deadbeef"
                self.engine(listings=listings)
                self.assert_rejected("server environment")

    def test_wsl(self):
        self.socket.resolve.return_value = Path(
            "/mnt/wsl/docker-desktop/shared-sockets/guest-services/docker.sock")
        with patch("platform.release", return_value="6.6-microsoft-standard-WSL2"):
            self.engine("linux/docker-desktop")
            local.authorize()
            self.engine("linux/docker-desktop")
            local.require_local()
            self.engine("linux/other")
            self.assert_rejected("Linux Docker daemon")

    def test_socket_change_invalidates_opt_in(self):
        self.authorize()
        self.socket.resolve.return_value = Path(
            "/mnt/wsl/docker-desktop/shared-sockets/guest-services/docker.sock")
        with patch("platform.release", return_value="6.6-microsoft-standard-WSL2"):
            self.engine("linux/docker-desktop")
            self.assert_rejected("another machine or Docker socket")

    def test_overrides(self):
        for name in ["DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS", "DOCKER_TLS_VERIFY",
                     "BUILDKIT_HOST", "BUILDX_BUILDER"]:
            with self.subTest(name=name), patch.dict(os.environ, {name: "remote"}):
                self.assert_rejected(name)
        self.output.assert_not_called()

    def test_remote_context(self):
        self.output.side_effect = ["other"]
        self.assert_rejected("context")

    def test_remote_or_unapproved_endpoint(self):
        for endpoint in ["tcp://remote:2375", "ssh://remote", "unix:///tmp/docker.sock"]:
            self.output.side_effect = ["default", endpoint]
            self.assert_rejected("Unix socket")

    def test_redirected_socket(self):
        self.engine()
        self.socket.resolve.return_value = Path("/tmp/docker.sock")
        self.assert_rejected("socket target")

    def test_missing_socket(self):
        self.engine()
        self.socket.is_socket.return_value = False
        self.assert_rejected("Unix socket")

    def test_public_socket(self):
        self.engine()
        self.socket.stat.return_value.st_mode = 0o666
        self.assert_rejected("world-writable")


    def assert_test_host_rejected(self, text):
        with self.assertRaises(SystemExit) as caught:
            local.require_test_host()
        self.assertIn(text, str(caught.exception))

    def test_ci_waives_only_the_marker(self):
        os.environ["GITHUB_ACTIONS"] = "true"
        self.engine()
        local.require_test_host()
        self.assertEqual(os.environ["DOCKER_HOST"], local.HOST)
        self.assertFalse(self.marker.exists())
        self.engine()
        local.require_test_host()  # Repeated by every test module.
        self.engine()
        with self.assertRaises(SystemExit):  # The dev stack still needs the marker.
            local.require_local()

    def test_local_test_run_needs_the_marker(self):
        for value in (None, "", "false", "1"):
            with self.subTest(value=value), patch.dict(os.environ, {} if value is None else
                                                       {"GITHUB_ACTIONS": value}):
                self.engine()
                self.assert_test_host_rejected("not authorized")

    def test_ci_keeps_endpoint_checks(self):
        ci = {"GITHUB_ACTIONS": "true", "CI": "true", "RUNNER_ENVIRONMENT": "github-hosted"}
        for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "BUILDKIT_HOST"):
            with self.subTest(name=name), patch.dict(os.environ, ci | {name: "tcp://remote:2375"}):
                self.output.reset_mock()
                self.assert_test_host_rejected(name)
                self.output.assert_not_called()
        with patch.dict(os.environ, ci):
            self.output.side_effect = ["remote"]
            self.assert_test_host_rejected("context")
            self.output.side_effect = ["default", "ssh://remote"]
            self.assert_test_host_rejected("Unix socket")
            self.engine(listings=["deadbeef"] + NOTHING[1:])
            self.assert_test_host_rejected("server environment")

    def test_test_entry_points_refuse_a_remote_endpoint_in_ci(self):
        """Run the real entry points with a recording stand-in for docker."""
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            fake = Path(tmp) / "docker"
            fake.write_text(f'#!/bin/sh\necho "$@" >> {calls}\nexit 1\n')
            fake.chmod(0o755)
            tests = Path(__file__).resolve().parents[1] / "gateway" / "tests"
            env = {"PATH": f"{tmp}:/usr/bin:/bin", "GITHUB_ACTIONS": "true",
                   "DOCKER_HOST": "tcp://192.0.2.1:2375", "PYTHONDONTWRITEBYTECODE": "1"}
            for command in (["-c", "import test_gateway; test_gateway.setUpModule()"],
                            ["broadcast_probe.py", "--image", "unused"],
                            ["-m", "unittest", "test_pilot_isolation"]):
                with self.subTest(command=command):
                    result = subprocess.run([sys.executable, *command], cwd=tests, env=env,
                                            capture_output=True, text=True, timeout=60)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("unset DOCKER_HOST", result.stderr)
            self.assertFalse(calls.exists(), "docker was called")


class SafeStopTests(unittest.TestCase):
    """The daemon is simulated: no test here contacts Docker."""

    def setUp(self):
        LocalDockerTests.setUp(self)
        self.containers = [self.container("gateway"), self.container("mediamtx")]
        self.network = {"Name": "kliper-engine-dev_dev", "Containers": {"id-gateway": {}},
                        "Labels": {"com.docker.compose.network": "dev"}}
        self.output.side_effect = self.answer
        self.changes = []
        run = self.enterContext(patch.object(local.subprocess, "run"))
        run.side_effect = lambda args, **kwargs: self.changes.append(args[len(local.DOCKER):])
        self.enterContext(patch("builtins.print"))

    def container(self, service, **labels):
        return {"Id": f"id-{service}", "Name": f"/kliper-engine-dev-{service}-1", "Config": {"Labels": {
            "com.docker.compose.project": "kliper-engine-dev",
            "com.docker.compose.service": service,
            "com.docker.compose.project.working_dir": str(local.DEV_DIR),
            "com.docker.compose.project.config_files": str(local.DEV_DIR / "compose.yaml")} | labels}}

    def answer(self, *args):
        if args[1:3] == ("context", "show"):
            return "default"
        if args[1:3] == ("context", "inspect"):
            return local.HOST
        command = args[len(local.DOCKER):]
        if command[0] == "info":
            return "linux/zorin"
        server = any(p in command[-1] for p in local.SERVER_PROJECTS)
        if command[0] == "ps":
            return "" if server else " ".join(c["Id"] for c in self.containers)
        if command[0] == "volume":
            self.assertTrue(server, "safe stop looked for own volumes")
            return ""
        if command[:2] == ("network", "ls"):
            return "" if server or not self.network else "net-id"
        if command[0] == "inspect":
            return json.dumps(self.containers)
        if command[:2] == ("network", "inspect"):
            return json.dumps([self.network])
        self.fail(f"unexpected docker call {command}")

    def assert_refused(self, text):
        for remove in (False, True):
            with self.assertRaises(SystemExit) as caught:
                local.safe_stop(remove)
            self.assertIn(text, str(caught.exception))
        self.assertEqual(self.changes, [])

    def test_down_without_marker_removes_only_verified_ids(self):
        local.safe_stop(remove=True)
        ids = ["id-gateway", "id-mediamtx"]
        self.assertEqual(self.changes, [["stop", "-t", "7", *ids], ["rm", *ids],
                                        ["network", "rm", "net-id"]])

    def test_stop_keeps_containers_and_network(self):
        local.safe_stop(remove=False)
        self.assertEqual(self.changes, [["stop", "-t", "7", "id-gateway", "id-mediamtx"]])

    def test_damaged_and_revoked_marker(self):
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text("not json")
        self.marker.chmod(0o644)
        local.safe_stop(remove=False)
        with self.assertRaises(SystemExit):
            local.require_local()
        self.marker.unlink()
        local.safe_stop(remove=True)
        with self.assertRaises(SystemExit):
            local.require_local()
        self.assertEqual([c[0] for c in self.changes], ["stop", "stop", "rm", "network"])
        self.assertFalse(self.marker.exists())

    def test_foreign_checkout_service_or_name_is_refused(self):
        foreign = [{"com.docker.compose.project.working_dir": "/elsewhere/dev"},
                   {"com.docker.compose.project.config_files": "/elsewhere/compose.yaml"},
                   {"com.docker.compose.service": "database"},
                   {"com.docker.compose.project": "other"}]
        for labels in foreign:
            with self.subTest(labels=labels):
                self.containers = [self.container("mediamtx"), self.container("gateway", **labels)]
                self.assert_refused("ownership not provable")
        self.containers = [self.container("gateway") | {"Name": "/someone-elses"}]
        self.assert_refused("ownership not provable")

    def test_foreign_network_or_attachment_is_refused(self):
        self.network["Containers"]["id-stranger"] = {}
        self.assert_refused("ownership not provable")
        self.network = {"Name": "kliper-engine-staging_db", "Labels": {}}
        self.assert_refused("ownership not provable")

    def test_server_machine_and_remote_endpoint_are_refused(self):
        self.server_root.mkdir(parents=True)
        self.assert_refused("server environment")
        self.server_root.rmdir()
        for name in ("DOCKER_HOST", "DOCKER_CONTEXT"):
            with self.subTest(name=name), patch.dict(os.environ, {name: "tcp://remote:2375"}):
                self.assert_refused(name)

    def test_nothing_to_stop(self):
        self.containers, self.network = [], None
        local.safe_stop(remove=True)
        self.assertEqual(self.changes, [])


class WrapperTests(unittest.TestCase):
    def test_stop_actions_are_dispatched_before_the_opt_in_and_compose(self):
        script = (Path(__file__).with_name("kliper-dev.sh")).read_text()
        dispatch = script.index('exec python3 "$repo/dev/local_docker.py" "$action"')
        self.assertLess(dispatch, script.index('python3 "$repo/dev/local_docker.py"\n'))
        self.assertLess(dispatch, script.index("compose=("))


if __name__ == "__main__":
    unittest.main()
