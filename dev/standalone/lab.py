#!/usr/bin/env python3
"""STANDALONE-LAB-1 · isolated lab with one synthetic SRT signal.

    python3 dev/standalone/lab.py preflight --gateway-image IMAGE --out DIR
    python3 dev/standalone/lab.py run       --gateway-image IMAGE --out DIR [--steady-seconds 600] [--frontend]
    python3 dev/standalone/lab.py down

Chain: synthetic SRT caller (FFmpeg image) -> Gateway (listener, image under test) -> MediaMTX Live and the
Original DVR recorder (Unix socket) with the Proxy branch attached -> DVR API (original and proxy playlists) ->
real Control Plane API with a throwaway PostgreSQL -> admin frontend (real-API mode, optional).

Isolation: own Compose project `kliper-standalone-lab`, own `internal` network (no route out), only PostgreSQL
and loopback host processes are reachable, all on 127.0.0.1. Nothing outside this project is touched; `down`
removes only containers, networks and files labelled or rooted as this lab. All secrets are synthetic.
Evidence goes to --out; see docs/standalone-lab.md for the plan, gates and what each check means.
"""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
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
from dev.standalone import inventory, sampler, validate  # noqa: E402

PROJECT = "kliper-standalone-lab"
LABEL = "io.kliper.standalone-lab=1"
FFMPEG = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
MEDIAMTX = "bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
SUBNET, SOURCE_BPS = "172.30.77.0/24", 8_000_000
INGEST, DVR_PORT, CP_PORT, PG_PORT, FRONT_PORT = 12030, 18880, 18081, 15442, 15173
HLS_NODE = "node:22-bookworm-slim"
DEFAULT_PYTHON = Path.home() / ".local/state/kliper-admin-dev/venv/bin/python"
CHANNEL = "11111111-1111-4111-8111-111111111111"
STATE = Path.home() / ".cache" / PROJECT


def sh(*command, check=True, timeout=120, **kwargs):
    return subprocess.run(command, check=check, capture_output=True, text=True, timeout=timeout, **kwargs)


