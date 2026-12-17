"""Secret file rules. The real systemd form is checked where a transient unit is possible."""

import errno
import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from control_plane import secret_file
from control_plane.secret_file import private_file

TESTS = Path(__file__).resolve().parent
NONE = 0xFFFFFFFF


def acl(*entries):
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


def granted(uid):
    return [(1, 4, NONE), (2, 4, uid), (4, 0, NONE), (16, 4, NONE), (32, 0, NONE)]


class OwnerOnlyTests(unittest.TestCase):
    def test_owner_only_file_and_refusals(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "secret"
            path.write_text("value\n")
            path.chmod(0o600)
            self.assertEqual(private_file(str(path)), "value")
            path.chmod(0o640)
            with self.assertRaises(ValueError):
                private_file(str(path))
            path.chmod(0o600)
            link = Path(temp) / "link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                private_file(str(link))


class ServiceCredentialTests(unittest.TestCase):
    """Each condition of the root-owned systemd form is required on its own."""

    def check(self, raw=None, error=None, readonly=True, **changes):
        uid = 24101
        info = dict(st_uid=0, st_nlink=1, st_mode=0o100440) | changes
        directory = changes.get("directory", "/run/credentials/unit.service")
        path = info.pop("path", directory + "/database")
        info.pop("directory", None)
        getxattr = mock.Mock(
            return_value=acl(*granted(uid)) if raw is None else raw, side_effect=error
        )
        flags = os.ST_RDONLY if readonly else 0
        with (
            mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}),
            mock.patch.object(secret_file.os, "getuid", return_value=uid),
            mock.patch.object(secret_file.os, "getxattr", getxattr),
            mock.patch.object(
                secret_file.os,
                "fstatvfs",
                return_value=SimpleNamespace(f_flag=flags),
            ),
        ):
            return secret_file._service_credential(path, 3, SimpleNamespace(**info))

    def test_exact_form_is_accepted(self):
        self.assertTrue(self.check())

    def test_every_deviation_is_refused(self):
        other_user = acl(*granted(24102))
        extra_user = acl(*granted(24101), (2, 4, 24102))
        group_reads = acl(*[(t, 4 if t == 4 else p, i) for t, p, i in granted(24101)])
        world_reads = acl(*[(t, 4 if t == 32 else p, i) for t, p, i in granted(24101)])
        for name, case in {
            "not root owned": dict(st_uid=1000),
            "hard linked": dict(st_nlink=2),
            "world readable": dict(st_mode=0o100444),
            "writable": dict(st_mode=0o100640),
            "writable mount": dict(readonly=False),
            "outside the directory": dict(path="/etc/kliper-lab/api.dsn"),
            "foreign directory": dict(directory="/tmp/credentials"),
            "other service": dict(raw=other_user),
            "second user": dict(raw=extra_user),
            "group reads": dict(raw=group_reads),
            "others read": dict(raw=world_reads),
            "truncated": dict(raw=b"\x02\x00\x00"),
            "no acl": dict(error=OSError(errno.ENODATA, "none")),
        }.items():
            with self.subTest(name):
                self.assertFalse(self.check(**case))

    def test_unexpected_attribute_errors_propagate(self):
        with self.assertRaises(OSError):
            self.check(error=OSError(errno.EIO, "io"))


@unittest.skipUnless(
    os.environ.get("KLIPER_TEST_SYSTEMD") == "sudo" and shutil.which("systemd-run"),
    "needs sudo and a running systemd",
)
class SystemdCredentialTests(unittest.TestCase):
    def test_real_load_credential(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            work.chmod(0o755)
            shutil.copy(secret_file.__file__, work / "secret_file.py")
            shutil.copy(TESTS / "credential_probe.py", work)
            (work / "source").write_text("probe-value\n")
            (work / "source").chmod(0o600)
            refused = []
            for mode in (0o440, 0o444):
                other = work / f"root-{mode:o}"
                other.write_text("probe-value\n")
                subprocess.run(["sudo", "-n", "chown", "0:0", other], check=True)
                subprocess.run(["sudo", "-n", "chmod", f"{mode:o}", other], check=True)
                refused.append(str(other))
            done = subprocess.run(
                [
                    *("sudo", "-n", "systemd-run", "--quiet", "--wait", "--pipe"),
                    "--collect",
                    *("-p", "User=nobody", "-p", "PrivateTmp=no"),
                    *("-p", f"LoadCredential=probe:{work / 'source'}"),
                    *("/usr/bin/python3", "-I", str(work / "credential_probe.py")),
                    *refused,
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
