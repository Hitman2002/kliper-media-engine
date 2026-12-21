"""The second targeted upgrade (laboratory profile without automatic recovery).

The first upgrade (INSTALLED -> FROM) is accepted and is never rebuilt differently: this module
pins its digest, derives what the guest holds from it, and checks the second package against that.
"""

import hashlib
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from test_upgrade import REPO, UBUNTU, git, guard

INSTALLED = "67536ff8f518830d272284f6617ec47658101650"
FROM = "358114635bc544ada58913315ab4c11ea0542290"
# The second package is defined by its accepted source commit, not by whatever HEAD is. A later
# branch may change other files (the tool refuses those by design) without touching this package.
SOURCE = "aed40df84f1843a43cdf5f1ad66e026eb4e4eaf0"
FIRST_PACKAGE_SHA256 = (
    "46bbd7f67a962ac517e502bbdc90fbeddf57661408fe3fc5294dd61510b04843"
)
TOOL = REPO / "lab/upgrade/recovery-guard"
TARGETS = ("worker.py", "slot_authority.py", "lab_service.py")
FIRST_TARGETS = ("systemd_slot.py", "unit_broker.py", "kliper-gw@01.service")


def sha(path):
    return subprocess.check_output(["sha256sum", str(path)], text=True).split()[0]


def build(script, *args, env=None):
    return subprocess.run(
        [str(script), *map(str, args)], capture_output=True, text=True, env=env
    )


def rows(path):
    return [line.split() for line in Path(path).read_text().splitlines()]


class Packages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.temp = Path(temp.name)
        cls.head = git("rev-parse", "--verify", f"{SOURCE}^{{commit}}").strip()
        cls.first = cls.temp / "first"
        cls.second = cls.temp / "second"
        done = build(REPO / "lab/upgrade/build.sh", INSTALLED, FROM, cls.first)
        assert done.returncode == 0, done.stderr
        done = build(TOOL / "build.sh", FROM, cls.head, cls.second)
        assert done.returncode == 0, done.stderr
        cls.output = done.stdout


