#!/usr/bin/env python3
"""ENGINE-E2E: one synthetic SRT signal through the real Gateway, DVR, Proxy and Control Plane.

    python3 dev/engine_e2e/run.py --gateway-image IMAGE --out DIR [--seconds 60]

Everything is local and owned by this run: a Gateway container with no network at all and a sender container that shares only its loopback, a throw-away PostgreSQL on 127.0.0.1, and host processes (recorder with the Proxy branch, DVR API, control
plane) on 127.0.0.1. Nothing outside it is touched; teardown removes only what this run created. Secrets are synthetic.
It measures the ENGINE-E2E criteria: one channel identity, real telemetry that goes unavailable when its source stops,
authorized Live and Proxy DVR playback, a negative set that yields zero media bytes, and both audio tracks.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO), str(REPO / "dev")]
import local_docker  # noqa: E402
from control_plane.integration import Integration  # noqa: E402
from control_plane.links import render_dvr_channels, render_gateway_config, verify_links  # noqa: E402
from control_plane.models import Channel  # noqa: E402

LABEL = "io.kliper.engine-e2e=1"
NAME = "kliper-engine-e2e"
SENDER_IMAGE = "kliper-lab-ffmpeg:1.5.7"
PG_IMAGE = "postgres:18.7@sha256:64c8b0d31e4ab6ea665e8426ea406a94bf52de3c05b3a4a8bf713704eefa9328"
INGEST, DVR_PORT, CP_PORT, PG_PORT = 12021, 18884, 18083, 15443  # the local profile allows 12020-12029
PYTHON = sys.executable


def sh(*command, check=True, timeout=120, **kwargs):
    return subprocess.run(command, check=check, capture_output=True, timeout=timeout, text=kwargs.pop("text", True), **kwargs)


def http(method, url, token=None, body=None, raw=False, timeout=10, headers=None):
    request = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode())
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
            return response.status, dict(response.headers), data if raw else (json.loads(data) if data else None)
    except urllib.error.HTTPError as error:
        data = error.read()
        return error.code, dict(error.headers), data if raw else _json(data)


def _json(data):
    try:
        return json.loads(data)
    except ValueError:
        return None


def tone_hz(pcm, rate):
    """Dominant frequency from zero crossings of 16-bit mono PCM."""
    import struct

    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2])
    crossings = sum(1 for a, b in zip(samples, samples[1:]) if (a < 0) != (b < 0))
    return crossings / 2 / (len(samples) / rate) if samples else 0.0


class Run:
    def __init__(self, arguments):
        self.a = arguments
        self.out = Path(arguments.out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.root = Path(f"/tmp/kle2e-{secrets.token_hex(3)}")  # short: the DVR socket path must fit sun_path
        self.checks, self.report, self.processes, self.containers = [], {}, [], []
        self.pg_password = secrets.token_hex(12)
        self.dvr_manage = secrets.token_urlsafe(24)
        self.dvr_reader = secrets.token_urlsafe(24)

    # ---- bookkeeping
    def check(self, name, ok, detail=None, blocking=True):
        self.checks.append({"name": name, "ok": bool(ok), "blocking": blocking, "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + ("" if detail is None else f"  {json.dumps(detail, default=str)[:300]}"), flush=True)
        return ok

    def private(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(text)
        return str(path)

    def spawn(self, name, command, **kwargs):
        log = open(self.out / f"{name}.log", "wb")
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, **kwargs)
        self.processes.append((name, process))
        return process

    def container(self, name, *arguments):
        sh("docker", "run", "-d", "--name", name, "--label", LABEL, *arguments)
        self.containers.append(name)

    # ---- phases
    def preflight(self):
        local_docker.require_test_host()
        problems = []
        if sh("docker", "ps", "-aq", "--filter", f"label={LABEL}").stdout.split():
            problems.append("containers of this run already exist")
        for image in (self.a.gateway_image, SENDER_IMAGE):
            if sh("docker", "image", "inspect", image, check=False).returncode:
                problems.append(f"image missing locally: {image}")
        import socket

        for port in (DVR_PORT, CP_PORT, PG_PORT):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    problems.append(f"port {port} is in use")
        if problems:
            raise SystemExit("preflight failed: " + "; ".join(problems))

    def make_source(self):
        """640x360 25 fps H.264, a keyframe every 2 s, audio track 0 = 440 Hz and track 1 = 880 Hz, made on the host without a network."""
        source = self.root / "source" / "source.ts"
        source.parent.mkdir(parents=True)
        sh("ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000",
           "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", str(self.a.seconds), "-c:v", "libx264", "-preset", "ultrafast",
           "-b:v", "2M", "-maxrate", "2M", "-bufsize", "2M", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0",
           "-c:a", "aac", "-b:a", "128k", "-f", "mpegts", str(source), timeout=300)
        self.report["source"] = {"sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "seconds": self.a.seconds,
                                 "actual_total_kbps": round(source.stat().st_size * 8 / self.a.seconds / 1000), "audio_hz": [440, 880]}

    def up(self):
        for name in ("gw", "dvr/run", "proxy-work", "live", "snap", "secrets", "fetched"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.make_source()
        self.container(f"{NAME}-pg", "-e", f"POSTGRES_PASSWORD={self.pg_password}", "-e", "POSTGRES_DB=kliper", "--tmpfs",
                       "/var/lib/postgresql", "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=DAC_OVERRIDE", "--cap-add=FOWNER",
                       "--cap-add=SETGID", "--cap-add=SETUID", "--security-opt=no-new-privileges", "-p", f"127.0.0.1:{PG_PORT}:5432", PG_IMAGE)
        key = secrets.token_hex(32)
        self.integration_file = self.private(self.root / "secrets" / "integration.json", json.dumps({
            "gateway_run_dir": str(self.root / "gw"), "dvr_url": f"http://127.0.0.1:{DVR_PORT}",
            "dvr_token_file": str(self.root / "secrets" / "dvr-reader"), "dvr_root": str(self.root / "dvr"),
            "proxy_snapshot_dir": str(self.root / "snap"), "proxy_live_dir": str(self.root / "live"),
            "playback_key_file": str(self.root / "secrets" / "key"), "public_base_url": f"http://127.0.0.1:{CP_PORT}",
            "ticket_ttl_seconds": 60, "stale_seconds": 5}))
        self.private(self.root / "secrets" / "dvr-reader", self.dvr_reader)
        self.private(self.root / "secrets" / "key", key)
        for _ in range(60):
            if sh("docker", "exec", f"{NAME}-pg", "pg_isready", "-U", "postgres", check=False).returncode == 0:
                break
            time.sleep(1)
        time.sleep(3)
        token_file = self.root / "secrets" / "cp-token"
        self.spawn("control-plane", [PYTHON, str(REPO / "frontend/scripts/dev-api.py"), "--port", str(CP_PORT), "--token-file", str(token_file)],
                   env=dict(os.environ, KLIPER_DEV_ADMIN_DSN=f"postgresql://postgres:{self.pg_password}@127.0.0.1:{PG_PORT}/kliper",
                            KLIPER_INTEGRATION_FILE=self.integration_file))
        for _ in range(60):
            if token_file.exists() and token_file.stat().st_size:
                try:
                    if urllib.request.urlopen(f"http://127.0.0.1:{CP_PORT}/health/live", timeout=2).status == 200:
                        break
                except (urllib.error.URLError, OSError):
                    pass
            time.sleep(1)
        self.cp = f"http://127.0.0.1:{CP_PORT}"
        self.cp_token = token_file.read_text()

    def create_channel(self):
        status, _, body = http("POST", f"{self.cp}/api/v1/channels", self.cp_token, {
            "slot": 1, "name": "E2E channel", "enabled": True, "mode": "listener", "bind_host": "127.0.0.1", "bind_port": INGEST,
            "stream_id_policy": "disabled", "latency_ms": 120, "allowed_cidrs": ["127.0.0.0/8"]})
        self.check("channel_created", status == 201 or status == 200, {"status": status})
        self.uid = body["id"]
        self.channel = Channel.model_validate(body)
        self.integration = Integration.load(self.integration_file)

    def render_configs(self):
        """V1: every component's configuration is generated from the control plane's record."""
        gateway = render_gateway_config(self.channel, self.integration, "/dev/null")
        directory = self.integration.gateway_dir(self.uid)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "gateway.json").write_text(json.dumps(gateway))
        dvr_channels = render_dvr_channels([self.channel])
        self.dvr_config = self.private(self.root / "secrets" / "dvr.json", json.dumps({
            "root": str(self.root / "dvr"), "channels": dvr_channels, "quota_bytes": 4 << 30, "min_free_bytes": 1 << 30,
            "public_base_url": f"http://127.0.0.1:{DVR_PORT}",
            "credentials": [{"actor": "e2e", "role": "manage", "digest": hashlib.sha256(self.dvr_manage.encode()).hexdigest()},
                            {"actor": "cp", "role": "monitor", "digest": hashlib.sha256(self.dvr_reader.encode()).hexdigest()}]}))
        problems = verify_links(self.channel, self.integration, gateway, dvr_channels)
        self.check("identity_links_consistent", not problems, problems)

    def start_media(self):
        self.spawn("recorder", [PYTHON, str(HERE / "recorder.py"), "--config", self.dvr_config, "--channel", self.uid,
                                "--work", str(self.root / "proxy-work"), "--live", str(self.root / "live")])
        self.spawn("dvr-api", [PYTHON, "-m", "uvicorn", "--factory", "dvr.api:create_app", "--host", "127.0.0.1", "--port", str(DVR_PORT)],
                   env=dict(os.environ, KLIPER_DVR_CONFIG=self.dvr_config), cwd=str(REPO))
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{DVR_PORT}/health/live", timeout=2)
                break
            except (urllib.error.URLError, OSError):
                time.sleep(1)
        self.start_gateway()

    def gateway_name(self):
        return f"{NAME}-gateway"

    def start_gateway(self):
        directory = str(self.integration.gateway_dir(self.uid))
        sock = str(self.root / "dvr" / "run")
        sh("docker", "rm", "-f", self.gateway_name(), check=False)
        self.container(self.gateway_name(), "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
                       "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--cpus", "0.5", "--memory", "256m",
                       "--pids-limit", "64", "-v", f"{directory}:{directory}", "-v", f"{sock}:{sock}", self.a.gateway_image,
                       "--config", f"{directory}/gateway.json")

    def start_sender(self):
        sh("docker", "rm", "-f", f"{NAME}-sender", check=False)
        self.container(f"{NAME}-sender", "--network", f"container:{self.gateway_name()}", "--user", f"{os.getuid()}:{os.getgid()}", "--read-only",
                       "--cap-drop=ALL", "--security-opt=no-new-privileges", "--entrypoint", "ffmpeg", "-v",
                       f"{self.root / 'source'}:/source:ro", SENDER_IMAGE, "-nostdin", "-loglevel", "error", "-re", "-stream_loop", "-1",
                       "-i", "/source/source.ts", "-map", "0", "-c", "copy", "-f", "mpegts",
                       f"srt://127.0.0.1:{INGEST}?mode=caller&latency=120000&pkt_size=1316")

    # ---- measurements
    def telemetry(self):
        return http("GET", f"{self.cp}/api/v1/channels/{self.uid}/telemetry", self.cp_token)[2]

    def wait(self, predicate, seconds, step=0.5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            value = predicate()
            if value:
                return value
            time.sleep(step)
        return None

    def dvr(self, method, path, body=None, raw=False):
        return http(method, f"http://127.0.0.1:{DVR_PORT}{path}", self.dvr_manage, body, raw, headers={"Idempotency-Key": str(uuid.uuid4())})

    def operation(self, accepted):
        for _ in range(100):
            _, _, state = self.dvr("GET", accepted["status_url"])
            if state["status"] != "pending":
                return state
            time.sleep(0.2)

    def audio_tones(self, path):
        tones = []
        for index in (0, 1):
            result = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-map", f"0:a:{index}", "-t", "4",
                                     "-ac", "1", "-ar", "8000", "-f", "s16le", "-"], capture_output=True, timeout=60)
            tones.append(round(tone_hz(result.stdout, 8000)))
        return tones

    def probe(self, path):
        data = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)], capture_output=True, timeout=60).stdout or b"{}")
        return [s["codec_type"] for s in data.get("streams", [])]

    def fetch_playlist(self, url):
        status, headers, body = http("GET", url, raw=True)
        return status, headers, body

    def measure(self):
        # --- telemetry while the signal flows
        self.start_sender()
        fresh = self.wait(lambda: (lambda t: t if t.get("available") and t["monitoring"]["signal"].get("value") == "present"
                                   and t["monitoring"]["input_bitrate_kbps"]["available"] else None)(self.telemetry()), 40)
        self.check("telemetry_fresh_with_signal", bool(fresh), fresh and {k: fresh["monitoring"][k] for k in ("signal", "input_bitrate_kbps", "rtt_ms", "loss_percent")})
        if fresh:
            time.sleep(12)  # the first reading is the connection burst; measure the steady rate
            samples = []
            for _ in range(5):
                reading = self.telemetry()["monitoring"]["input_bitrate_kbps"]
                if reading["available"]:
                    samples.append(reading["value"])
                time.sleep(1)
            kbps = sorted(samples)[len(samples) // 2] if samples else 0
            self.report["measured_input_kbps"] = kbps
            expected = self.report["source"]["actual_total_kbps"]
            self.check("input_bitrate_within_40_percent_of_source", 0.6 * expected <= kbps <= 1.4 * expected, {"measured_kbps": kbps, "source_kbps": expected})
        # --- DVR recording
        status, _, accepted = self.dvr("POST", f"/api/v1/channels/{self.uid}/recording/start", {"external_event_id": "e2e"})
        state = self.operation(accepted) if status == 202 else None
        self.session = accepted.get("session_id") if status == 202 else None
        self.check("recording_started", bool(state and state["status"] == "succeeded"), {"status": status})
        recording = self.wait(lambda: (lambda t: t if t and t["monitoring"]["dvr"].get("value") == "recording" else None)(self.telemetry()), 15)
        self.check("telemetry_reports_dvr_recording", bool(recording))
        # --- identity in every component (three-of-three)
        health_path = self.root / "gw" / self.uid / "health.json"
        gateway_cfg = json.loads((self.root / "gw" / self.uid / "gateway.json").read_text())
        dvr_status = self.dvr("GET", f"/api/v1/channels/{self.uid}/recording")[2]
        identities = {"control_plane": self.uid, "gateway_config": gateway_cfg["channel_id"], "dvr_status": dvr_status["channel_id"],
                      "dvr_session": (dvr_status["active_session"] or {}).get("channel_id")}
        self.report["identities"] = identities
        self.check("one_identity_in_all_components", len(set(identities.values())) == 1 and health_path.exists(), identities)
        # --- Live playback through the real edge
        proxy_live = self.wait(lambda: (lambda r: r if r[0] == 200 and r[2].count(b".ts") >= 2 else None)(self.fetch_live()), 60)
        self.check("live_ticket_playlist_served", bool(proxy_live))
        if proxy_live:
            self.live_assertions(proxy_live)
        self.negative_set()
        # --- source disappears: telemetry must go unavailable with a reason, not stay green
        sh("docker", "rm", "-f", f"{NAME}-sender", check=False)
        absent = self.wait(lambda: (lambda t: t if t["monitoring"]["signal"].get("value") == "absent" or not t["monitoring"]["signal"]["available"] else None)(self.telemetry()), 20)
        self.check("telemetry_signal_absent_after_source_stops", bool(absent), absent and absent["monitoring"]["signal"])
        sh("docker", "stop", "-t", "2", self.gateway_name(), check=False)
        gone = self.wait(lambda: (lambda t: t if not t["available"] else None)(self.telemetry()), 15)
        self.check("telemetry_unavailable_with_reason_when_gateway_stops", bool(gone) and gone.get("reason") == "stale", gone and {"available": gone["available"], "reason": gone.get("reason"), "rtt": gone["monitoring"]["rtt_ms"]})
        self.start_gateway()
        self.start_sender()
        back = self.wait(lambda: (lambda t: t if t["available"] and t["monitoring"]["signal"].get("value") == "present" else None)(self.telemetry()), 40)
        self.check("telemetry_recovers_fresh_after_restart", bool(back))
        time.sleep(6)
        # --- stop and Proxy DVR
        sh("docker", "rm", "-f", f"{NAME}-sender", check=False)
        status, _, accepted = self.dvr("POST", f"/api/v1/channels/{self.uid}/recording/stop", {"session_id": self.session})
        state = self.operation(accepted) if status == 202 else None
        self.check("recording_stopped", bool(state and state["status"] == "succeeded"))
        time.sleep(4)
        self.dvr_assertions()

    def ticket(self, body, token=None):
        return http("POST", f"{self.cp}/api/v1/channels/{self.uid}/playback", token or self.cp_token, body)

    def fetch_live(self):
        status, _, ticket = self.ticket({"kind": "proxy-live"})
        if status != 200:
            return (status, {}, b"")
        self.live_url = ticket["url"]
        return self.fetch_playlist(ticket["url"])

    def live_assertions(self, result):
        status, headers, body = result
        names = [line for line in body.decode().splitlines() if line.endswith(".ts")]
        base = self.live_url.rsplit("/", 1)[0]
        self.check("live_playlist_no_store_and_no_credentials", {k.lower(): v for k, v in headers.items()}.get("cache-control") == "no-store" and self.cp_token not in self.live_url)
        segment = self.root / "fetched" / "live.ts"
        status, headers, data = http("GET", f"{base}/{names[-2]}", raw=True)
        segment.write_bytes(data)
        self.check("live_segment_served", status == 200 and len(data) > 1000, {"bytes": len(data)})
        self.check("live_has_one_video_and_two_audio", sorted(self.probe(segment)) == ["audio", "audio", "video"], self.probe(segment))
        tones = self.audio_tones(segment)
        self.check("live_audio_identity_440_880", all(abs(t - w) <= 25 for t, w in zip(tones, (440, 880))), tones)

    def negative_set(self):
        status, _, ticket = self.ticket({"kind": "proxy-live"})
        url = ticket["url"]
        token = url.split("/play/")[1].split("/")[0]
        expiry, signature = token.split(".")
        flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        other = "00000000-0000-4000-8000-000000000000"
        attacks = {
            "no_signature": url.replace(token, expiry), "bad_signature": url.replace(token, f"{expiry}.{flipped}"),
            "other_channel": url.replace(self.uid, other), "later_expiry": url.replace(token, f"{int(expiry) + 999}.{signature}"),
            "original_route": url.replace("/live/index.m3u8", "/original/index.m3u8"),
            "dvr_original_direct": f"{self.cp}/dvr/{self.session}/index.m3u8", "traversal": url.replace("index.m3u8", "..%2f..%2fsecrets%2fkey"),
            "kind_swapped": url.replace("/live/index.m3u8", f"/dvr/{self.session}/index.m3u8"),
            "private_manifest": url.replace("index.m3u8", "private.m3u8"),
        }
        outcome = {}
        for name, attack in attacks.items():
            code, _, body = http("GET", attack, raw=True)
            outcome[name] = {"status": code, "media_bytes": len(body) if (b"#EXTM3U" in body or b"\x47" in body[:1]) else 0}
        self.report["negative_set"] = outcome
        self.check("negative_set_denied_with_zero_media_bytes", all(v["status"] in (403, 404, 405) and v["media_bytes"] == 0 for v in outcome.values()), outcome)
        code, _, _ = self.ticket({"kind": "proxy-live"}, token=self.dvr_reader)
        self.check("non_admin_token_gets_no_ticket", code == 401, {"status": code})
        code, _, _ = self.ticket({"kind": "original"})
        self.check("original_kind_refused", code == 422, {"status": code})

    def dvr_assertions(self):
        status, _, ticket = self.ticket({"kind": "proxy-dvr", "session_id": self.session})
        self.check("dvr_ticket_issued", status == 200, {"status": status})
        if status != 200:
            return
        code, headers, playlist = self.fetch_playlist(ticket["url"])
        text = playlist.decode() if code == 200 else ""
        names = [line for line in text.splitlines() if line.endswith(".ts")]
        self.check("dvr_playlist_served_and_complete", code == 200 and "#EXT-X-ENDLIST" in text and len(names) >= 3, {"status": code, "segments": len(names)})
        if not names:
            return
        base = ticket["url"].rsplit("/", 1)[0]
        first = self.root / "fetched" / "d1.ts"
        second = self.root / "fetched" / "d2.ts"
        lines = text.splitlines()
        # A pair of neighbours inside one epoch: that is the "seek across a segment boundary" case. A boundary between
        # epochs (the Gateway restart in this run) is a recorded discontinuity and must be marked as one.
        pairs = [(a, b) for a, b in zip(names, names[1:]) if a.split("/")[0] == b.split("/")[0]]
        crossings = [(a, b) for a, b in zip(names, names[1:]) if a.split("/")[0] != b.split("/")[0]]
        pair = pairs[len(pairs) // 2] if pairs else None
        marked = all("#EXT-X-DISCONTINUITY" in lines[lines.index(a): lines.index(b)] for a, b in crossings)
        self.check("dvr_epoch_change_is_marked_discontinuity", marked, {"epoch_boundaries": len(crossings)})
        if not pair:
            self.check("dvr_seek_across_segment_boundary_continuous", False, {"reason": "no neighbouring pair in one epoch"})
            return
        for target, name in ((first, pair[0]), (second, pair[1])):
            _, _, data = http("GET", f"{base}/{name}", raw=True)
            target.write_bytes(data)
        ends = [self.last_video_pts(first), self.first_video_pts(second)]
        gap = ends[1] - ends[0]
        self.report["seek_boundary"] = {"segment_pair": list(pair), "last_pts_s": ends[0], "next_first_pts_s": ends[1], "gap_s": round(gap, 6)}
        between = "#EXT-X-DISCONTINUITY" in lines[lines.index(pair[0]): lines.index(pair[1])]
        self.check("dvr_seek_across_segment_boundary_continuous", not between and 0 < gap <= 0.1, self.report["seek_boundary"])
        self.check("dvr_has_one_video_and_two_audio", sorted(self.probe(second)) == ["audio", "audio", "video"], self.probe(second))
        tones = self.audio_tones(second)
        self.check("dvr_audio_identity_440_880", all(abs(t - w) <= 25 for t, w in zip(tones, (440, 880))), tones)
        bad = []
        for name in names[:6]:
            _, _, data = http("GET", f"{base}/{name}", raw=True)
            (self.root / "fetched" / "x.ts").write_bytes(data)
            r = subprocess.run(["ffmpeg", "-nostdin", "-xerror", "-v", "error", "-i", str(self.root / "fetched" / "x.ts"), "-f", "null", "-"], capture_output=True, timeout=60)
            if r.returncode:
                bad.append(name)
        self.check("dvr_proxy_segments_decode_with_xerror", not bad, bad)

    def video_pts(self, path):
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60).stdout
        values = sorted(float(v.strip(",")) for v in out.split() if v.strip(",") not in ("", "N/A"))
        return values

    def first_video_pts(self, path):
        return self.video_pts(path)[0]

    def last_video_pts(self, path):
        return self.video_pts(path)[-1]

    # ---- lifecycle
    def run(self):
        self.preflight()
        try:
            self.up()
            self.create_channel()
            self.render_configs()
            self.start_media()
            self.measure()
        finally:
            self.report["checks"] = self.checks
            self.report["summary"] = "PASS" if all(c["ok"] or not c["blocking"] for c in self.checks) and self.checks else "FAIL"
            (self.out / "report.json").write_text(json.dumps(self.report, indent=1, default=str))
            for name in self.containers:
                log = sh("docker", "logs", name, check=False)
                (self.out / f"{name}.log").write_text((log.stdout or "") + (log.stderr or ""))
            self.teardown()
        return 0 if self.report["summary"] == "PASS" else 1

    def teardown(self):
        for _, process in self.processes:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for _, process in self.processes:
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
        for name in self.containers:
            sh("docker", "rm", "-f", name, check=False)
        if str(self.root).startswith("/tmp/kle2e-") and self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway-image", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--seconds", type=int, default=60)
    return Run(parser.parse_args()).run()


if __name__ == "__main__":
    sys.exit(main())
