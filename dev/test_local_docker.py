"""Run with python3 -m unittest discover -s dev."""
import os
from pathlib import Path
import stat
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


if __name__ == "__main__":
    unittest.main()