class PackageTests(Packages):
    def test_guest_guard_is_that_of_the_installers(self):
        self.assertEqual(
            guard(TOOL / "upgrade.sh"), guard(REPO / "lab/install/runtime.sh")
        )

    def test_the_first_package_is_still_the_accepted_one(self):
        self.assertEqual(sha(self.first / "SHA256SUMS"), FIRST_PACKAGE_SHA256)
        self.assertEqual((self.first / "SOURCE_SHA").read_text().strip(), FROM)

    def test_the_second_package_holds_exactly_its_files(self):
        names = sorted(p.name for p in self.second.iterdir())
        self.assertEqual(
            names,
            sorted(
                [
                    "BASELINE",
                    "INSTALLED_SHA",
                    "MANIFEST",
                    "SHA256SUMS",
                    "SOURCE_SHA",
                    "guest.sh",
                    "upgrade.sh",
                    *TARGETS,
                ]
            ),
        )
        self.assertEqual((self.second / "INSTALLED_SHA").read_text().strip(), FROM)
        self.assertEqual((self.second / "SOURCE_SHA").read_text().strip(), self.head)
        self.assertIn(f"FROM={FROM}", (self.second / "upgrade.sh").read_text().split())
        self.assertIn("PACKAGE_SHA256 " + sha(self.second / "SHA256SUMS"), self.output)
        self.assertEqual(sha(self.second / "guest.sh"), sha(self.first / "guest.sh"))

    def test_package_files_are_the_committed_ones(self):
        """The package is frozen at SOURCE. The branch may move on (package 3 carries later changes)."""
        for name in TARGETS:
            blob = subprocess.check_output(
                ["git", "-C", str(REPO), "show", f"{SOURCE}:control_plane/{name}"]
            )
            self.assertEqual(
                sha(self.second / name), hashlib.sha256(blob).hexdigest(), name
            )

    def test_manifest_old_hashes_are_what_the_first_upgrade_left(self):
        """The guest's own record: the first package's BASELINE passed in the guest before apply."""
        first = {path: (h, mode) for h, mode, path in rows(self.first / "BASELINE")}
        manifest = rows(self.second / "MANIFEST")
        self.assertEqual(len(manifest), 6)
        for old, new, source, path in manifest:
            self.assertEqual(first[path], (old, "444"), path)
            self.assertEqual(new, sha(self.second / source), path)
            self.assertNotEqual(old, new)
        self.assertEqual(sorted({m[2] for m in manifest}), sorted(TARGETS))

    def test_slot_authority_is_the_accepted_one_with_jit_off(self):
        """PR #21 accepted this exact file: the digest of both guest copies is pinned."""
        accepted = "ce109c5a9081ea18467ad5b97474f383b9c7eb0db7b5ba6d1297e51f4a944677"
        manifest = rows(self.second / "MANIFEST")
        copies = [m for m in manifest if m[2] == "slot_authority.py"]
        self.assertEqual(len(copies), 2)
        for old, new, source, path in copies:
            self.assertEqual(new, accepted, path)
        self.assertEqual(sha(self.second / "slot_authority.py"), accepted)

    def test_baseline_is_the_guest_after_the_first_upgrade(self):
        """171 files: the first package's baseline, minus our targets, plus its own targets."""
        ours = {m[3] for m in rows(self.second / "MANIFEST")}
        expected = {
            (h, mode, path)
            for h, mode, path in rows(self.first / "BASELINE")
            if path not in ours
        }
        for _, new, _, path in rows(self.first / "MANIFEST"):
            expected.add((new, "644" if path.startswith("/etc/") else "444", path))
        got = {tuple(r) for r in rows(self.second / "BASELINE")}
        self.assertEqual(got - expected, set())
        self.assertEqual(expected - got, set())
        self.assertEqual(len(got), 171)

    def test_the_first_upgrade_targets_are_not_changed_again(self):
        for name in ("control_plane/systemd_slot.py", "control_plane/unit_broker.py"):
            self.assertEqual(git("show", f"{FROM}:{name}"), git("show", f"HEAD:{name}"))

    def test_builder_is_reproducible(self):
        again = self.temp / "again"
        done = build(TOOL / "build.sh", FROM, self.head, again)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sha(again / "SHA256SUMS"), sha(self.second / "SHA256SUMS"))