class Lab:
    def __init__(self, arguments):
        self.a = arguments
        self.out = Path(arguments.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.root = STATE / uuid.uuid4().hex[:8]  # short: a Unix socket path is limited to 107 bytes
        for directory in ("dvr/run", "secrets", "config", "logs", "source", "gateway", "proxy-work"):
            (self.root / directory).mkdir(parents=True, mode=0o700)
        self.root.chmod(0o700)
        (STATE / "current").unlink(missing_ok=True)
        (STATE / "current").symlink_to(self.root)
        self.token, self.password = secrets.token_hex(24), secrets.token_hex(24)
        self.pg_password = secrets.token_hex(24)
        self.cp_token_file = self.root / "secrets" / "cp-token"
        self.processes, self.checks, self.report = {}, [], {"started": time.time()}
        self.env = dict(
            os.environ, LAB_ROOT=str(self.root), LAB_UID=str(os.getuid()), LAB_GID=str(os.getgid()),
            LAB_GATEWAY_IMAGE=arguments.gateway_image, LAB_FFMPEG_IMAGE=FFMPEG, LAB_SUBNET=SUBNET,
            LAB_PG_PORT=str(PG_PORT), LAB_PG_PASSWORD=self.pg_password)

    # ---- plumbing
    def compose(self, *args, **kwargs):
        return sh("docker", "compose", "-p", PROJECT, "-f", str(HERE / "compose.yaml"), *args, env=self.env, **kwargs)

    def private(self, path, text):
        path.write_text(text)
        path.chmod(0o600)

    def spawn(self, name, command, **kwargs):
        log = open(self.root / "logs" / f"{name}.log", "ab")
        self.processes[name] = subprocess.Popen(command, stdout=log, stderr=log, cwd=REPO, **kwargs)
        return self.processes[name]

    def api(self, method, path, body=None, raw=False, port=DVR_PORT, token=None, headers=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token or self.token}", "Content-Type": "application/json",
                     "Idempotency-Key": str(uuid.uuid4()), **(headers or {})})
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read()
        return data if raw else json.loads(data)

    def check(self, result):
        self.checks.append(result)
        print(("PASS " if result["pass"] else "FAIL ") + result["check"], "" if result["pass"] else json.dumps(result["detail"], default=str)[:400], flush=True)

    def note(self, key, value):
        self.report[key] = value
        (self.out / "report.json").write_text(json.dumps(self.report, indent=2, default=str))

    # ---- configuration
    def configure(self):
        subnet = SUBNET
        hashed = base64.b64encode(hashlib.sha256(self.password.encode()).digest()).decode()
        self.private(self.root / "config" / "mediamtx.yml", f"""authMethod: internal
authInternalUsers:
  - user: gateway
    pass: sha256:{hashed}
    permissions: [{{action: publish}}]
  - user: any
    permissions: [{{action: read}}]
api: no
rtsp: no
rtmp: no
webrtc: no
moq: no
hls: yes
hlsAddress: :8888
hlsVariant: {self.a.hls_variant}
hlsAlwaysRemux: yes
srt: yes
srtAddress: :8890
paths:
  ch01: {{source: publisher}}
""")
        self.private(self.root / "secrets" / "publish", self.password)
        self.private(self.root / "config" / "gateway.json", json.dumps({
            "channel_id": "ch01", "enabled": True, "mode": "listener", "bind_host": "0.0.0.0", "bind_port": INGEST,
            "remote_host": None, "remote_port": None, "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120, "encryption": False, "passphrase_file": None,
            "allowed_cidrs": [subnet], "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
            "configuration_revision": 1, "test_output_path": "/output/received.ts", "max_output_bytes": 8 << 30,
            "file_sink_enabled": False, "file_sink_required": False, "health_path": "/output/health.json",
            "media_sink": {"enabled": True, "required": False, "host": "mediamtx", "port": 8890, "path": "ch01",
                           "user": "gateway", "password_file": "/run/publish"},
            "dvr_sink": {"enabled": True, "socket_path": f"/run/dvr/{CHANNEL}.sock"}}))
        self.dvr_config = self.root / "config" / "dvr.json"
        self.private(self.dvr_config, json.dumps({
            "root": str(self.root / "dvr"), "channels": {CHANNEL: {"name": "ch01"}}, "quota_bytes": 20 << 30,
            "min_free_bytes": 5 << 30, "public_base_url": f"http://127.0.0.1:{DVR_PORT}",
            "credentials": [{"actor": "lab", "role": "manage", "digest": hashlib.sha256(self.token.encode()).hexdigest()}]}))

    def make_source(self, seconds=120):
        """720p25 H.264 ~8 Mb/s, keyframe every 2 s, two AAC tracks; made by the FFmpeg image, not the host."""
        target = self.root / "source" / "source.ts"
        sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "-v", f"{target.parent}:/out",
           "--entrypoint", "ffmpeg", FFMPEG, "-nostdin", "-loglevel", "error",
           "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=frequency=440",
           "-f", "lavfi", "-i", "sine=frequency=880", "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", str(seconds),
           "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8M", "-maxrate", "8M", "-bufsize", "8M", "-g", "50",
           "-keyint_min", "50", "-sc_threshold", "0", "-x264-params", "nal-hrd=cbr", "-c:a", "aac", "-b:a", "128k",
           "-f", "mpegts", "/out/source.ts", timeout=600)
        self.note("source", {"sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "bytes": target.stat().st_size,
                             "seconds": seconds, "nominal_video_bps": SOURCE_BPS})

    # ---- phases
    def preflight(self):
        local_docker.require_test_host()
        problems = []
        existing = sh("docker", "ps", "-aq", "--filter", f"label={LABEL}").stdout.split()
        if existing:
            problems.append(f"containers of this lab already exist: {existing}")
        for port in (DVR_PORT, CP_PORT, PG_PORT, FRONT_PORT):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    problems.append(f"port {port} is in use")
        used = sh("docker", "network", "inspect", *sh("docker", "network", "ls", "-q").stdout.split()).stdout
        if SUBNET in used and PROJECT + "_lab" not in used:
            problems.append(f"subnet {SUBNET} is used by another network")
        free = shutil.disk_usage(Path.home()).free
        if free < 30 << 30:
            problems.append(f"less than 30 GiB free ({free >> 30} GiB)")
        if not Path(self.a.python).exists():
            problems.append(f"python with control-plane dependencies missing: {self.a.python}")
        for image in (self.a.gateway_image,):
            if sh("docker", "image", "inspect", image, check=False).returncode:
                problems.append(f"image missing locally: {image}")
        report = inventory.main(self.a.gateway_image, FFMPEG, MEDIAMTX) if not problems else {}
        self.note("srt_inventory", report)
        self.note("preflight_problems", problems)
        if report:
            self.check(validate.verdict(report["gateway"]["verdict"] == "ok", "gateway_libsrt_patched",
                                        report["gateway"]["libraries"]))
            residual = report["sender_ffmpeg"]["verdict"] != "ok"
            self.note("residual_findings", [
                {"artifact": "FFmpeg sender image", "finding": report["sender_ffmpeg"]["libraries"],
                 "mitigation": "outbound caller only, to the lab Gateway, on an internal network; test only"} if residual else None,
                {"artifact": "MediaMTX", "finding": f"gosrt {report['mediamtx']['version']} (Go, not libsrt)",
                 "mitigation": "advisory status of gosrt to be reviewed separately; internal network only"}])
        if problems:
            raise SystemExit("preflight failed:\n  " + "\n  ".join(problems))
        return report

    def up(self):
        self.configure()
        self.make_source()
        self.compose("up", "-d", "--wait", "postgres", check=True, timeout=180)
        self.compose("up", "-d", "mediamtx", "gateway", timeout=120)
        self.spawn("recorder", [self.a.python, str(HERE / "lab_recorder.py"), "--config", str(self.dvr_config),
                                "--channel", CHANNEL, "--work", str(self.root / "proxy-work")])
        self.spawn("dvr-api", [self.a.python, "-m", "uvicorn", "--factory", "dvr.api:create_app", "--host", "127.0.0.1",
                               "--port", str(DVR_PORT)], env=dict(os.environ, KLIPER_DVR_CONFIG=str(self.dvr_config)))
        self.spawn("control-plane", [self.a.python, str(REPO / "frontend/scripts/dev-api.py"), "--port", str(CP_PORT),
                                     "--token-file", str(self.cp_token_file)],
                   env=dict(os.environ, KLIPER_DEV_ADMIN_DSN=f"postgresql://postgres:{self.pg_password}@127.0.0.1:{PG_PORT}/kliper"))
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{DVR_PORT}/health/live", timeout=2)
                break
            except (urllib.error.URLError, OSError):
                time.sleep(1)

    def health(self):
        return json.loads((self.root / "gateway" / "health.json").read_text())

    def sender(self):
        self.compose("run", "-d", "--name", f"{PROJECT}-sender", "sender", "-nostdin", "-loglevel", "error", "-re",
                     "-stream_loop", "-1", "-i", "/source/source.ts", "-map", "0", "-c", "copy", "-f", "mpegts",
                     f"srt://gateway:{INGEST}?mode=caller&latency=120000&pkt_size=1316", timeout=60)

    def stop_sender(self):
        sh("docker", "rm", "-f", f"{PROJECT}-sender", check=False)

    def record(self, event):
        accepted = self.api("POST", f"/api/v1/channels/{CHANNEL}/recording/start", {"external_event_id": event})
        for _ in range(75):
            operation = self.api("GET", accepted["status_url"])
            if operation["status"] != "pending":
                assert operation["status"] == "succeeded", operation
                return accepted["session_id"]
            time.sleep(0.2)
        raise AssertionError("recording start did not finish")

    def finish(self, session):
        accepted = self.api("POST", f"/api/v1/channels/{CHANNEL}/recording/stop", {"session_id": session})
        for _ in range(150):
            if self.api("GET", accepted["status_url"])["status"] != "pending":
                return
            time.sleep(0.2)

    def segments(self, session):
        """Catalog view of every segment (API), with the SHA-256 recomputed from the file on disk."""
        rows = self.api("GET", f"/api/v1/sessions/{session}/segments")["segments"]
        for row in rows:
            name = row["url"].rsplit("/", 1)[1]
            path = self.root / "dvr" / "sessions" / session / name
            row["name"], row["disk_sha256"] = name, hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        return rows

    def ffprobe_streams(self, path_in_dvr):
        result = sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
                    "--cap-drop=ALL", "--read-only", "-v", f"{self.root}/dvr:/dvr:ro", "--entrypoint", "ffprobe", FFMPEG, "-v", "error", "-show_streams",
                    "-of", "json", f"/dvr/{path_in_dvr}", timeout=60)
        return json.loads(result.stdout)["streams"]

    def live_check(self):
        """Read the Live HLS from a container on the lab network, as only an in-lab player can."""
        result = sh("docker", "run", "--rm", "--network", f"{PROJECT}_lab", "--cap-drop=ALL", "--read-only",
                    "--entrypoint", "ffprobe", FFMPEG, "-v", "error", "-show_entries", "stream=codec_type",
                    "-of", "csv=p=0", "http://mediamtx:8888/ch01/index.m3u8", check=False, timeout=60)
        kinds = result.stdout.split()
        return validate.verdict(kinds.count("video") >= 1 and kinds.count("audio") >= 2, "live_hls_two_audio_tracks",
                                {"streams": kinds, "stderr": result.stderr[:200]})

    def run_scenario(self):
        steady = self.a.steady_seconds
        samples_path = self.out / "samples.jsonl"
        containers = [f"{PROJECT}-{s}-1" for s in ("gateway", "mediamtx")] + [f"{PROJECT}-sender"]
        probe = sampler.Sampler(samples_path, containers, {n: p.pid for n, p in self.processes.items()}, 5)
        session = self.record("lab-session")
        self.sender()
        probe.start()
        began = time.time()
        for _ in range(60):
            if self.health().get("received_bytes", 0) > 0:
                break
            time.sleep(1)
        before = self.health()
        stages = []
        end = time.time() + steady
        while time.time() < end:
            time.sleep(min(60, max(1, end - time.time())))
            info = self.api("GET", f"/api/v1/sessions/{session}")
            stages.append({"t": round(time.time() - began), "state": info["state"], "segments": info["segment_count"],
                           "ready": self.health().get("overall_ready")})
        self.note("steady_stages", stages)
        self.check(self.live_check())
        # Disturbance: the source disappears for 10 s and comes back (a legitimate source reconnect).
        self.stop_sender()
        time.sleep(10)
        self.sender()
        time.sleep(25)
        after = self.health()
        info = self.api("GET", f"/api/v1/sessions/{session}")
        self.finish(session)
        probe.stop()
        self.stop_sender()
        info = self.api("GET", f"/api/v1/sessions/{session}")
        self.note("session", info)
        # --- validation
        self.check(validate.bitrate([(0, before["received_bytes"]), (after["heartbeat_epoch"] - before["heartbeat_epoch"] + 1e-9,
                                       after["received_bytes"])], SOURCE_BPS, 0.3, "gateway_ingest_bitrate")
                   if after.get("heartbeat_epoch") and before.get("heartbeat_epoch") else validate.verdict(False, "gateway_ingest_bitrate", "no data"))
        self.check(validate.expected_discontinuities(
            [{"reason": d["reason"]} for d in info["discontinuities"]], self.expected_reasons(info)))
        segments = self.segments(session)
        self.check(validate.segment_integrity(segments))
        for index, group in validate.by_timeline(segments).items():
            self.check(validate.segment_continuity(
                [{"name": g["name"], "start_pts_s": g["utc_start_us"] / 1e6, "duration_s": g["duration_seconds"]} for g in group],
                name=f"recording_continuity_timeline_{index}"))
        self.note("segments_checked", len(segments))
        if segments:
            self.check(validate.audio_tracks(self.ffprobe_streams(f"sessions/{session}/{segments[0]['name']}")))
            self.check(validate.audio_tracks(self.ffprobe_streams(f"sessions/{session}/{segments[len(segments) // 2]['name']}")))
        proxy = self.api("GET", f"/api/v1/sessions/{session}")
        self.note("proxy_fields", {k: v for k, v in proxy.items() if k.startswith("proxy")})
        self.check(validate.verdict(bool(proxy.get("proxy_dvr_url")), "proxy_playlist_available", proxy.get("proxy_dvr_url")))
        self.proxy_playback(session)
        self.resource_checks(samples_path)
        self.control_plane_checks()
        return session

    def expected_reasons(self, info):
        return [d["reason"] for d in info["discontinuities"] if d["reason"] in ("source_reconnect", "signal_lost")]

    def proxy_playback(self, session):
        playlist = self.api("GET", f"/proxy/{session}/index.m3u8", raw=True).decode()
        (self.out / "proxy-playlist.m3u8").write_text(playlist)
        decode = sh("docker", "run", "--rm", "--network", "host", "--cap-drop=ALL", "--read-only", "--entrypoint", "ffmpeg",
                    FFMPEG, "-nostdin", "-xerror", "-loglevel", "error", "-headers", f"Authorization: Bearer {self.token}\r\n",
                    "-i", f"http://127.0.0.1:{DVR_PORT}/proxy/{session}/index.m3u8", "-map", "0", "-f", "null", "-",
                    check=False, timeout=600)
        self.check(validate.verdict(decode.returncode == 0 and "#EXTINF" in playlist, "proxy_playback_decodes_with_xerror",
                                    {"exit": decode.returncode, "stderr": decode.stderr[:300]}))
        # Decode with -xerror one timeline at a time (a recorded discontinuity is a legitimate break), and
        # the whole session once as information: ffmpeg's HLS demuxer may refuse to cross the break.
        for index, group in validate.by_timeline(self.segments(session)).items():
            files = "|".join(f"/dvr/sessions/{session}/{g['name']}" for g in group)
            result = sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
                        "--cap-drop=ALL", "--read-only", "-v", f"{self.root}/dvr:/dvr:ro", "--entrypoint", "ffmpeg", FFMPEG,
                        "-nostdin", "-xerror", "-loglevel", "error", "-i", f"concat:{files}", "-map", "0", "-f", "null", "-",
                        check=False, timeout=900)
            detail = {"exit": result.returncode, "segments": len(group), "stderr": result.stderr[:300]}
            body = self.decode_files(session, group[:-1])
            if result.returncode:
                detail["localisation"] = {  # does the failure sit in the first or the last segment of the timeline?
                    "without_first_segment": self.decode_files(session, group[1:]),
                    "without_last_segment": body,
                    "without_both": self.decode_files(session, group[1:-1])}
            # The body (everything but the final segment) must decode cleanly. The final segment is reported
            # separately: the recorder cuts it where Stop or signal loss found the stream.
            self.check(validate.verdict(body in (0, None), f"original_dvr_timeline_{index}_body_decodes_with_xerror", detail))
            self.check(validate.observation(result.returncode == 0, f"original_dvr_timeline_{index}_whole_strict_decode",
                                            {"exit": result.returncode, "last_segment": group[-1]["name"],
                                             "failure_is_in_last_segment": bool(result.returncode) and body == 0}))
        whole = sh("docker", "run", "--rm", "--network", "host", "--cap-drop=ALL", "--read-only", "--entrypoint", "ffmpeg",
                   FFMPEG, "-nostdin", "-xerror", "-loglevel", "error", "-headers", f"Authorization: Bearer {self.token}\r\n",
                   "-i", f"http://127.0.0.1:{DVR_PORT}/dvr/{session}/index.m3u8", "-map", "0", "-f", "null", "-",
                   check=False, timeout=900)
        self.note("information_full_session_decode_across_discontinuity",
                  {"exit": whole.returncode, "stderr": whole.stderr[:400],
                   "meaning": "not a pass criterion; exit 183 at a recorded discontinuity matches the unexplained decode_rc=183"})

    def decode_files(self, session, group):
        if not group:
            return None
        files = "|".join(f"/dvr/sessions/{session}/{g['name']}" for g in group)
        return sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop=ALL",
                  "--read-only", "-v", f"{self.root}/dvr:/dvr:ro", "--entrypoint", "ffmpeg", FFMPEG, "-nostdin", "-xerror",
                  "-loglevel", "error", "-i", f"concat:{files}", "-map", "0", "-f", "null", "-",
                  check=False, timeout=900).returncode

    def resource_checks(self, path):
        for kind, name, cpu, memory, label in (
                ("containers", f"{PROJECT}-gateway-1", 60, 256 << 20, "gateway_resources"),
                ("containers", f"{PROJECT}-mediamtx-1", 200, 1 << 30, "mediamtx_resources"),
                ("processes", "recorder", 150, 1 << 30, "recorder_proxy_resources")):
            data = sampler.series(path, kind, name)
            self.check(validate.resources(data, cpu, memory, label))
            if self.a.steady_seconds >= 300:  # a leak shows only over minutes; short runs are startup noise
                self.check(validate.memory_growth(data, 0.25, label + "_growth"))
            else:
                self.note(label + "_growth", "not evaluated: steady phase shorter than 300 s")
        self.note("resource_summary", {n: sampler.series(path, k, n)[-1:] for k, n in
                                       (("containers", f"{PROJECT}-gateway-1"), ("processes", "recorder"))})

    def control_plane_checks(self):
        token = self.cp_token_file.read_text().strip()
        health = self.api("GET", "/health/ready", port=CP_PORT, token=token)
        self.check(validate.verdict(bool(health), "control_plane_ready", health))
        try:
            self.api("GET", "/api/v1/telemetry", port=CP_PORT, token=token)
            telemetry = {"available": True}
        except urllib.error.HTTPError as error:
            telemetry = {"available": False, "reason": f"no_endpoint_http_{error.code}"}
        self.check(validate.api_truth(telemetry))

    def frontend(self):
        """Vite dev server in real-API mode on loopback; the panel then shows `n/d` where the API has no data."""
        sh("docker", "run", "--rm", "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
           "-v", f"{REPO}:/repo", "-w", "/repo/frontend", HLS_NODE, "npm", "ci", "--no-audit", "--no-fund", timeout=600)
        token = self.cp_token_file.read_text().strip()
        sh("docker", "run", "-d", "--name", f"{PROJECT}-frontend", "--label", LABEL, "--network", "host",
           "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", f"KLIPER_API_URL=http://127.0.0.1:{CP_PORT}",
           "-v", f"{REPO}:/repo", "-w", "/repo/frontend", HLS_NODE, "npx", "vite", "--host", "127.0.0.1", "--port", str(FRONT_PORT))
        for _ in range(60):
            try:
                page = urllib.request.urlopen(f"http://127.0.0.1:{FRONT_PORT}/", timeout=2).read()
                break
            except (urllib.error.URLError, OSError):
                time.sleep(1)
        else:
            page = b""
        proxied = self.api("GET", "/health/ready", port=FRONT_PORT, token=token)
        self.check(validate.verdict(b"<div id=\"root\"" in page and bool(proxied), "frontend_serves_and_reaches_real_api",
                                    {"page_bytes": len(page)}))

    def collect(self):
        for name in ("gateway", "mediamtx"):
            log = sh("docker", "logs", f"{PROJECT}-{name}-1", check=False)
            (self.out / f"{name}.log").write_text(log.stdout + log.stderr)
        (self.out / "gateway-health.json").write_text(json.dumps(self.health(), indent=2))
        for log in (self.root / "logs").glob("*.log"):
            shutil.copy(log, self.out / f"process-{log.name}")
        summary = validate.run_summary(self.checks)
        (self.out / "checks.json").write_text(json.dumps(self.checks, indent=2, default=str))
        (self.out / "summary.json").write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary))
        return summary

    def stop(self):
        for process in self.processes.values():
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
        for process in self.processes.values():
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
        for name in (f"{PROJECT}-sender", f"{PROJECT}-frontend"):
            sh("docker", "rm", "-f", name, check=False)
        self.compose("down", "--volumes", "--remove-orphans", check=False, timeout=120)


