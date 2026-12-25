"""L-2: stopping the real gateway binary under real systemd with the reviewed KillMode.

The binary and its musl libraries (libsrt is built into /usr/local/lib since GATEWAY-SEC-1) are copied out of the test image and run by their own
loader in one throwaway unit. SRT stays on loopback. No lab unit, marker or lifecycle is
involved. Set KLIPER_TEST_SYSTEMD to "sudo" (CI) or "user" (a developer's user manager).
"""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid


from test_gateway import FFMPEG_IMAGE, IMAGE, MEDIA_IMAGE

MODE = os.environ.get("KLIPER_TEST_SYSTEMD")
UNIT_FILE = Path(__file__).resolve().parents[2] / "lab/review/kliper-gw@.service"
INGEST, PUBLISH = 28020, 28890
SYSTEMCTL = {"sudo": ["sudo", "-n", "systemctl"], "user": ["systemctl", "--user"]}
SYSTEMD_RUN = {"sudo": ["sudo", "-n", "systemd-run"], "user": ["systemd-run", "--user"]}


def setUpModule():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev"))
    import local_docker
    local_docker.require_test_host()


def reviewed(key):
    return re.search(rf"^{key}=(\S+)$", UNIT_FILE.read_text(), re.M)[1]


def children(pid):
    return [int(c) for c in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]


@unittest.skipUnless(MODE in SYSTEMCTL, "needs a running systemd, set KLIPER_TEST_SYSTEMD")
class SystemdStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.work.chmod(0o755)
        cid = subprocess.check_output(["docker", "create", IMAGE], text=True).strip()
        try:
            archive = cls.work / "image.tar"
            subprocess.run(["docker", "export", "-o", str(archive), cid], check=True, timeout=120)
            (cls.work / "rootfs").mkdir()
            subprocess.run(["tar", "-xf", str(archive), "-C", str(cls.work / "rootfs"),
                            "lib", "usr/lib", "usr/local/lib",
                            "usr/local/bin/kliper-gateway"], check=True)
        finally:
            subprocess.run(["docker", "rm", cid], stdout=subprocess.DEVNULL, check=True)
        receiver = f"kliper-l2-{uuid.uuid4().hex[:8]}"
        subprocess.run(
            ["docker", "run", "-d", "--name", receiver, "-p", f"127.0.0.1:{PUBLISH}:8890/udp",
             "-e", "MTX_PATHS_CH01_SOURCE=publisher", MEDIA_IMAGE],
            stdout=subprocess.DEVNULL, check=True, timeout=60)
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "-f", receiver],
                            stdout=subprocess.DEVNULL)

    def start(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.work))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "publish").write_text("probepassword01")
        lab = json.loads((UNIT_FILE.parent / "gateway-01.json").read_text())
        lab.update(bind_port=INGEST, health_path=str(self.dir / "health.json"),
                   test_output_path=str(self.dir / "unused.ts"))
        lab["media_sink"].update(host="127.0.0.1", port=PUBLISH,
                                 password_file=str(self.dir / "publish"))
        (self.dir / "channel.json").write_text(json.dumps(lab))
        root = self.work / "rootfs"
        self.unit = f"kliper-l2-{uuid.uuid4().hex[:8]}"
        properties = ["Type=exec", f"KillMode={reviewed('KillMode')}",
                      f"TimeoutStopSec={reviewed('TimeoutStopSec')}"]
        subprocess.run(
            [*SYSTEMD_RUN[MODE], "--quiet", f"--unit={self.unit}", "--remain-after-exit",
             *(x for p in properties for x in ("-p", p)),
             *([f"--uid={os.getuid()}"] if MODE == "sudo" else []),
             str(next(root.glob("lib/ld-musl-*"))), "--library-path",
             f"{root}/lib:{root}/usr/lib:{root}/usr/local/lib", str(root / "usr/local/bin/kliper-gateway"),
             "--config", str(self.dir / "channel.json")], check=True, timeout=30)
        self.addCleanup(self.ctl, "reset-failed", self.unit)
        self.addCleanup(self.ctl, "stop", self.unit)
        self.wait(lambda h: h["state"] == "Listening" and h["sinks"]["media"]["connected"])
        self.pid = int(self.show("MainPID"))
        (self.writer,) = children(self.pid)

    def ctl(self, *args):
        return subprocess.run([*SYSTEMCTL[MODE], *args], capture_output=True, text=True,
                              timeout=30).stdout.strip()

    def show(self, key):
        return self.ctl("show", self.unit, "--value", "-p", key)

    def health(self):
        return json.loads((self.dir / "health.json").read_text())

    def wait(self, ready, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                if ready(self.health()):
                    return
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.1)
        self.fail("gateway did not reach the expected state")

    def stop(self):
        """Stop as the broker does and return the main exit status and the last telemetry."""
        # --remain-after-exit keeps the status of a clean exit readable.
        self.ctl("stop", self.unit)
        end = time.monotonic() + 15
        while time.monotonic() < end and Path(f"/proc/{self.pid}").exists():
            time.sleep(0.1)
        for pid in (self.pid, self.writer):
            self.assertFalse(Path(f"/proc/{pid}").exists(), "process left behind")
        status = int(re.search(r"status=(\d+)", self.log())[1]) if "status=" in self.log() else 0
        return status, self.health()["sinks"]["media"]

    def log(self):
        journal = {"sudo": ["sudo", "-n", "journalctl"], "user": ["journalctl", "--user"]}[MODE]
        return subprocess.run([*journal, "-u", self.unit, "--no-pager", "-o", "cat"],
                              capture_output=True, text=True, timeout=30).stdout

    def assert_clean(self, status, media):
        self.assertEqual(
            (status, media["writer_failed"], media["errors"], media["dropped_bytes"],
             media["transport"]["incomplete_closes"]), (0, False, 0, 0, 0))

    def test_stop_without_input(self):
        self.start()
        self.assert_clean(*self.stop())

    def test_stop_during_transfer(self):
        self.start()
        source = subprocess.Popen(
            ["docker", "run", "--rm", "--name", self.unit + "-src", "--network", "host",
             "--entrypoint", "ffmpeg", FFMPEG_IMAGE, "-nostdin", "-loglevel", "error", "-re",
             "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-c:v", "mpeg2video",
             "-f", "mpegts", f"srt://127.0.0.1:{INGEST}?mode=caller"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(source.wait, 30)
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", self.unit + "-src"],
                        capture_output=True)
        self.wait(lambda h: h["sinks"]["media"]["sent_bytes"] > 100000)
        self.assert_clean(*self.stop())

    def test_unexpected_writer_exit_stays_an_error(self):
        self.start()
        os.kill(self.writer, signal.SIGTERM)
        self.wait(lambda h: h["sinks"]["media"]["writer_failed"])
        status, media = self.stop()
        self.assertEqual((status, media["writer_failed"]), (3, True))

    def test_stalled_writer_is_killed_and_reported(self):
        self.start()
        os.kill(self.writer, signal.SIGSTOP)
        began = time.monotonic()
        status, media = self.stop()
        self.assertEqual((status, media["writer_failed"]), (3, True))
        # The gateway escalates itself, well inside the unit's stop timeout.
        self.assertLess(time.monotonic() - began, int(reviewed("TimeoutStopSec")))


if __name__ == "__main__":
    unittest.main()
