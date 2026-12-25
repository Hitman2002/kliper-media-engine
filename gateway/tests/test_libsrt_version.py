"""The libsrt that every Gateway artifact really loads is the pinned, patched release.

Checks the BUILT binaries, not package metadata: a probe linked against libsrt asks the loaded
library for its version and its file, and the file's SHA-256 is compared with the build record.
Pin: gateway/libsrt/pin.env (libsrt 1.5.7 closes GHSA-m96h-3rc9-xx6h, CVE-2026-55868, CVE-2026-55869).
Environment: KLIPER_TEST_GATEWAY_IMAGE (release or hooks image), KLIPER_TEST_PEER_IMAGE,
KLIPER_TEST_FFMPEG_IMAGE (the test SRT sender, GATEWAY-SEC-1.1), KLIPER_TEST_SANITIZER_IMAGE (optional; skipped when unset).
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GATEWAY_IMAGE = os.environ.get("KLIPER_TEST_GATEWAY_IMAGE", "kliper-gateway:phase1a1-test")
PEER_IMAGE = os.environ.get("KLIPER_TEST_PEER_IMAGE", "kliper-srt-peer:phase1a1-test")
SANITIZER_IMAGE = os.environ.get("KLIPER_TEST_SANITIZER_IMAGE")
FFMPEG_IMAGE = os.environ.get("KLIPER_TEST_FFMPEG_IMAGE", "kliper-ffmpeg-srt:phase1a1-test")
MINIMUM = (1, 5, 7)  # first release that closes all three published advisories


def run(cmd, **kwargs):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=120, **kwargs)


def pin():
    values = dict(line.split("=", 1) for line in (ROOT / "libsrt/pin.env").read_text().splitlines()
                  if line and not line.startswith("#"))
    return values


def parse(version):
    return tuple(int(part) for part in version.split("."))


class LibsrtVersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pin = pin()
        cls.tmp = tempfile.TemporaryDirectory()
        os.chmod(cls.tmp.name, 0o755)
        created = run(["docker", "create", "--entrypoint", "/srtver", PEER_IMAGE])
        assert created.returncode == 0, created.stderr
        cid = created.stdout.strip()
        try:
            copied = run(["docker", "cp", f"{cid}:/srtver", f"{cls.tmp.name}/srtver"])
            assert copied.returncode == 0, copied.stderr
        finally:
            run(["docker", "rm", "-f", cid])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_pin_is_at_least_the_first_patched_release(self):
        self.assertGreaterEqual(parse(self.pin["LIBSRT_VERSION"]), MINIMUM)
        self.assertRegex(self.pin["LIBSRT_COMMIT"], r"^[0-9a-f]{40}$")
        self.assertRegex(self.pin["LIBSRT_TREE"], r"^[0-9a-f]{40}$")
        self.assertRegex(self.pin["LIBSRT_MANIFEST_SHA256"], r"^[0-9a-f]{64}$")

    def probe(self, image):
        result = run(["docker", "run", "--rm", "-v", f"{self.tmp.name}:/probe:ro",
                      "--entrypoint", "/probe/srtver", image])
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_the_gateway_image_loads_the_patched_library_it_was_built_with(self):
        loaded = self.probe(GATEWAY_IMAGE)
        self.assertEqual(loaded["version"], self.pin["LIBSRT_VERSION"], loaded)
        self.assertGreaterEqual(parse(loaded["version"]), MINIMUM)
        self.assertEqual(loaded["library"], f"/usr/local/lib/libsrt.so.{'.'.join(loaded['version'].split('.')[:2])}", loaded)
        record = dict(line.split("=", 1) for line in run(
            ["docker", "run", "--rm", "--entrypoint", "cat", GATEWAY_IMAGE,
             "/usr/local/share/kliper/libsrt-build.txt"]).stdout.splitlines())
        for key in ("version", "commit", "tree", "manifest_sha256"):
            expected = self.pin["LIBSRT_" + key.upper()]
            self.assertEqual(record["libsrt_" + key], expected, key)
        sha = run(["docker", "run", "--rm", "--entrypoint", "sha256sum", GATEWAY_IMAGE,
                   f"/usr/local/lib/{record['libsrt_file']}"]).stdout.split()[0]
        self.assertEqual(sha, record["libsrt_sha256"])

    def test_the_gateway_binary_resolves_libsrt_to_that_file_and_no_distribution_copy_exists(self):
        listing = run(["docker", "run", "--rm", "--entrypoint", "/lib/ld-musl-x86_64.so.1",
                       GATEWAY_IMAGE, "--list", "/usr/local/bin/kliper-gateway"]).stdout
        self.assertRegex(listing, r"libsrt\.so\.1\.5 => /usr/local/lib/libsrt\.so\.1\.5 ")
        packages = run(["docker", "run", "--rm", "--entrypoint", "apk", GATEWAY_IMAGE, "info"]).stdout
        self.assertNotRegex(packages, r"(?m)^libsrt")
        found = run(["docker", "run", "--rm", "--entrypoint", "find", GATEWAY_IMAGE,
                     "/", "-xdev", "-name", "libsrt.so*"]).stdout.split()
        self.assertTrue(found and all(path.startswith("/usr/local/lib/") for path in found), found)

    def test_the_gateway_image_declares_the_version_it_contains(self):
        label = run(["docker", "image", "inspect", GATEWAY_IMAGE, "--format",
                     '{{index .Config.Labels "io.kliper.libsrt-version"}}']).stdout.strip()
        self.assertEqual(label, self.pin["LIBSRT_VERSION"])

    def test_the_test_peer_uses_the_same_patched_library(self):
        result = run(["docker", "run", "--rm", "--entrypoint", "/srtver", PEER_IMAGE])
        self.assertEqual(json.loads(result.stdout)["version"], self.pin["LIBSRT_VERSION"])

    def test_the_ffmpeg_sender_loads_the_patched_library_and_has_no_distribution_copy(self):
        loaded = self.probe(FFMPEG_IMAGE)
        self.assertEqual(loaded["version"], self.pin["LIBSRT_VERSION"], loaded)
        self.assertEqual(loaded["library"], "/usr/local/lib/libsrt.so.1.5", loaded)
        record = dict(line.split("=", 1) for line in run(
            ["docker", "run", "--rm", "--entrypoint", "cat", FFMPEG_IMAGE,
             "/usr/local/share/kliper/libsrt-build.txt"]).stdout.splitlines())
        for key in ("version", "commit", "tree", "manifest_sha256"):
            self.assertEqual(record["libsrt_" + key], self.pin["LIBSRT_" + key.upper()], key)
        sha = run(["docker", "run", "--rm", "--entrypoint", "sha256sum", FFMPEG_IMAGE,
                   f"/usr/local/lib/{record['libsrt_file']}"]).stdout.split()[0]
        self.assertEqual(sha, record["libsrt_sha256"])
        packages = run(["docker", "run", "--rm", "--entrypoint", "apk", FFMPEG_IMAGE, "info"]).stdout
        self.assertNotRegex(packages, r"(?m)^libsrt")
        found = run(["docker", "run", "--rm", "--entrypoint", "find", FFMPEG_IMAGE,
                     "/", "-xdev", "-name", "libsrt*"]).stdout.split()
        self.assertTrue(found and all(path.startswith("/usr/local/") for path in found), found)

    def test_the_ffmpeg_libraries_resolve_libsrt_to_that_file_and_ffmpeg_speaks_srt(self):
        listing = run(["docker", "run", "--rm", "--entrypoint", "/bin/sh", FFMPEG_IMAGE, "-c",
                       "for f in /usr/lib/libavformat.so.*; do /lib/ld-musl-x86_64.so.1 --list \"$f\"; done"]).stdout
        self.assertRegex(listing, r"libsrt\.so\.1\.5 => /usr/local/lib/libsrt\.so\.1\.5 ")
        protocols = run(["docker", "run", "--rm", "--entrypoint", "ffmpeg", FFMPEG_IMAGE,
                         "-hide_banner", "-protocols"]).stdout
        self.assertRegex(protocols, r"(?m)^\s+srt$")

    @unittest.skipUnless(SANITIZER_IMAGE, "KLIPER_TEST_SANITIZER_IMAGE not set")
    def test_the_sanitizer_image_links_the_patched_library(self):
        source = ROOT / "tests" / "srtver.c"
        script = "gcc -o /tmp/srtver /probe/srtver.c -lsrt && /tmp/srtver"
        result = run(["docker", "run", "--rm", "--entrypoint", "/bin/sh", "--user", "20051:20051",
                      "-v", f"{source.parent}:/probe:ro", SANITIZER_IMAGE, "-c", script])
        self.assertEqual(result.returncode, 0, result.stderr)
        loaded = json.loads(result.stdout)
        self.assertEqual(loaded["version"], self.pin["LIBSRT_VERSION"], loaded)
        self.assertTrue(loaded["library"].startswith("/usr/local/lib/"), loaded)
        listing = run(["docker", "run", "--rm", "--entrypoint", "/bin/sh", SANITIZER_IMAGE, "-c",
                       "ldd /usr/local/bin/kliper-gateway; dpkg -l | grep -i libsrt || echo NO_DISTRO_LIBSRT"]).stdout
        self.assertRegex(listing, r"libsrt\.so\.1\.5 => /usr/local/lib/libsrt\.so\.1\.5")
        self.assertIn("NO_DISTRO_LIBSRT", listing)


if __name__ == "__main__":
    unittest.main()