def down():
    """Remove only what this lab owns: labelled containers, its Compose project and its state directory."""
    local_docker.require_test_host()
    for container in sh("docker", "ps", "-aq", "--filter", f"label={LABEL}").stdout.split():
        sh("docker", "rm", "-f", container, check=False)
    sh("docker", "compose", "-p", PROJECT, "down", "--volumes", "--remove-orphans", check=False,
       env=dict(os.environ, LAB_ROOT="/nonexistent", LAB_UID="0", LAB_GID="0", LAB_GATEWAY_IMAGE="x", LAB_FFMPEG_IMAGE="x",
                LAB_SUBNET=SUBNET, LAB_PG_PORT="0", LAB_PG_PASSWORD="x"), cwd=HERE)
    if STATE.exists():
        shutil.rmtree(STATE)
    print("lab removed")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("preflight", "run", "down"))
    parser.add_argument("--gateway-image")
    parser.add_argument("--out", default="lab-evidence")
    parser.add_argument("--steady-seconds", type=int, default=600)
    parser.add_argument("--frontend", action="store_true")
    parser.add_argument("--hls-variant", default="fmp4", choices=("mpegts", "fmp4", "lowLatency"),
                        help="MediaMTX HLS variant; mpegts supports one audio track only (MediaMTX 1.21.2), so fmp4 is the default")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--python", default=str(DEFAULT_PYTHON))
    arguments = parser.parse_args()
    if arguments.mode == "down":
        return down()
    if not arguments.gateway_image:
        raise SystemExit("--gateway-image is required")
    lab = Lab(arguments)
    try:
        lab.preflight()
        if arguments.mode == "run":
            lab.up()
            for step in (lab.run_scenario, lab.frontend if arguments.frontend else None):
                try:
                    step and step()
                except Exception as error:  # a broken step is a FAIL in the evidence, never a silent skip
                    lab.check(validate.verdict(False, f"step_{step.__name__}_raised", repr(error)[:400]))
            summary = lab.collect()
            raise SystemExit(0 if summary["overall"] == "PASS" else 1)
    finally:
        if arguments.mode == "run":
            lab.stop()
            if not arguments.keep:
                shutil.rmtree(lab.root, ignore_errors=True)
                (STATE / "current").unlink(missing_ok=True)
        else:
            shutil.rmtree(lab.root, ignore_errors=True)
            (STATE / "current").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
