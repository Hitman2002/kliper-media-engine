"""Isolated Linux/WSL integration tests on a temporary Docker bridge network."""
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

try:
    import ci_diagnostics
except ImportError:  # run as a package rather than from the tests directory
    from . import ci_diagnostics

IMAGE = os.environ.get("KLIPER_TEST_GATEWAY_IMAGE", "kliper-gateway:phase1a1-test")
PEER_IMAGE = os.environ.get("KLIPER_TEST_PEER_IMAGE", "kliper-srt-peer:phase1a1-test")
# MediaMTX only (its SRT is the Go gosrt, not libsrt). Every FFmpeg/ffprobe role below uses FFMPEG_IMAGE: the
# former bluenviron/mediamtx:*-ffmpeg image carried the vulnerable libsrt 1.5.3-r1 (GATEWAY-SEC-1.1).
MEDIA_IMAGE = "bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
FFMPEG_IMAGE = os.environ.get("KLIPER_TEST_FFMPEG_IMAGE", "kliper-ffmpeg-srt:phase1a1-test")
PORT = int(os.environ.get("KLIPER_TEST_PORT", "11020"))
ALPINE_IMAGE = "alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"


def run(cmd, timeout=15):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=timeout)


def ffmpeg_sender_cmd(port, network, streamid=None, passphrase=None, seconds=2, *, host="gateway"):
    url = f"srt://{host}:{port}?mode=caller&latency=120000"
    if streamid is not None:
        url += f"&streamid={streamid}"
    if passphrase:
        url += f"&passphrase={passphrase}&pbkeylen=16"
    return ["docker", "run", "--rm", "--network", network, "--entrypoint", "ffmpeg",
            FFMPEG_IMAGE, "-hide_banner", "-loglevel", "error", "-re",
                "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                "-f", "mpegts", url]


def ffmpeg_sender(port, network, streamid=None, passphrase=None, seconds=2, *, host="gateway"):
    return run(ffmpeg_sender_cmd(port, network, streamid, passphrase, seconds, host=host), timeout=seconds + 12)


def broadcast_sender_cmd(port, network, seconds=8, mbps=8):
    target = mbps * 1000000
    return ["docker", "run", "--rm", "--network", network, "--entrypoint", "ffmpeg",
            FFMPEG_IMAGE, "-hide_banner", "-loglevel", "error", "-re",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=50",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
            "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast",
            "-b:v", str(target), "-minrate", str(target), "-maxrate", str(target),
            "-bufsize", str(target), "-c:a", "aac", "-b:a", "128k",
            "-f", "mpegts", "-muxrate", str(target + 1000000),
            f"srt://gateway:{port}?mode=caller&latency=120000"]


def race_ipv4(info, cid, name, network, network_id):
    """Accept only the live test container's endpoint on the bridge we created."""
    state = info["State"]
    if (info["Id"] != cid or info["Name"] != "/" + name or
            state["Running"] is not True or state["Status"] != "running"):
        raise ValueError("unexpected or inactive gateway")
    endpoint = info["NetworkSettings"]["Networks"].get(network)
    if not endpoint or not network_id or endpoint["NetworkID"] != network_id:
        raise ValueError("gateway is not on the test bridge")
    value = endpoint.get("IPAddress")
    if not isinstance(value, str):
        raise ValueError("missing bridge IPv4")
    address = ipaddress.IPv4Address(value)
    if (address.is_unspecified or address.is_loopback or address.is_link_local or
            address.is_multicast or address.is_reserved):
        raise ValueError("invalid bridge address")
    return str(address)


def setUpModule():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev"))
    import local_docker
    local_docker.require_test_host()


class RaceAddressTest(unittest.TestCase):
    def test_inspect_identity_and_address(self):
        endpoint = {"NetworkID": "bridge-id", "IPAddress": "192.0.2.3"}
        networks = {"test": endpoint, "other": {"IPAddress": "192.0.2.4"}}
        state = {"Running": True, "Status": "running"}
        info = {"Id": "cid", "Name": "/gw", "State": state,
                "NetworkSettings": {"Networks": networks}}

        def resolve():
            return race_ipv4(info, "cid", "gw", "test", "bridge-id")

        self.assertEqual(resolve(), endpoint["IPAddress"])
        self.assertIn("srt://192.0.2.3:", ffmpeg_sender_cmd(PORT, "test", host=resolve())[-1])
        self.assertIn("srt://gateway:", ffmpeg_sender_cmd(PORT, "test")[-1])
        for obj, key, value in (
                (info, "Id", "other"), (info, "Name", "/other"),
                (state, "Running", False), (state, "Status", "paused"),
                (endpoint, "NetworkID", "replaced"), (networks, "test", None)):
            with self.subTest(key=key):
                old, obj[key] = obj[key], value
                with self.assertRaises(ValueError):
                    resolve()
                obj[key] = old
        del endpoint["IPAddress"]
        with self.assertRaises(ValueError):
            resolve()
        for value in ("", "gateway", "::1", "0.0.0.0", "127.0.0.1", "300.1.1.1", 123):
            with self.subTest(address=value), self.assertRaises(ValueError):
                endpoint["IPAddress"] = value
                resolve()


class GatewayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        os.chmod(self.path, 0o777)  # Ephemeral CI output mount for uid 20051.
        self.port = PORT
        self.network = "kliper-gateway-test-" + uuid.uuid4().hex[:12]
        self.container_name = self.network + "-gateway"
        created = run(["docker", "network", "create", "--internal", self.network])
        self.assertEqual(created.returncode, 0, created.stderr)
        self.network_id = created.stdout.strip()
        self.proc = None
        self.config = {
            "channel_id": "ci-pilot", "enabled": True, "mode": "listener",
            "bind_host": "0.0.0.0", "bind_port": self.port,
            "remote_host": None, "remote_port": None,
            "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120,
            "encryption": False, "passphrase_file": None,
            "allowed_cidrs": ["0.0.0.0/0"],
            "allow_public_cidr": True,
            "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
            "configuration_revision": 1,
            "test_output_path": "/output/pilot.ts",
            "max_output_bytes": 33554432,
            "health_path": "/output/health.json"
        }

    def tearDown(self):
        self.stop_gateway()
        run(["docker", "rm", "-f", self.container_name])
        run(["docker", "network", "rm", self.network])
        self.tmp.cleanup()

    def stop_gateway(self):
        if self.proc is None:
            return "", ""
        if self.proc.poll() is None:
            run(["docker", "stop", "-t", "2", self.container_name], timeout=8)
        try:
            out, err = self.proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            out, err = self.proc.communicate(timeout=5)
        self.proc = None
        return out, err

    def start_race_gateway(self):
        """Capture the Docker ID outside the writable gateway mount before inspection."""
        with tempfile.TemporaryDirectory() as private:
            cidfile = Path(private) / "gateway.cid"
            self.start_gateway(cidfile=cidfile)
            cid = cidfile.read_text().strip()
        self.assertRegex(cid, r"^[0-9a-f]{64}$")
        result = run(["docker", "inspect", "--type", "container", cid])
        self.assertEqual(result.returncode, 0, result.stderr)
        info, = json.loads(result.stdout)
        return race_ipv4(info, cid, self.container_name, self.network, self.network_id)

    def start_gateway(self, *, cidfile=None):
        (self.path / "config.json").write_text(json.dumps(self.config))
        self.proc = subprocess.Popen([
            "docker", "run", "--rm", *(["--cidfile", str(cidfile)] if cidfile else []),
            "--name", self.container_name, "--network", self.network, "--network-alias", "gateway", "--no-healthcheck", "--read-only",
            "--cap-drop", "ALL", "--memory", "256m", "--memory-swap", "256m",
            "--cpus", "0.5", "-v", f"{self.path}:/output",
            "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
            IMAGE, "--config", "/config/channel.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(50):
            health = self.path / "health.json"
            if health.exists():
                try:
                    state = json.loads(health.read_text())["state"]
                except (json.JSONDecodeError, KeyError):
                    state = ""
                if state in ("Listening", "Connected", "Reconnecting"):
                    return
            if self.proc.poll() is not None:
                break
            time.sleep(.1)
        out, err = self.stop_gateway()
        self.fail("gateway did not become ready: " + out[-1000:] + err[-1000:])

    def health(self):
        return json.loads((self.path / "health.json").read_text())

    def read_output(self):
        result = subprocess.run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro",
                                 "--entrypoint", "cat", ALPINE_IMAGE, "/probe/pilot.ts"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result.stdout

    def wait_state(self, expected, attempts=100):
        """Bounded wait for the published state: 100 x 0.1 s = 10 s, the budget that
        `test_acceptance.py` and `test_writer_lock.py` already allow for "source did not end".

        health.json is written by the gateway after it has already logged a transition, so a read
        taken right after the sender has gone can still show the previous state. A gateway that
        really stays in another state still fails here, with the state it was stuck in.
        """
        state = None
        for _ in range(attempts):
            state = self.health()["state"]
            if state == expected:
                return
            time.sleep(.1)
        self.assertEqual(state, expected, f"gateway still reports {state!r} after {attempts * .1:.1f} s")

    def wait_rejected(self):
        for _ in range(30):
            if self.health()["rejected"]:
                return
            time.sleep(.1)
        self.fail("rejection was not published in health")

    def wait_file_stopped(self, reason, path=None):
        # The writer exit is noticed within 500 ms and health is written at most every 250 ms.
        path = path or self.path / "health.json"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            health = json.loads(path.read_text())
            if health["sinks"]["file"]["stop_reason"] == reason:
                return health
            time.sleep(.1)
        self.fail(f"file sink did not report {reason}: {health}")

    def assert_received(self):
        for _ in range(40):
            if ((self.path / "pilot.ts").exists() and
                    (self.path / "pilot.ts").stat().st_size > 10000 and
                    (self.path / "health.json").exists() and
                    self.health()["received_bytes"] > 10000):
                break
            time.sleep(.1)
        self.assertGreater((self.path / "pilot.ts").stat().st_size, 10000)
        self.assertGreater(self.health()["received_bytes"], 10000)
        self.assertGreater(self.health()["last_packet_epoch"], 0)
        probe = run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro",
                     "--entrypoint", "ffprobe", FFMPEG_IMAGE, "-v", "error",
                     "-show_entries", "stream=codec_type", "-of", "json", "/probe/pilot.ts"])
        self.assertEqual(probe.returncode, 0, probe.stderr)
        kinds = {s["codec_type"] for s in json.loads(probe.stdout)["streams"]}
        self.assertEqual(kinds, {"video", "audio"})

    def test_listener_id_matrix(self):
        for policy, expected, sent, accept in [
            ("disabled", None, None, True), ("disabled", None, "", True),
            ("disabled", None, "wrong", False),
            ("optional", "pilot-feed", None, True),
            ("optional", "pilot-feed", "", True),
            ("optional", "pilot-feed", "pilot-feed", True),
            ("optional", "pilot-feed", "wrong", False),
            ("required", "pilot-feed", None, False),
            ("required", "pilot-feed", "", False),
            ("required", "pilot-feed", "pilot-feed", True),
            ("required", "pilot-feed", "wrong", False),
        ]:
            with self.subTest(policy=policy, sent=sent, accept=accept):
                self.config["stream_id_policy"] = policy
                self.config["expected_stream_id"] = expected
                self.start_gateway()
                result = ffmpeg_sender(self.port, self.network, sent)
                if accept:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assert_received()
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual((self.path / "pilot.ts").stat().st_size, 0)
                self.stop_gateway()
                for p in (self.path / "pilot.ts", self.path / "health.json"):
                    p.unlink(missing_ok=True)

    def test_cidr_denial(self):
        self.config["allowed_cidrs"] = ["192.0.2.0/24"]
        self.start_gateway()
        self.assertNotEqual(ffmpeg_sender(self.port, self.network).returncode, 0)
        self.wait_rejected()
        self.assertGreaterEqual(self.health()["rejected"], 1)

    def test_bridge_peer_address_matches_allowlist(self):
        peer_name = self.network + "-ip-peer"
        launched = run(["docker", "run", "-d", "--name", peer_name, "--network", self.network,
                        ALPINE_IMAGE, "sleep", "60"])
        self.assertEqual(launched.returncode, 0, launched.stderr)
        try:
            inspected = run(["docker", "inspect", peer_name])
            self.assertEqual(inspected.returncode, 0, inspected.stderr)
            ip = json.loads(inspected.stdout)[0]["NetworkSettings"]["Networks"][self.network]["IPAddress"]
            self.assertNotEqual(ip, "127.0.0.1")
            self.config["allowed_cidrs"] = [ip + "/32"]
            self.config["allow_public_cidr"] = False
            self.start_gateway()
            command = ffmpeg_sender_cmd(self.port, self.network, seconds=1)
            command[command.index(self.network)] = "container:" + peer_name
            sent = run(command, timeout=15)
            self.assertEqual(sent.returncode, 0, sent.stderr)
            self.assert_received()
        finally:
            run(["docker", "rm", "-f", peer_name])

    def test_wrong_passphrase_and_secret_redaction(self):
        secret = "test-secret-12345"
        (self.path / "secret").write_text(secret + "\n")
        self.config.update(encryption=True, passphrase_file="/output/secret")
        self.start_gateway()
        self.assertNotEqual(ffmpeg_sender(self.port, self.network, passphrase="wrong-secret-123").returncode, 0)
        self.assertEqual(ffmpeg_sender(self.port, self.network, passphrase=secret).returncode, 0)
        self.assert_received()
        self.assertNotIn(secret, " ".join(self.proc.args))
        out, err = self.stop_gateway()
        self.assertNotIn(secret, out + err)

    def test_reconnect_port_and_shutdown(self):
        self.start_gateway()
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=1).returncode, 0)
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=1).returncode, 0)
        self.assert_received()
        self.stop_gateway()
        self.assertNotEqual(run(["docker", "run", "--rm", "--network", self.network, IMAGE,
                                 "--check-health", "/absent"]).returncode, 0)
        for p in (self.path / "pilot.ts", self.path / "health.json"):
            p.unlink(missing_ok=True)
        self.start_gateway()

    def test_invalid_config(self):
        variants = [
            {"stream_id_policy": "required"},
            {"latency_ms": 1 << 35},
            {"bind_port": 1 << 35},
            {"max_output_bytes": -1},
            {"enabled": "true"},
            {"channel_id": "nul\u0000hidden"},
            {"allowed_cidrs": ["127.0.0.1/"]},
            {"allowed_cidrs": ["127.0.0.1/32\u0000hidden"]},
            {"stream_id_policy": "required", "expected_stream_id": "x" * 513},
            {"allowed_cidrs": ["10.0.0.1/ 8"]},
            {"allowed_cidrs": ["10.0.0.1/+8"]},
            {"allowed_cidrs": ["10.0.0.1/08"]},
            {"health_path": ""},
            {"unexpected_key": 1},
            {"allow_public_cidr": False},
            {"test_output_delay_ms": 100},
            {"test_accept_delay_ms": 100},
            {"test_accept_option_fault": 1},
        ]
        for changes in variants:
            with self.subTest(changes=changes):
                cfg = dict(self.config, **changes)
                (self.path / "config.json").write_text(json.dumps(cfg))
                result = run(["docker", "run", "--rm", "-v",
                              f"{self.path / 'config.json'}:/config/channel.json:ro", IMAGE,
                              "--config", "/config/channel.json"])
                self.assertEqual(result.returncode, 2, result.stderr)

    def test_output_limit_survives_restart(self):
        output = self.path / "pilot.ts"
        output.write_bytes(b"X" * 20000)
        os.chmod(output, 0o666)
        self.config["max_output_bytes"] = 20000
        for _ in range(2):
            self.start_gateway()
            ffmpeg_sender(self.port, self.network, seconds=1)
            health = self.wait_file_stopped("output_limit")
            self.assertGreater(health["received_bytes"], 0)
            self.assertIsNone(self.proc.poll(), "file limit stopped ingest")
            self.assertEqual(output.stat().st_size, 20000)
            self.stop_gateway()
            (self.path / "health.json").unlink(missing_ok=True)

    def test_output_directory_unavailable(self):
        self.config["test_output_path"] = "/output/missing/pilot.ts"
        (self.path / "config.json").write_text(json.dumps(self.config))
        result = run(["docker", "run", "--rm", "-v", f"{self.path}:/output",
                      "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
                      IMAGE, "--config", "/config/channel.json"])
        self.assertEqual(result.returncode, 3)
        self.assertIn("output unavailable", result.stderr)

    def run_race_peer(self, host, mode, name):
        """One synchronized race peer; returns its (returncode, stdout, stderr)."""
        barrier = self.path / name
        peer = subprocess.Popen([
            "docker", "run", "--rm", "--network", self.network,
            "-v", f"{self.path}:/sync:ro", "--entrypoint", "/race",
            PEER_IMAGE, str(self.port), "A", f"/sync/{barrier.name}", host, mode],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(peer.stdout.readline().strip(), "ready")
            barrier.touch()
            out, err = peer.communicate(timeout=10)
            return peer.returncode, out, err
        finally:
            if peer.poll() is None:
                peer.terminate(); peer.communicate(timeout=5)
            barrier.unlink(missing_ok=True)

    @unittest.skipUnless(os.environ.get("KLIPER_TEST_HOOKS") == "1", "requires test-only image")
    def test_peer_gone_after_accept_keeps_the_listener(self):
        """A client that breaks while the accepted socket is being set up is only a stale accept."""
        self.config["test_accept_delay_ms"] = 800  # the peer (250 ms) is gone before the options are set
        host = self.start_race_gateway()
        code, out, err = self.run_race_peer(host, "linger", "gone-0")
        self.assertEqual(code, 0, f"{out}{err}")
        time.sleep(1.5)  # the delayed accept path has run by now
        self.assertIsNone(self.proc.poll(), "the gateway process exited after a client broke early")
        self.assertEqual(self.health()["state"], "Listening")
        logs = run(["docker", "logs", self.container_name]).stdout
        self.assertIn('"reason":"peer_gone"', logs)
        self.assertNotIn("socket_options_failed", logs)
        # The reservation was released: the next valid client connects and its media arrives.
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=1, host=host).returncode, 0)
        self.assert_received()
        self.wait_state("Listening")

    @unittest.skipUnless(os.environ.get("KLIPER_TEST_HOOKS") == "1", "requires test-only image")
    def test_fatal_option_failure_is_not_reported_as_a_clean_stop(self):
        """An option failure on a live socket is fatal and must say so: Error state, non-zero exit."""
        self.config["test_accept_option_fault"] = 1
        host = self.start_race_gateway()
        self.run_race_peer(host, "linger", "fatal-0")
        try:
            code = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.fail("the gateway kept running after a fatal option failure")
        self.assertEqual(code, 3)
        self.assertEqual(self.health()["state"], "Error")
        out, _ = self.stop_gateway()
        self.assertIn('"reason":"socket_options_failed"', out)

    @unittest.skipUnless(os.environ.get("KLIPER_TEST_HOOKS") == "1", "requires test-only image")
    def test_partial_disk_writes_preserve_media(self):
        self.config["test_write_chunk_bytes"] = 37
        self.start_gateway()
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=2).returncode, 0)
        self.assert_received()

    def test_slow_disk_has_bounded_queue(self):
        self.config["output_queue_bytes"] = 1048576
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=8),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(40):
                if self.health()["state"] == "Connected":
                    break
                time.sleep(.1)
            writer = run(["docker", "exec", self.container_name, "cat", "/proc/1/task/1/children"]).stdout.strip().split()[0]
            run(["docker", "exec", self.container_name, "kill", "-STOP", writer])
            time.sleep(2)
            run(["docker", "exec", self.container_name, "kill", "-CONT", writer])
            out, err = sender.communicate(timeout=15)
            self.assertEqual(sender.returncode, 0, out + err)
            for _ in range(50):
                if self.health()["output_dropped_bytes"]:
                    break
                time.sleep(.1)
            health = self.health()
            self.assertGreater(health["output_dropped_bytes"], 0)
            self.assertGreater(health["output_discontinuities"], 0)
            self.assertLessEqual(health["queue_high_water_bytes"], 1048576)
            self.assertEqual(health["sink_health"], "Degraded")
            self.assertIsNone(self.proc.poll(), "distribution overflow stopped ingest")
        finally:
            if sender.poll() is None:
                sender.terminate(); sender.communicate(timeout=5)

    def test_r4_stalled_required_writer_fails_health(self):
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=12),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        writer = None
        try:
            for _ in range(50):
                if self.health()["received_bytes"] > 10000:
                    break
                time.sleep(.1)
            writer = run(["docker", "exec", self.container_name, "cat",
                          "/proc/1/task/1/children"]).stdout.strip().split()[0]
            run(["docker", "exec", self.container_name, "kill", "-STOP", writer])
            start = time.monotonic()
            stalled = None
            while time.monotonic() - start < 5:
                observed = self.health()
                if observed["sinks"]["file"]["stalled"]:
                    stalled = observed
                    break
                time.sleep(.1)
            self.assertIsNotNone(stalled, "required file writer stall was not detected within 5s")
            self.assertFalse(stalled["overall_ready"])
            checked = run(["docker", "exec", self.container_name, "/usr/local/bin/kliper-gateway",
                           "--check-health", "/output/health.json"])
            self.assertEqual(checked.returncode, 1)
        finally:
            if writer is not None:
                run(["docker", "exec", self.container_name, "kill", "-CONT", writer])
            if sender.poll() is None:
                sender.communicate(timeout=20)

    def test_r5_active_transport_stats_separate_from_sink_drop(self):
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=5),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            stats = None
            for _ in range(60):
                current = self.health()
                transport = current.get("srt_transport", {})
                if transport.get("active") and transport.get("connection_received_packets", 0) > 0:
                    stats = current
                    break
                time.sleep(.1)
            self.assertIsNotNone(stats, "active libsrt statistics were absent")
            transport = stats["srt_transport"]
            self.assertGreater(transport["connection_received_wire_bytes"], 0)
            self.assertGreaterEqual(transport["connection_detected_loss_packets"], 0)
            self.assertGreaterEqual(transport["connection_unrecoverable_drop_packets"], 0)
            self.assertGreaterEqual(transport["connection_retransmitted_packets"], 0)
            self.assertEqual(stats["output_dropped_bytes"], 0)
            self.assertGreaterEqual(transport["connection_duration_ms"], 0)
        finally:
            if sender.poll() is None:
                sender.communicate(timeout=12)

    def test_file_sink_can_be_disabled_without_disabling_ingest(self):
        self.config["file_sink_enabled"] = False
        self.config["file_sink_required"] = False
        self.start_gateway()
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=1).returncode, 0)
        self.assertGreater(self.health()["received_bytes"], 0)
        self.assertEqual(self.health()["sinks"]["file"]["health"], "Disabled")
        self.assertTrue(self.health()["overall_ready"])
        self.assertFalse((self.path / "pilot.ts").exists())

    def test_shutdown_accounts_for_stalled_writer(self):
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=3),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(40):
                if self.health()["state"] == "Connected":
                    break
                time.sleep(.1)
            writer = run(["docker", "exec", self.container_name, "cat", "/proc/1/task/1/children"]).stdout.strip().split()[0]
            run(["docker", "exec", self.container_name, "kill", "-STOP", writer])
            sender.communicate(timeout=12)
            self.assertEqual(sender.returncode, 0)
            stopped = run(["docker", "stop", "-t", "5", self.container_name], timeout=10)
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            out, err = self.proc.communicate(timeout=5)
            self.assertNotEqual(self.proc.returncode, 0, out + err)
            self.proc = None
            health = self.health()
            self.assertEqual(health["state"], "Error")
            self.assertFalse(health["process_alive"])
            self.assertFalse(health["writer_alive"])
            self.assertGreater(health["output_dropped_bytes"], 0)
            self.assertGreater(health["output_discontinuities"], 0)
            self.assertEqual(health["received_bytes"],
                             health["output_written_bytes"] + health["output_dropped_bytes"])
        finally:
            if sender.poll() is None:
                sender.terminate(); sender.communicate(timeout=5)

    def test_200ms_writer_pause_preserves_stream(self):
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=8),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(40):
                if self.health()["state"] == "Connected":
                    break
                time.sleep(.1)
            writer = run(["docker", "exec", self.container_name, "cat", "/proc/1/task/1/children"]).stdout.strip().split()[0]
            run(["docker", "exec", self.container_name, "kill", "-STOP", writer])
            time.sleep(.2)
            run(["docker", "exec", self.container_name, "kill", "-CONT", writer])
            out, err = sender.communicate(timeout=15)
            self.assertEqual(sender.returncode, 0, out + err)
            self.assert_received()
            self.assertEqual(self.health()["output_dropped_bytes"], 0)
            self.assertIsNone(self.proc.poll())
        finally:
            if sender.poll() is None:
                sender.terminate(); sender.communicate(timeout=5)

    def test_full_disk_stops_only_file_sink(self):
        self.config["health_path"] = "/health/health.json"
        self.config["min_free_bytes"] = 0  # Reach ENOSPC instead of the reserve.
        (self.path / "config.json").write_text(json.dumps(self.config))
        self.proc = subprocess.Popen([
            "docker", "run", "--rm", "--name", self.container_name,
            "--network", self.network, "--network-alias", "gateway", "--no-healthcheck",
            "--tmpfs", "/output:rw,size=8192,mode=1777",
            "-v", f"{self.path}:/health", "-v", f"{self.path / 'config.json'}:/config/channel.json:ro",
            IMAGE, "--config", "/config/channel.json"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(50):
            if (self.path / "health.json").exists():
                break
            time.sleep(.1)
        self.assertTrue((self.path / "health.json").exists())
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=2).returncode, 0)
        health = self.wait_file_stopped("output_no_space")
        self.assertGreater(health["received_bytes"], 10000)
        self.assertIsNone(self.proc.poll(), "full test disk stopped ingest")

    def test_stale_health_rejected(self):
        self.start_gateway()
        self.stop_gateway()
        time.sleep(4)
        result = run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro",
                      IMAGE, "--check-health", "/probe/health.json"])
        self.assertEqual(result.returncode, 1)

    def test_writer_crash_while_listening(self):
        self.start_gateway()
        children = run(["docker", "exec", self.container_name, "cat", "/proc/1/task/1/children"])
        self.assertEqual(children.returncode, 0, children.stderr)
        writer = children.stdout.strip().split()[0]
        killed = run(["docker", "exec", self.container_name, "kill", "-KILL", writer])
        self.assertEqual(killed.returncode, 0, killed.stderr)
        start = time.monotonic()
        while time.monotonic() - start < 3 and self.proc.poll() is None:
            time.sleep(.1)
        self.assertIsNotNone(self.proc.poll(), "writer death was not detected within 3 seconds")
        self.assertEqual(self.health()["state"], "Error")
        self.assertFalse(self.health()["writer_alive"])

    def test_writer_crash_during_signal(self):
        self.start_gateway()
        sender = subprocess.Popen(broadcast_sender_cmd(self.port, self.network, seconds=8),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                if self.health()["state"] == "Connected" and self.health()["received_bytes"]:
                    break
                time.sleep(.1)
            self.assertEqual(self.health()["state"], "Connected")
            writer = run(["docker", "exec", self.container_name, "cat", "/proc/1/task/1/children"]).stdout.strip().split()[0]
            run(["docker", "exec", self.container_name, "kill", "-KILL", writer])
            start = time.monotonic()
            while time.monotonic() - start < 3 and self.proc.poll() is None:
                time.sleep(.1)
            self.assertIsNotNone(self.proc.poll(), "active writer death was not detected")
            self.assertEqual(self.health()["state"], "Error")
        finally:
            if sender.poll() is None:
                sender.terminate(); sender.communicate(timeout=5)

    def test_caller_heartbeat_during_sixty_second_backoff(self):
        self.config.update(mode="caller", bind_port=0, remote_host="127.0.0.1",
                           remote_port=11029, allowed_cidrs=[],
                           reconnect_policy={"initial_ms": 60000, "max_ms": 60000})
        self.start_gateway()
        start = time.monotonic()
        while time.monotonic() - start < 120:
            health = self.health()
            self.assertLessEqual(time.time() - health["heartbeat_epoch"], 3)
            self.assertIn(health["state"], ("Connecting", "Reconnecting"))
            self.assertTrue(health["process_alive"])
            self.assertTrue(health["writer_alive"])
            time.sleep(1)
        result = run(["docker", "run", "--rm", "-v", f"{self.path}:/probe:ro",
                      IMAGE, "--check-health", "/probe/health.json"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_second_caller_rejected(self):
        self.start_gateway()
        first = subprocess.Popen(ffmpeg_sender_cmd(self.port, self.network, seconds=5),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                if self.health()["state"] == "Connected":
                    break
                time.sleep(.1)
            self.assertEqual(self.health()["state"], "Connected")
            second = ffmpeg_sender(self.port, self.network, seconds=1)
            self.assertNotEqual(second.returncode, 0)
            self.wait_rejected()
            self.assertGreaterEqual(self.health()["rejected"], 1)
            self.assertEqual(first.wait(timeout=10), 0)
            first.communicate()
        finally:
            if first.poll() is None:
                first.terminate(); first.communicate(timeout=5)

    def test_race_rejects_hostname_and_reports_failed_connect(self):
        host = self.start_race_gateway()
        # No listener on the adjacent port inside this private bridge.
        cmd = ["docker", "run", "--rm", "--network", self.network,
               "--entrypoint", "/race", PEER_IMAGE, str(self.port % 65535 + 1), "A", "/"]
        for args in ([], ["gateway"], ["256.0.0.1"]):
            with self.subTest(args=args):
                result = run(cmd + args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
        result = run(cmd + [host])
        self.assertEqual(result.stdout.strip(), "ready")
        self.assertEqual(result.returncode, 10, result.stderr)

    def failure_evidence(self, mode, attempt, timeline):
        """Evidence for a failed handshake; reads state, never waits or changes the test."""
        evidence = {"mode": mode, "attempt": attempt, "at": ci_diagnostics.now(),
                    "host_load": ci_diagnostics.host_load(),
                    "health": ci_diagnostics.health_subset(self.path / "health.json"),
                    "timeline": timeline[-6:]}
        try:
            code = self.proc.poll() if self.proc is not None else None
            evidence["gateway_exit_code"] = code  # None while the gateway still runs
            if code is None:
                logs = run(["docker", "logs", "--tail", "25", self.container_name], timeout=10)
                evidence["gateway_log"] = ci_diagnostics.scrub(logs.stdout + logs.stderr, 2500)
            else:  # the container is already gone (`--rm`); its output is what the pipes hold
                out, err = self.proc.communicate(timeout=5)
                evidence["gateway_stdout"] = ci_diagnostics.scrub(out, 1500)
                evidence["gateway_stderr"] = ci_diagnostics.scrub(err, 1500)
        except Exception as error:  # evidence is best effort; the assertion still reports
            evidence["gateway_evidence_error"] = type(error).__name__
        saved = ci_diagnostics.save_json(f"aborted-disconnect-{mode}-{attempt}", evidence)
        return " EVIDENCE=" + json.dumps(evidence, sort_keys=True) + (f" saved={saved}" if saved else "")

    def test_aborted_and_rapid_disconnect_recovery(self):
        host = self.start_race_gateway()
        timeline = []
        for mode in ("abort", "disconnect"):
            for attempt in range(10):
                barrier = self.path / f"{mode}-{attempt}"
                record = {"mode": mode, "attempt": attempt, "started": ci_diagnostics.now()}
                peer = subprocess.Popen([
                    "docker", "run", "--rm", "--network", self.network,
                    "-v", f"{self.path}:/sync:ro", "--entrypoint", "/race",
                    PEER_IMAGE, str(self.port), "A", f"/sync/{barrier.name}", host, mode],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    line = peer.stdout.readline()
                    record["ready"] = ci_diagnostics.now()
                    detail = f"mode={mode} attempt={attempt} image={PEER_IMAGE}"
                    if line.strip() != "ready":
                        try:
                            out, err = peer.communicate(timeout=5)
                        except subprocess.TimeoutExpired:
                            peer.terminate()
                            out, err = peer.communicate(timeout=5)
                            detail += " terminated_by_test=True"
                        detail += (f" exit={peer.returncode} stdout={(line + out)[:512]!r}"
                                   f" stderr={err[-1500:]!r}")
                    if line.strip() != "ready":
                        detail += self.failure_evidence(mode, attempt, timeline)
                    self.assertEqual(line.strip(), "ready", detail)
                    barrier.touch()
                    record["barrier"] = ci_diagnostics.now()
                    out, err = peer.communicate(timeout=8)
                    record.update(ended=ci_diagnostics.now(), rc=peer.returncode,
                                  gateway_exit=self.proc.poll() if self.proc is not None else None,
                                  health=ci_diagnostics.health_subset(self.path / "health.json"))
                    timeline.append({k: record[k] for k in ("mode", "attempt", "started", "ready", "barrier", "ended", "rc", "gateway_exit")}
                                    | {k: record["health"].get(k) for k in ("state", "rejected", "last_reject_reason")})
                    if peer.returncode != 0:
                        detail += self.failure_evidence(mode, attempt, timeline)
                    self.assertEqual(peer.returncode, 0, f"{detail} {out}{err}")
                finally:
                    if peer.poll() is None:
                        peer.terminate(); peer.communicate(timeout=5)
                    barrier.unlink(missing_ok=True)
        time.sleep(4.2)  # Any accepted but uncompleted reservation must expire.
        self.assertEqual(ffmpeg_sender(self.port, self.network, seconds=1, host=host).returncode, 0)
        self.assert_received()

    def test_100_synchronized_handshakes_no_payload_mixing(self):
        host = self.start_race_gateway()
        output = self.path / "pilot.ts"
        previous_size = output.stat().st_size
        for attempt in range(int(os.environ.get("KLIPER_RACE_ATTEMPTS", "100"))):
            barrier = self.path / f"go-{attempt}"
            peers = []
            try:
                for marker in ("A", "B"):
                    peers.append(subprocess.Popen([
                        "docker", "run", "--rm", "--network", self.network,
                        "-v", f"{self.path}:/sync:ro", "--entrypoint", "/race",
                        PEER_IMAGE, str(self.port), marker, f"/sync/{barrier.name}", host],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
                for peer in peers:
                    self.assertEqual(peer.stdout.readline().strip(), "ready")
                barrier.touch()
                results = [peer.communicate(timeout=12) for peer in peers]
                codes = sorted(peer.returncode for peer in peers)
                self.assertEqual(codes, [0, 10], f"mode=send attempt={attempt}: {codes}, {results}")
                for _ in range(50):
                    if self.health()["state"] == "Listening" and output.stat().st_size > previous_size:
                        break
                    time.sleep(.1)
                data = self.read_output()[previous_size:]
                markers = set(data) - {0x47}
                self.assertIn(markers, ({ord("A")}, {ord("B")}),
                              f"attempt {attempt}: mixed or missing payload {markers}")
                previous_size += len(data)
            finally:
                for peer in peers:
                    if peer.poll() is None:
                        peer.terminate(); peer.communicate(timeout=5)
                barrier.unlink(missing_ok=True)

    def test_caller_with_and_without_id(self):
        for outgoing in (None, "arbitrary-pilot-id"):
            with self.subTest(outgoing=outgoing):
                source = self.path / "source.ts"
                make = run(["docker", "run", "--rm", "-v", f"{self.path}:/output",
                            "--entrypoint", "ffmpeg", FFMPEG_IMAGE, "-hide_banner",
                            "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=160x120:rate=10", "-f", "lavfi", "-i",
                            "sine=frequency=440", "-t", "2", "-c:v", "libx264",
                            "-preset", "ultrafast", "-c:a", "aac", "-f", "mpegts", "/output/source.ts"])
                self.assertEqual(make.returncode, 0, make.stderr)
                peer = subprocess.Popen(["docker", "run", "--rm", "--network", self.network,
                                         "--network-alias", "peer",
                                         "-v", f"{self.path}:/media:ro",
                                         PEER_IMAGE, str(self.port),
                                         outgoing or "-", "/media/source.ts"],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                try:
                    self.assertIn("peer listening", peer.stdout.readline())
                    self.config.update(mode="caller", bind_port=0, remote_host="peer",
                                       remote_port=self.port, allowed_cidrs=[], outgoing_stream_id=outgoing)
                    self.start_gateway()
                    out, err = peer.communicate(timeout=12)
                    self.assertEqual(peer.returncode, 0, out + err)
                    self.assert_received()
                    if outgoing is None:
                        first_size = (self.path / "pilot.ts").stat().st_size
                        for _ in range(50):
                            if self.health()["reconnect_attempts"] > 0:
                                break
                            time.sleep(.1)
                        self.assertGreater(self.health()["reconnect_attempts"], 0)
                        second = subprocess.Popen(["docker", "run", "--rm", "--network", self.network,
                                                   "--network-alias", "peer",
                                                   "-v", f"{self.path}:/media:ro",
                                                   PEER_IMAGE, str(self.port),
                                                   "-", "/media/source.ts"],
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                        self.assertIn("peer listening", second.stdout.readline())
                        out2, err2 = second.communicate(timeout=12)
                        self.assertEqual(second.returncode, 0, out2 + err2)
                        self.assertGreater((self.path / "pilot.ts").stat().st_size, first_size)
                finally:
                    if peer.poll() is None:
                        peer.terminate(); peer.communicate(timeout=5)
                    if self.proc:
                        self.stop_gateway()
                    for p in (self.path / "pilot.ts", self.path / "health.json", source):
                        p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
