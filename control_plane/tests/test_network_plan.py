"""The lab network plan, applied by the real ip and nft in a throwaway namespace.

Nothing here touches the machine network. KLIPER_TEST_NETNS names the command that creates the
namespaces: "user" for an unprivileged user namespace, "sudo" where those are not permitted.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

TESTS = Path(__file__).resolve().parent
LAB = TESTS.parents[1] / "lab" / "review"
MODE = os.environ.get("KLIPER_TEST_NETNS")
UNSHARE = {
    "user": ["unshare", "--map-root-user", "--mount", "--net"],
    "sudo": ["sudo", "-n", "unshare", "--mount", "--net"],
}


class NftFileCoverageTests(unittest.TestCase):
    def test_every_rule_file_is_applied_by_the_plan(self):
        """A new rule file must not stay outside the real nft check below."""
        root = TESTS.parents[1]
        tracked = sorted(
            str(path.relative_to(root))
            for pattern in ("*.nft", "*.nft.in")
            for path in (root / "lab").rglob(pattern)
        )
        self.assertEqual(
            tracked,
            [
                "lab/review/caller/gateway.nft.in",
                "lab/review/gateway.nft.in",
                "lab/review/mtx.nft",
                "lab/review/reader.nft",
            ],
        )


@unittest.skipUnless(
    MODE in UNSHARE and shutil.which("nft"), "needs nft and KLIPER_TEST_NETNS"
)
class NetworkPlanTests(unittest.TestCase):
    def test_plan_applies_and_enforces_policy(self):
        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch"],
                cwd=temp,
                check=True,
            )
            work = Path(temp) / "scratch"
            probe = Path(temp) / "probe"
            probe.mkdir()
            shutil.copy(LAB / "network-plan.sh", probe)
            shutil.copy(TESTS / "network_probe.sh", probe)
            shutil.copy(TESTS / "network_probe.py", probe)
            done = subprocess.run(
                [
                    *UNSHARE[MODE],
                    "sh",
                    str(probe / "network_probe.sh"),
                    "/usr/bin/python3",
                    str(probe),
                ],
                cwd=work,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
