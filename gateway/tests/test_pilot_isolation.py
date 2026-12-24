"""Pilot-only Compose operations must not touch simulated staging resources."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
import uuid

import test_gateway as gw

FFMPEG_IMAGE = os.environ.get("KLIPER_TEST_FFMPEG_IMAGE", "kliper-ffmpeg-srt:phase1a1-test")  # libsrt 1.5.7
ALPINE = "alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"
REGISTRY = "registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
PILOT = "kliper-engine-gateway-pilot"
STAGING = "kliper-engine-staging"
CTL = Path(__file__).resolve().parents[1] / "kliper-pilot-ctl.sh"


def docker(*args, timeout=40):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise AssertionError(f"docker {args[:3]} failed: {result.stderr[-500:]}")
    return result.stdout.strip()


def setUpModule():
    gw.setUpModule()


class PilotIsolation(unittest.TestCase):
    def test_pilot_operations_preserve_staging_fixture(self):
        engine = docker("info", "--format", "{{.Name}}")
        if not os.environ.get("GITHUB_ACTIONS") and engine != "docker-desktop":
            self.fail("isolation test requires local Docker Desktop or GitHub runner")
        self.assertFalse(docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={STAGING}"),
                         "refusing to overlap an existing local staging project")
        self.assertFalse(docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PILOT}"),
                         "refusing to overlap an existing pilot project")
        suffix = uuid.uuid4().hex[:10]
        media = f"kliper-fixture-media-{suffix}"
        db = f"kliper-fixture-db-{suffix}"
        volume = f"kliper-fixture-db-{suffix}"
        root = tempfile.TemporaryDirectory()
        path = Path(root.name)
        (path / "config").mkdir(); (path / "output").mkdir(); (path / "secrets").mkdir()
        os.chmod(path, 0o755); os.chmod(path / "output", 0o777)
        (path / "secrets" / "srt-passphrase").write_text("fixture-only-passphrase")
        cfg = {
            "channel_id": "local-isolation", "enabled": True, "mode": "listener",
            "bind_host": "0.0.0.0", "bind_port": 11020,
            "remote_host": None, "remote_port": None,
            "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120,
            "encryption": False, "passphrase_file": None,
            "allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True,
            "reconnect_policy": {"initial_ms": 500, "max_ms": 5000},
            "configuration_revision": 1,
            "test_output_path": "/output/pilot.ts", "max_output_bytes": 1048576,
            "health_path": "/run/kliper/health.json"
        }
        (path / "config" / "channel.json").write_text(json.dumps(cfg))
        port = None
        for candidate in range(11020, 11030):
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as port_socket:
                try:
                    port_socket.bind(("127.0.0.1", candidate))
                except OSError:
                    continue
                port = candidate
                break
        self.assertIsNotNone(port, "no free pilot UDP fixture port")
        tag = os.environ.get("KLIPER_TEST_GATEWAY_IMAGE", "kliper-gateway:phase1a1-test")
        digests = json.loads(docker("image", "inspect", "--format", "{{json .RepoDigests}}", tag))
        repo = "kliper-gateway"
        registry_name = None
        registry_tag = None
        if not any(x.startswith(repo + "@sha256:") for x in digests) or os.environ.get("KLIPER_FORCE_FIXTURE_REGISTRY"):
            with socket.socket() as tcp_socket:
                tcp_socket.bind(("127.0.0.1", 0))
                registry_port = tcp_socket.getsockname()[1]
            registry_name = f"kliper-fixture-registry-{suffix}"
            docker("run", "-d", "--name", registry_name,
                   "-p", f"127.0.0.1:{registry_port}:5000", REGISTRY)
            repo = f"localhost:{registry_port}/kliper-gateway"
            registry_tag = repo + ":fixture"
            docker("tag", tag, registry_tag)
            for _ in range(20):
                pushed = subprocess.run(["docker", "push", registry_tag], capture_output=True, text=True)
                if pushed.returncode == 0:
                    break
                time.sleep(.25)
            self.assertEqual(pushed.returncode, 0, pushed.stderr[-500:])
            digests = json.loads(docker("image", "inspect", "--format", "{{json .RepoDigests}}", registry_tag))
        image = next(x for x in digests if x.startswith(repo + "@sha256:"))
        (path / "approved-image.txt").write_text(image + "\nlocal-test\n")
        # The pilot wrapper pins its own socket and rejects any DOCKER_HOST.
        inherited = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        env = dict(inherited, KLIPER_GATEWAY_PILOT_ROOT=str(path),
                   KLIPER_PILOT_FIXTURE="1",
                   KLIPER_PILOT_FIXTURE_REPO=repo,
                   KLIPER_PILOT_HOST_PORT=str(port))

        def pilot(action):
            result = subprocess.run(["sh", str(CTL), action], env=env,
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, f"pilot {action}: {result.stdout[-400:]} {result.stderr[-400:]}")

        def reject(action, changed_env):
            result = subprocess.run(["sh", str(CTL), action], env=dict(env, **changed_env),
                                    capture_output=True, text=True, timeout=12)
            self.assertEqual(result.returncode, 2, result.stderr[-400:])

        def snapshot():
            details = json.loads(docker("inspect", media, db))
            return {c["Name"]: (c["Id"], c["State"]["StartedAt"], c["RestartCount"])
                    for c in details}

        try:
            reject("up", {"DOCKER_HOST": "tcp://127.0.0.1:2375"})
            reject("up", {"DOCKER_CONTEXT": "unexpected"})
            reject("up", {"KLIPER_PILOT_HOST_PORT": "18888"})
            link = path.parent / (path.name + "-alias")
            link.symlink_to(path, target_is_directory=True)
            try:
                reject("up", {"KLIPER_GATEWAY_PILOT_ROOT": str(link)})
            finally:
                link.unlink()
            (path / "approved-image.txt").write_text("alpine:3.20.3\nlocal-test\n")
            reject("up", {})
            (path / "approved-image.txt").write_text(repo + "@sha256:" + "0" * 64 + "\nlocal-test\n")
            reject("up", {})
            hooks_tag = os.environ.get("KLIPER_TEST_HOOK_IMAGE", "kliper-gateway:output-hooks-test")
            hook_info = subprocess.run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", hooks_tag],
                                       capture_output=True, text=True)
            if hook_info.returncode == 0 and repo == "kliper-gateway":
                hook_digest = next(x for x in json.loads(hook_info.stdout)
                                   if x.startswith("kliper-gateway@sha256:"))
                (path / "approved-image.txt").write_text(hook_digest + "\nlocal-test\n")
                reject("up", {})
            (path / "approved-image.txt").write_text(image + "\nlocal-test\n")
            docker("volume", "create", volume)
            docker("run", "--rm", "-v", f"{volume}:/data", "--entrypoint", "sh",
                   ALPINE, "-c", "printf retained > /data/marker")
            for name, mounts in ((media, []), (db, ["-v", f"{volume}:/data"])):
                docker("run", "-d", "--name", name, "--label",
                       f"com.docker.compose.project={STAGING}", *mounts,
                       ALPINE, "sleep", "600")
            before = snapshot()
            for action in ("up", "stop", "start", "restart", "recreate", "down", "up", "rollback"):
                before_pilot = docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PILOT}")
                pilot(action)
                self.assertEqual(snapshot(), before, action)
                self.assertEqual(docker("run", "--rm", "-v", f"{volume}:/data:ro",
                                        "--entrypoint", "cat", ALPINE, "/data/marker"), "retained")
                pilot_containers = docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PILOT}")
                running = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={PILOT}")
                if action in ("up", "start", "restart", "recreate"):
                    self.assertEqual(len(running.splitlines()), 1, action)
                elif action == "stop":
                    self.assertEqual(running, "", action)
                    self.assertEqual(len(pilot_containers.splitlines()), 1, action)
                else:
                    self.assertEqual(pilot_containers, "", action)
                if action == "recreate":
                    self.assertNotEqual(pilot_containers, before_pilot)
            print("ISOLATION_EVIDENCE: 8 pilot operations preserved staging fixture IDs, StartedAt, RestartCount, persistent data")
            cfg["encryption"] = True
            cfg["passphrase_file"] = "/run/secrets/srt-passphrase"
            (path / "config" / "channel.json").write_text(json.dumps(cfg))
            pilot("up")
            url = "srt://gateway-pilot:11020?mode=caller&latency=120000&passphrase=fixture-only-passphrase&pbkeylen=16"
            sender = subprocess.run(["docker", "run", "--rm", "--network", f"{PILOT}_pilot",
                                     "--entrypoint", "ffmpeg",
                                     FFMPEG_IMAGE,
                                     "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi", "-i",
                                     "testsrc2=size=160x120:rate=10", "-f", "lavfi", "-i", "sine=frequency=440",
                                     "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                                     "-f", "mpegts", url], capture_output=True, text=True, timeout=18)
            self.assertEqual(sender.returncode, 0, sender.stderr[-500:])
            for _ in range(40):
                if (path / "output" / "pilot.ts").exists() and (path / "output" / "pilot.ts").stat().st_size > 10000:
                    break
                time.sleep(.1)
            self.assertGreater((path / "output" / "pilot.ts").stat().st_size, 10000)
            pilot("down")
        finally:
            subprocess.run(["sh", str(CTL), "down"], env=env, capture_output=True, timeout=30)
            subprocess.run(["docker", "rm", "-f", media, db], capture_output=True, timeout=30)
            subprocess.run(["docker", "volume", "rm", volume], capture_output=True, timeout=30)
            if registry_name:
                subprocess.run(["docker", "rm", "-f", registry_name], capture_output=True, timeout=30)
            if registry_tag:
                subprocess.run(["docker", "image", "rm", registry_tag], capture_output=True, timeout=30)
            root.cleanup()


if __name__ == "__main__":
    unittest.main()
