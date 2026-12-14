"""Run with python3 -m unittest discover -s dev."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import local_docker as local


class LocalDockerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.socket = self.enterContext(patch.object(local, "SOCKET"))
        self.socket.resolve.return_value = Path("/run/docker.sock")
        self.socket.stat.return_value.st_mode = 0o660
        self.output = self.enterContext(patch.object(local, "output"))
        self.output.side_effect = ["default", local.HOST, "linux/zorin"]

    def test_native(self):
        local.require_local()
        self.output.assert_called_with(*local.DOCKER, "info", "--format", "{{.OSType}}/{{.Name}}")

    @patch("platform.release", return_value="6.6-microsoft-standard-WSL2")
    def test_wsl(self, _):
        self.socket.resolve.return_value = Path("/mnt/wsl/docker-desktop/shared-sockets/guest-services/docker.sock")
        self.output.side_effect = ["default", local.HOST, "linux/docker-desktop"]
        local.require_local()

    def test_overrides(self):
        for name in ["DOCKER_CONTEXT", "DOCKER_HOST", "BUILDKIT_HOST", "BUILDX_BUILDER"]:
            with patch.dict(os.environ, {name: "remote"}), self.assertRaises(SystemExit):
                local.require_local()
        self.output.assert_not_called()

    def test_remote_context(self):
        self.output.side_effect = ["other"]
        with self.assertRaises(SystemExit):
            local.require_local()

    def test_remote_or_unapproved_endpoint(self):
        for endpoint in ["tcp://remote:2375", "ssh://remote", "unix:///tmp/docker.sock"]:
            self.output.side_effect = ["default", endpoint]
            with self.assertRaises(SystemExit):
                local.require_local()

    def test_redirected_socket(self):
        self.socket.resolve.return_value = Path("/tmp/docker.sock")
        with self.assertRaises(SystemExit):
            local.require_local()

    def test_missing_socket(self):
        self.socket.is_socket.return_value = False
        with self.assertRaises(SystemExit):
            local.require_local()

    def test_public_socket(self):
        self.socket.stat.return_value.st_mode = 0o666
        with self.assertRaises(SystemExit):
            local.require_local()
