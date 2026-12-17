"""The targeted guest upgrade, run for real in a disposable container with command twins.

The installation is laid out from the installed commit with the installer's own copy commands
and the modes of the medium. The full rehearsal with real systemd and PostgreSQL is
lab/upgrade/simulate, which needs the private lab media and does not run here.
"""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
UPGRADE = REPO / "lab/upgrade"
INSTALLED = "67536ff8f518830d272284f6617ec47658101650"
# The accepted target of this package. build.sh refuses any commit that changes more than the
# six targets, so a later commit (1B.2.9 changes three more files) needs its own package.
TARGET = "358114635bc544ada58913315ab4c11ea0542290"
UBUNTU = "ubuntu:24.04@sha256:b70dd3c4c01054b2d52f59986b17a9b070612a0a8eee1bc8a8dde885bd120e18"
# The copy commands of the installer that place the six targets and the rest of the baseline.
INSTALL = (
    'cp -r slot "$app/"',
    'cp -r control_plane lab "$site/"',
    'cp -r control_plane "$app/"',
    "install -m644 slot/*.service /etc/systemd/system/",
)


def guard(script):
    text = script.read_text()
    return text[text.index("# --- guard:") : text.index("# --- end guard ---")]


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True)


class PackageTests(unittest.TestCase):
    def test_guest_guard_is_that_of_the_installers(self):
        self.assertEqual(
            guard(UPGRADE / "upgrade.sh"), guard(REPO / "lab/install/runtime.sh")
        )

    def test_install_commands_match_the_installer(self):
        text = git("show", f"{INSTALLED}:lab/install/application.sh")
        for line in INSTALL:
            self.assertIn(line + "\n", text)


@unittest.skipUnless(shutil.which("docker"), "needs Docker")
class UpgradeTests(unittest.TestCase):
    def test_cycle_refusals_and_interruptions(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            package, medium = temp / "package", temp / "medium"
            medium.mkdir()
            subprocess.run(
                [UPGRADE / "build.sh", INSTALLED, TARGET, package],
                check=True,
                capture_output=True,
            )
            # Test the script of this checkout, listed as build.sh lists it.
            shutil.copy(UPGRADE / "upgrade.sh", package)
            subprocess.run(
                "find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z "
                "| xargs -0 sha256sum > SHA256SUMS",
                shell=True,
                check=True,
                cwd=package,
            )
            archive = temp / "installed.tar"
            git("archive", "-o", str(archive), INSTALLED, "control_plane", "lab")
            shutil.unpack_archive(archive, medium, filter="data")
            subprocess.run(
                ["python3", "-I", "lab/review/render.py", "slot"],
                check=True,
                capture_output=True,
                cwd=medium,
            )
            done = subprocess.run(
                [
                    *("docker", "-H", "unix:///var/run/docker.sock", "run", "--rm"),
                    *("--network", "none", "--tmpfs", "/sys/fs/cgroup"),
                    *("-v", f"{package}:/package:ro", "-v", f"{medium}:/medium:ro"),
                    *("-v", f"{REPO}/control_plane/tests:/tests:ro"),
                    *(UBUNTU, "bash", "/tests/upgrade_probe.sh"),
                ],
                capture_output=True,
                text=True,
                timeout=600,
            )
        results = [
            line for line in done.stdout.splitlines() if line[:5] in ("PASS ", "FAIL ")
        ]
        failed = [line for line in results if line.startswith("FAIL ")]
        self.assertEqual((done.returncode, failed), (0, []), done.stdout + done.stderr)
        self.assertGreater(len(results), 70, done.stdout)


if __name__ == "__main__":
    unittest.main()