class BuilderRefusals(unittest.TestCase):
    """A commit that changes anything else must not yield a package."""

    def clone(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        clone = Path(temp.name)
        for args in (
            ("init", "-q"),
            ("fetch", "-q", str(REPO), SOURCE),
            ("checkout", "-q", "FETCH_HEAD"),
        ):
            subprocess.run(["git", "-C", str(clone), *args], check=True)
        return clone

    def commit(self, clone, path, text):
        target = clone / path
        target.write_text(target.read_text() + text)
        env = os.environ | dict(
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.invalid",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.invalid",
        )
        subprocess.run(
            ["git", "-C", str(clone), "commit", "-qam", "x"], check=True, env=env
        )

    def refuse(self, path, message):
        clone = self.clone()
        self.commit(clone, path, "\n# changed\n")
        done = build(
            clone / "lab/upgrade/recovery-guard/build.sh", FROM, "HEAD", clone / "out"
        )
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(message, done.stderr)
        self.assertFalse((clone / "out" / "SHA256SUMS").exists())

    def test_another_runtime_file(self):
        self.refuse("control_plane/app.py", "changes outside the package")

    def test_a_file_the_first_upgrade_changed(self):
        self.refuse(
            "control_plane/unit_broker.py", "NEW changes control_plane/unit_broker.py"
        )

    def test_installer_script(self):
        self.refuse("lab/install/runtime.sh", "changes outside the package")

    def test_wrong_installed_version(self):
        done = build(TOOL / "build.sh", INSTALLED, SOURCE, self.id_dir())
        self.assertNotEqual(done.returncode, 0)

    def id_dir(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name) / "out"


class PolicyLoadTests(unittest.TestCase):
    """The expressions upgrade.sh runs with the installed venv, against both code versions."""

    @classmethod
    def setUpClass(cls):
        text = (TOOL / "upgrade.sh").read_text()
        cls.snippet = {
            name: re.search(rf"^{name}='(.*?)'$", text, re.S | re.M)[1]
            for name in ("LOADED_NEW", "LOADED_OLD")
        }
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.temp = Path(temp.name)
        for name, commit in (("new", SOURCE), ("old", FROM)):
            site = cls.temp / name
            site.mkdir()
            archive = cls.temp / f"{name}.tar"
            git("archive", "-o", str(archive), commit, "control_plane")
            shutil.unpack_archive(archive, site, filter="data")

    def load(self, code, which):
        site = self.temp / code
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1])\n" + self.snippet[which],
                str(site),
            ],
            capture_output=True,
            text=True,
            cwd=self.temp,
        )

    def test_new_code_loads_the_laboratory_policy(self):
        done = self.load("new", "LOADED_NEW")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_old_code_does_not(self):
        self.assertNotEqual(self.load("old", "LOADED_NEW").returncode, 0)

    def test_old_code_passes_the_rollback_check(self):
        done = self.load("old", "LOADED_OLD")
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_new_code_fails_the_rollback_check(self):
        self.assertNotEqual(self.load("new", "LOADED_OLD").returncode, 0)

    def test_the_recovery_policy_without_jit_off_is_refused(self):
        """Only the missing jit=off differs from the accepted code: the check must see it."""
        shutil.copytree(self.temp / "new", self.temp / "nojit")
        target = self.temp / "nojit" / "control_plane" / "slot_authority.py"
        text = target.read_text()
        self.assertIn('db.execute("SET jit=off")', text)
        target.write_text(text.replace('db.execute("SET jit=off")', "pass"))
        self.assertNotEqual(self.load("nojit", "LOADED_NEW").returncode, 0)
        self.addCleanup(shutil.rmtree, self.temp / "nojit", True)

    def test_code_from_another_place_is_not_the_installed_one(self):
        other = self.temp / "elsewhere"
        shutil.copytree(self.temp / "new", other, dirs_exist_ok=True)
        done = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import sys; sys.path.insert(0, sys.argv[2])\n"
                + self.snippet["LOADED_NEW"],
                str(self.temp / "new"),
                str(other),
            ],
            capture_output=True,
            text=True,
            cwd=self.temp,
        )
        self.assertNotEqual(done.returncode, 0)


@unittest.skipUnless(shutil.which("docker"), "needs Docker")
class UpgradeCycle(Packages):
    """check, apply, rollback, refusals and interruptions, from the guest as the first upgrade left it."""

    def test_cycle_refusals_and_interruptions(self):
        package, medium = self.second, self.temp / "medium"
        medium.mkdir()
        # Test the script of this checkout, listed as build.sh lists it.
        shutil.copy(TOOL / "upgrade.sh", package)
        subprocess.run(
            "find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z "
            "| xargs -0 sha256sum > SHA256SUMS",
            shell=True,
            check=True,
            cwd=package,
        )
        archive = self.temp / "installed.tar"
        git("archive", "-o", str(archive), INSTALLED, "control_plane", "lab")
        shutil.unpack_archive(archive, medium, filter="data")
        subprocess.run(
            ["python3", "-I", "lab/review/render.py", "slot"],
            check=True,
            capture_output=True,
            cwd=medium,
        )
        app = "/opt/kliper-lab/control_plane"
        done = subprocess.run(
            [
                *("docker", "-H", "unix:///var/run/docker.sock", "run", "--rm"),
                *("--network", "none", "--tmpfs", "/sys/fs/cgroup"),
                *("-v", f"{package}:/package:ro", "-v", f"{medium}:/medium:ro"),
                *("-v", f"{self.first}:/p1:ro"),
                *("-v", f"{REPO}/control_plane/tests:/tests:ro"),
                *("-e", f"PROBE_V={app}/worker.py"),
                *("-e", f"PROBE_OTHER={app}/app.py"),
                *("-e", "PROBE_PAYLOAD=worker.py"),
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
        self.assertIn("PASS installed modes", results)


if __name__ == "__main__":
    unittest.main()
