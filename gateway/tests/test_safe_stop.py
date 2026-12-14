"""R04 against a real local engine, under a throwaway project name.

The real development project is never addressed: the guard's project name is
replaced for the duration of each test.
"""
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
        self.docker("network", "create", "--internal",
                    "--label", f"com.docker.compose.project={self.project}",
                    "--label", "com.docker.compose.network=dev", self.network)
        self.addCleanup(gw.run, ["docker", "network", "rm", self.network])
        self.docker("volume", "create", self.volume)
        self.addCleanup(gw.run, ["docker", "volume", "rm", self.volume])

    def docker(self, *args):
        result = gw.run(["docker", *args], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def container(self, service, directory=None):
        directory = directory or str(self.local.DEV_DIR)
        name = f"{self.project}-{service}-1"
        labels = {"project": self.project, "service": service, "project.working_dir": directory,
                  "project.config_files": directory + "/compose.yaml"}
        args = ["run", "-d", "--name", name, "--network", self.network, "-v", f"{self.volume}:/data"]
        for key, value in labels.items():
            args += ["--label", f"com.docker.compose.{key}={value}"]
        self.docker(*args, "--entrypoint", "sleep", gw.ALPINE_IMAGE, "120")
        self.addCleanup(gw.run, ["docker", "rm", "-f", name])
        return name

    def running(self, name):
        return self.docker("inspect", "--format", "{{.State.Running}}", name) == "true"

    def test_stop_then_down_keep_the_volume(self):
        names = [self.container("gateway"), self.container("mediamtx")]
        self.local.safe_stop(remove=False)
        self.assertEqual([self.running(n) for n in names], [False, False])
        self.local.safe_stop(remove=True)
        for name in names:
            self.assertNotEqual(gw.run(["docker", "inspect", name]).returncode, 0)
        self.assertNotEqual(gw.run(["docker", "network", "inspect", self.network]).returncode, 0)
        self.docker("volume", "inspect", self.volume)

    def test_one_foreign_container_leaves_everything_running(self):
        names = [self.container("gateway"), self.container("mediamtx", "/another/checkout/dev")]
        with self.assertRaises(SystemExit) as caught:
            self.local.safe_stop(remove=True)
        self.assertIn("ownership not provable", str(caught.exception))
        self.assertEqual([self.running(n) for n in names], [True, True])


if __name__ == "__main__":
    unittest.main()
