"""R04 against a real local engine, under throwaway project names.

The real development project is never addressed: the guard's project name is
replaced for the duration of each test. Networks and the --rm sender are created
by Compose from the real dev/compose.yaml. No case is retried.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid
from unittest.mock import patch

import test_gateway as gw


def setUpModule():
    gw.setUpModule()


class SafeStopEngineTest(unittest.TestCase):
    def setUp(self):
        import local_docker
        self.local = local_docker
        self.project = "kliper-safestop-fixture-" + uuid.uuid4().hex[:10]
        self.enterContext(patch.object(local_docker, "DEV_PROJECT", self.project))
        self.network = self.project + "_dev"
        self.volume = self.project + "-data"
        self.addCleanup(self.remove_fixtures)
        self.docker("volume", "create", self.volume)

    def remove_fixtures(self):
        label = f"label=com.docker.compose.project={self.project}"
        for ident in gw.run(["docker", "ps", "-aq", "--filter", label]).stdout.split():
            gw.run(["docker", "rm", "-f", ident], timeout=60)
        gw.run(["docker", "rm", "-f", self.project + "-stranger"], timeout=60)
        gw.run(["docker", "network", "rm", self.network])
        gw.run(["docker", "volume", "rm", self.volume])

    def docker(self, *args, env=None):
        result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=180,
                                env=None if env is None else {**os.environ, **env})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def sender(self, compose_file=None, checkout=None):
        """`compose run --rm`, which also creates the network."""
        compose_file = compose_file or self.local.DEV_DIR / "compose.yaml"
        env = {"KLIPER_DEV_ROOT": "/tmp/kliper-safestop-unused", "KLIPER_DEV_UID": "1000",
               "KLIPER_DEV_GID": "1000", "KLIPER_DEV_CHECKOUT": str(checkout or self.local.DEV_DIR)}
        self.docker("compose", "-p", self.project, "-f", str(compose_file), "--profile", "tools",
                    "run", "-d", "--rm", "--no-deps", "sender", "-hide_banner", "-loglevel", "error",
                    "-re", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=5", "-f", "null", "-", env=env)

    def make_network(self, owner=None):
        labels = ["--label", f"com.docker.compose.project={self.project}",
                  "--label", "com.docker.compose.network=dev"]
        if owner:
            labels += ["--label", f"{self.local.NETWORK_OWNER_LABEL}={owner}"]
        self.docker("network", "create", "--internal", *labels, self.network)

    def container(self, service, directory=None):
        directory = directory or str(self.local.DEV_DIR)
        name = f"{self.project}-{service}-1"
        labels = {"project": self.project, "service": service, "project.working_dir": directory,
                  "project.config_files": directory + "/compose.yaml"}
        args = ["run", "-d", "--name", name, "--network", self.network, "-v", f"{self.volume}:/data"]
        for key, value in labels.items():
            args += ["--label", f"com.docker.compose.{key}={value}"]
        self.docker(*args, "--entrypoint", "sleep", gw.ALPINE_IMAGE, "300")
        return name

    def names(self):
        return self.docker("ps", "-a", "--format", "{{.Names}}", "--filter",
                           f"label=com.docker.compose.project={self.project}").split()

    def network_exists(self):
        return gw.run(["docker", "network", "inspect", self.network]).returncode == 0

    def running(self, name):
        return self.docker("inspect", "--format", "{{.State.Running}}", name) == "true"

    def full_stack(self):
        self.sender()
        return [self.container("gateway"), self.container("mediamtx")]

    def assert_gone(self):
        self.assertEqual(self.names(), [])
        self.assertFalse(self.network_exists())
        self.docker("volume", "inspect", self.volume)

    def test_down_with_an_active_auto_remove_sender_then_again(self):
        self.full_stack()
        self.assertEqual(len(self.names()), 3)
        self.local.safe_stop(remove=True)
        self.assert_gone()
        self.local.safe_stop(remove=True)

    def test_stop_keeps_standard_containers_then_down(self):
        names = self.full_stack()
        self.local.safe_stop(remove=False)
        self.assertEqual([self.running(n) for n in names], [False, False])
        self.assertTrue(self.network_exists())
        self.local.safe_stop(remove=True)
        self.assert_gone()

    def test_sender_disappears_between_inspection_and_removal(self):
        self.full_stack()
        sender = next(n for n in self.names() if "-sender-" in n)
        owned = self.local.owned_resources

        def inspected_then_gone():
            result = owned()
            self.assertEqual(len(result[0]), 3)
            self.docker("rm", "-f", sender)
            return result
        with patch.object(self.local, "owned_resources", inspected_then_gone):
            self.local.safe_stop(remove=True)
        self.assert_gone()

    def test_real_docker_error_stays_visible(self):
        self.full_stack()
        change = self.local.change

        def stranger_attaches(kind, ident, *args, **kwargs):
            if kind == "network":
                name = self.project + "-stranger"
                self.docker("run", "-d", "--name", name, "--network", self.network,
                            "--entrypoint", "sleep", gw.ALPINE_IMAGE, "300")
            change(kind, ident, *args, **kwargs)
        with patch.object(self.local, "change", stranger_attaches):
            with self.assertRaises(SystemExit) as caught:
                self.local.safe_stop(remove=True)
        self.assertIn("docker network rm failed", str(caught.exception))
        self.assertIn("active endpoints", str(caught.exception))
        self.assertTrue(self.network_exists())

    def test_own_empty_network_is_removed(self):
        self.sender()
        self.docker("rm", "-f", *self.names())
        self.local.require_own_network()
        self.local.safe_stop(remove=True)
        self.assert_gone()

    def test_empty_network_of_another_checkout_is_left(self):
        with tempfile.TemporaryDirectory() as other:
            compose = Path(other) / "compose.yaml"
            compose.write_text((self.local.DEV_DIR / "compose.yaml").read_text())
            self.sender(compose, checkout=other)
        self.docker("rm", "-f", *self.names())
        self.local.safe_stop(remove=True)
        self.assertTrue(self.network_exists())
        with self.assertRaises(SystemExit):
            self.local.require_own_network()

    def test_network_without_identity_is_left_but_own_containers_go(self):
        self.make_network()
        self.container("gateway")
        self.local.safe_stop(remove=True)
        self.assertEqual(self.names(), [])
        self.assertTrue(self.network_exists())
        with self.assertRaises(SystemExit):
            self.local.require_own_network()

    def test_foreign_container_on_the_network_stops_everything(self):
        self.make_network(owner=self.local.DEV_DIR)
        names = [self.container("gateway")]
        self.docker("run", "-d", "--name", self.project + "-stranger", "--network", self.network,
                    "--entrypoint", "sleep", gw.ALPINE_IMAGE, "300")
        with self.assertRaises(SystemExit):
            self.local.safe_stop(remove=True)
        self.assertTrue(self.network_exists())
        self.assertEqual([self.running(n) for n in names], [True])

    def test_one_foreign_container_leaves_everything_running(self):
        names = self.full_stack()
        names.append(self.container("sender", "/another/checkout/dev"))
        with self.assertRaises(SystemExit) as caught:
            self.local.safe_stop(remove=True)
        self.assertIn("ownership not provable", str(caught.exception))
        self.assertEqual([self.running(n) for n in names], [True, True, True])
        self.assertEqual(len(self.names()), 4)


if __name__ == "__main__":
    unittest.main()
