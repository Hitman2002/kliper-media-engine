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
sys.path[:0] = [str(REPO), str(REPO / "dev"), str(HERE)]
import local_docker  # noqa: E402
from dev.standalone import inventory, sampler, validate  # noqa: E402

PROJECT = "kliper-standalone-lab"
LABEL = "io.kliper.standalone-lab=1"
# Own FFmpeg image: Alpine 3.24.4 FFmpeg with libsrt 1.5.7 from the pinned recipe (dev/standalone/Dockerfile.ffmpeg).
FFMPEG = "kliper-lab-ffmpeg:1.5.7"
PLAYWRIGHT = "mcr.microsoft.com/playwright:v1.66.0-noble"  # the image frontend/scripts/e2e.sh pins
LEGACY_FFMPEG = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
MEDIAMTX = "bluenviron/mediamtx:1.21.2@sha256:c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
SUBNET, SOURCE_BPS = "172.30.77.0/24", 8_000_000
INGEST, DVR_PORT, CP_PORT, PG_PORT, FRONT_PORT = 11020, 18880, 18081, 15442, 15173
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
        self.last_tail, self.disturbances = {}, {}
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
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                data = response.read()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"{method} {path} -> HTTP {error.code}: {error.read()[:300]!r}") from None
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
        cached = STATE / f"source-{seconds}s-720p25-8m-2aac.ts"  # same synthetic bytes for every run
        if cached.exists():
            shutil.copy(cached, target)
            self.note("source", {"sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "bytes": target.stat().st_size,
                                 "seconds": seconds, "nominal_video_bps": SOURCE_BPS, "cached": True})
            return
        sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "-v", f"{target.parent}:/out",
           "--entrypoint", "ffmpeg", FFMPEG, "-nostdin", "-loglevel", "error",
           "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i", "sine=frequency=440",
           "-f", "lavfi", "-i", "sine=frequency=880", "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", str(seconds),
           "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8M", "-maxrate", "8M", "-bufsize", "8M", "-g", "50",
           "-keyint_min", "50", "-sc_threshold", "0", "-x264-params", "nal-hrd=cbr", "-c:a", "aac", "-b:a", "128k",
           "-f", "mpegts", "/out/source.ts", timeout=600)
        shutil.copy(target, cached)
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
        if not problems and sh("docker", "image", "inspect", FFMPEG, check=False).returncode:
            sh("docker", "build", "-q", "-f", str(HERE / "Dockerfile.ffmpeg"), "-t", FFMPEG, str(REPO / "gateway"), timeout=900)
        report = inventory.main(self.a.gateway_image, FFMPEG, MEDIAMTX) if not problems else {}
        if report:
            report["superseded_sender_image"] = inventory.check_libsrt_image(LEGACY_FFMPEG) if self.a.inventory_legacy else "not scanned"
        self.note("srt_inventory", report)
        self.note("preflight_problems", problems)
        if report:
            self.check(validate.verdict(report["gateway"]["verdict"] == "ok", "gateway_libsrt_patched",
                                        report["gateway"]["libraries"]))
            self.check(validate.verdict(report["sender_ffmpeg"]["verdict"] == "ok", "sender_libsrt_patched",
                                        report["sender_ffmpeg"]["libraries"]))
            self.note("residual_findings", [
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

    # ---- measurements
    def ffmpeg_bytes(self, *arguments, network="none", mounts=()):
        command = ["docker", "run", "--rm", "--network", network, "--user", f"{os.getuid()}:{os.getgid()}",
                   "--cap-drop=ALL", "--read-only", *[x for m in mounts for x in ("-v", m)], "--entrypoint", "ffmpeg",
                   FFMPEG, "-nostdin", "-loglevel", "error", *arguments]
        return subprocess.run(command, capture_output=True, timeout=300)

    def tone(self, source, track, **kwargs):
        """Dominant frequency (Hz) of audio track `track` of `source`, from 4 s of mono PCM at 8 kHz."""
        result = self.ffmpeg_bytes("-i", source, "-map", f"0:a:{track}", "-t", "4", "-ac", "1", "-ar", "8000",
                                   "-f", "s16le", "-", **kwargs)
        return validate.tone_hz(result.stdout, 8000), result.stderr.decode()[:200]

    def audio_identity(self, session, label):
        """Track 0 must be the 440 Hz source tone and track 1 the 880 Hz one, on every path a viewer can take."""
        paths = {
            "source": dict(source="/source/source.ts", mounts=(f"{self.root}/source:/source:ro",)),
            "original_dvr": dict(source=f"concat:/dvr/sessions/{session}/seg_00000003.ts|/dvr/sessions/{session}/seg_00000004.ts"
                                        f"|/dvr/sessions/{session}/seg_00000005.ts", mounts=(f"{self.root}/dvr:/dvr:ro",)),
            "proxy": dict(source=f"http://127.0.0.1:{DVR_PORT}/proxy/{session}/index.m3u8", network="host"),
            "live_hls": dict(source=f"http://mediamtx:8888/ch01/index.m3u8", network=f"{PROJECT}_lab"),
        }
        found = {}
        for name, spec in paths.items():
            source = spec.pop("source")
            if name == "proxy":
                spec["mounts"] = ()
                source = source  # authorised through the header below
            frequencies = []
            for track in (0, 1):
                if name == "proxy":
                    result = self.ffmpeg_bytes("-headers", f"Authorization: Bearer {self.token}\r\n", "-i", source,
                                               "-map", f"0:a:{track}", "-t", "4", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
                                               network="host")
                    frequencies.append(validate.tone_hz(result.stdout, 8000))
                else:
                    frequencies.append(self.tone(source, track, **spec)[0])
            found[name] = frequencies
        self.check(validate.audio_identity(found, (440, 880), label))
        return found

    def capture_live_playlists(self):
        """The Live playlists exactly as a player receives them (master and media), for the evidence."""
        def fetch(url):
            return sh("docker", "run", "--rm", "--network", f"{PROJECT}_lab", "--user", f"{os.getuid()}:{os.getgid()}",
                      "--cap-drop=ALL", "--read-only", "--entrypoint", "wget", FFMPEG, "-qO-", url, check=False,
                      timeout=30).stdout
        master = fetch("http://mediamtx:8888/ch01/index.m3u8")
        (self.out / "live-master.m3u8").write_text(master)
        references = [line for line in master.splitlines() if line and not line.startswith("#")]
        references += [part.split('URI="')[1].split('"')[0] for part in master.splitlines() if 'URI="' in part]
        for number, reference in enumerate(dict.fromkeys(references)):
            if reference.endswith(".m3u8"):
                (self.out / f"live-media-{number}.m3u8").write_text(fetch(f"http://mediamtx:8888/ch01/{reference}"))
        return master

    def player_probe(self, url, label, network=None):
        """Play `url` with the panel's own player build (hls.js, full build) in the pinned Playwright Chromium."""
        if not (REPO / "frontend/node_modules/hls.js/dist/hls.min.js").exists():
            return validate.observation(False, label, "frontend/node_modules missing: run with --frontend once or npm ci")
        result = sh("docker", "run", "--rm", "--network", network or f"{PROJECT}_lab", "--ipc", "host", "--user",
                    f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", f"PROBE_URL={url}", "-e", "PROBE_SECONDS=12",
                    "-v", f"{REPO}:/repo:ro", PLAYWRIGHT, "node", "/repo/dev/standalone/player_probe.js", check=False, timeout=180)
        try:
            data = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            data = {"error": "no result", "stderr": result.stderr[:200]}
        (self.out / f"{label}.json").write_text(json.dumps(data, indent=1))
        return data

    def tail_diagnosis(self, session, segments):
        """Is the last segment of each timeline cut inside a PES packet? (reads the stored files only)"""
        import diagnose_tail
        last = {}
        for row in segments:
            last[row["discontinuity_index"]] = row
        found = {}
        for index, row in sorted(last.items()):
            report = diagnose_tail.analyse(str(self.root / "dvr" / "sessions" / session / row["name"]))
            incomplete = {pid: stream["last_pes"] for pid, stream in report["streams"].items()
                          if "last_pes" in stream and (not stream["last_pes"]["complete"] or stream["last_pes"].get("probably_cut"))}
            alone = {name: self.decode_files(session, [row], stream)
                     for name, stream in (("video0", "0:v:0"), ("audio0", "0:a:0"), ("audio1", "0:a:1"), ("all", "0"))}
            found[index] = {"segment": row["name"], "bytes": report["bytes"], "incomplete_pes": incomplete,
                            "strict_decode_of_this_segment_alone_by_stream": alone,
                            "continuation_before_first_pes": {pid: stream["continuation_packets_before_first_pes"]
                                                              for pid, stream in report["streams"].items()}}
        (self.out / "tail-diagnosis.json").write_text(json.dumps(found, indent=1))
        return found

    def proxy_extinf(self, session):
        """Number of stored proxy segments (the playlist itself is a rolling window and does not grow)."""
        listing = self.api("GET", f"/api/v1/sessions/{session}/proxy/segments")
        rows = listing if isinstance(listing, list) else listing.get("segments", [])
        return len(rows)

    def wait_recording(self, session, previous, seconds=40):
        """After a disturbance the session must be recording again and storing new segments."""
        end = time.time() + seconds
        while time.time() < end:
            info = self.api("GET", f"/api/v1/sessions/{session}")
            if info["state"] == "recording" and info["segment_count"] > previous:
                return info
            time.sleep(1)
        return self.api("GET", f"/api/v1/sessions/{session}")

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
        stages, end = [], time.time() + steady
        while time.time() < end:
            time.sleep(min(60, max(1, end - time.time())))
            info = self.api("GET", f"/api/v1/sessions/{session}")
            stages.append({"t": round(time.time() - began), "state": info["state"], "segments": info["segment_count"],
                           "ready": self.health().get("overall_ready"), "proxy_extinf": self.proxy_extinf(session)})
        self.note("steady_stages", stages)
        steady_health = self.health()
        # Playback while recording: the early part must replay cleanly and the playlist may only grow.
        early = self.api("GET", f"/dvr/{session}/index.m3u8", raw=True).decode()
        replay = sh("docker", "run", "--rm", "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop=ALL",
                    "--read-only", "--entrypoint", "ffmpeg", FFMPEG, "-nostdin", "-xerror", "-loglevel", "error", "-headers",
                    f"Authorization: Bearer {self.token}\r\n", "-i", f"http://127.0.0.1:{DVR_PORT}/dvr/{session}/index.m3u8",
                    "-t", "8", "-map", "0", "-f", "null", "-", check=False, timeout=120)
        later = self.api("GET", f"/dvr/{session}/index.m3u8", raw=True).decode()
        self.check(validate.verdict(replay.returncode == 0 and later.startswith(early) and "#EXT-X-ENDLIST" not in later,
                                    "original_replay_while_recording",
                                    {"exit": replay.returncode, "playlist_only_appended": later.startswith(early),
                                     "stderr": replay.stderr[:200]}))
        self.check(self.live_check())
        self.capture_live_playlists()
        probe_result = self.player_probe(f"http://mediamtx:8888/ch01/index.m3u8", "panel_player_live")
        if "video" in probe_result:
            tones = probe_result["audible_distinct_hz"]
            self.check(validate.observation(probe_result["video"]["width"] > 0 and probe_result["video"]["currentTime"] > 3,
                                            "panel_player_plays_live_video", probe_result["video"]))
            per_track = {t["name"]: t["audible_hz"] for t in probe_result["tracks"]}
            distinct = [next((h for h in t["audible_hz"] if min(abs(h - 440), abs(h - 880)) <= 40), None)
                        for t in probe_result["tracks"]]
            ok = (probe_result["player_audio_tracks"] >= 2 and len(distinct) >= 2 and None not in distinct
                  and any(abs(h - 440) <= 40 for h in distinct) and any(abs(h - 880) <= 40 for h in distinct))
            # Decided by the owner: Live must offer both tracks through the full hls.js and an operator choice.
            self.check(validate.observation(ok, "panel_player_each_audio_track_selectable_and_audible",
                                            {"player_audio_tracks": probe_result["player_audio_tracks"], "per_track_hz": per_track,
                                             "errors": probe_result["errors"][:5]}))
        else:
            self.check(validate.observation(False, "panel_player_plays_live_video", probe_result))
        self.audio_identity(session, "audio_track_identity_live_original_proxy")

        def disturb(name, action, wait_seconds, proxy_blocking=True):
            counted = self.api("GET", f"/api/v1/sessions/{session}")
            extinf = self.proxy_extinf(session)
            action()
            info = self.wait_recording(session, counted["segment_count"], wait_seconds)
            reasons = [d["reason"] for d in info["discontinuities"]][len(counted["discontinuities"]):]
            self.disturbances[name] = {"new_discontinuities": reasons, "segments_before": counted["segment_count"],
                                       "segments_after": info["segment_count"], "state": info["state"]}
            self.check(validate.verdict(info["state"] == "recording" and info["segment_count"] > counted["segment_count"],
                                        f"recovery_{name}_recording_resumes", self.disturbances[name]))
            grown, deadline = self.proxy_extinf(session), time.time() + 45  # the Proxy follows the recorder, with its own delay
            while grown <= extinf and time.time() < deadline:
                time.sleep(2)
                grown = self.proxy_extinf(session)
            decide = validate.verdict if proxy_blocking else validate.observation
            self.check(decide(grown > extinf, f"recovery_{name}_proxy_resumes",
                                        {"proxy_segments_before": extinf, "proxy_segments_after": grown,
                                         "waited_s": round(45 - max(0, deadline - time.time()))}))
            return reasons

        self.disturbances = {}

        def source_outage():
            self.stop_sender()
            time.sleep(10)
            self.sender()

        def recorder_restart():
            self.processes["recorder"].kill()
            self.processes["recorder"].wait()
            time.sleep(3)
            self.spawn("recorder", [self.a.python, str(HERE / "lab_recorder.py"), "--config", str(self.dvr_config),
                                    "--channel", CHANNEL, "--work", str(self.root / "proxy-work")])

        def gateway_restart():
            self.stop_sender()
            sh("docker", "restart", f"{PROJECT}-gateway-1", timeout=60)
            time.sleep(4)
            self.sender()

        if not self.a.skip_disturbances:
            disturb("source_outage", source_outage, 40)
            disturb("gateway_restart", gateway_restart, 50)
            # Last, and the Proxy part is an observation: by design (dvr/segmenter.py `_switch`) a session that already had a
            # feed in an earlier recorder run gets none after a recorder restart; the evidence says so ("no proxy feed").
            # The Original DVR session resumes; Proxy continues only in a new session.
            disturb("recorder_restart", recorder_restart, 40, proxy_blocking=False)
        time.sleep(10)
        after = self.health()
        self.finish(session)
        probe.stop()
        self.stop_sender()
        info = self.api("GET", f"/api/v1/sessions/{session}")
        self.note("session", info)
        self.note("disturbances", self.disturbances)
        # --- validation
        window = steady_health.get("heartbeat_epoch"), before.get("heartbeat_epoch")
        self.check(validate.bitrate([(0, before["received_bytes"]), (steady_health["heartbeat_epoch"] - before["heartbeat_epoch"] + 1e-9,
                                       steady_health["received_bytes"])], SOURCE_BPS, 0.3, "gateway_ingest_bitrate_steady_phase")
                   if all(window) else validate.verdict(False, "gateway_ingest_bitrate_steady_phase", "no data"))
        self.check(validate.expected_discontinuities(
            [{"reason": d["reason"]} for d in info["discontinuities"]],
            must_include=() if self.a.skip_disturbances else self.INJECTED_REASONS))
        self.check(validate.verdict(
            all(self.disturbances[n]["new_discontinuities"] for n in self.disturbances), "every_disturbance_is_recorded",
            {n: d["new_discontinuities"] for n, d in self.disturbances.items()}))
        segments = self.segments(session)
        self.check(validate.segment_integrity(segments))
        for index, group in validate.by_timeline(segments).items():
            self.check(validate.segment_continuity(
                [{"name": g["name"], "start_pts_s": g["utc_start_us"] / 1e6, "duration_s": g["duration_seconds"]} for g in group],
                name=f"recording_continuity_timeline_{index}"))
        self.note("segments_checked", len(segments))
        self.note("tail_diagnosis", self.tail_diagnosis(session, segments))
        if segments:
            self.check(validate.audio_tracks(self.ffprobe_streams(f"sessions/{session}/{segments[0]['name']}")))
            self.check(validate.audio_tracks(self.ffprobe_streams(f"sessions/{session}/{segments[len(segments) // 2]['name']}")))
        proxy = self.api("GET", f"/api/v1/sessions/{session}")
        self.note("proxy_fields", {k: v for k, v in proxy.items() if k.startswith("proxy")})
        self.check(validate.verdict(bool(proxy.get("proxy_dvr_url")), "proxy_playlist_available", proxy.get("proxy_dvr_url")))
        failed = [r for r in proxy.get("proxy_loss_evidence", {}).get("ranges", []) if r.get("reason") == "observer_failed"]
        self.check(validate.verdict(not failed, "proxy_feed_never_dropped_by_recorder", {
            "observer_failed_ranges": failed, "reliability": proxy.get("proxy_loss_evidence", {}).get("reliability"),
            "reasons": proxy.get("proxy_loss_evidence", {}).get("reasons")}))
        self.proxy_playback(session)
        self.resource_checks(samples_path)
        self.control_plane_checks()
        return session

    # Reasons the DVR records for what this scenario injects (observed names; see docs/standalone-lab.md).
    INJECTED_REASONS = ("signal_lost", "recorder_restart")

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
        all_segments = self.segments(session)
        self.last_tail = self.tail_diagnosis(session, all_segments)
        for index, group in validate.by_timeline(all_segments).items():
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
                                             "failure_is_in_last_segment": bool(result.returncode) and body == 0,
                                             "cut_inside_pes": self.last_tail.get(index, {}).get("incomplete_pes"),
                                             "strict_decode_of_last_segment_by_stream":
                                                 self.last_tail.get(index, {}).get("strict_decode_of_this_segment_alone_by_stream"),
                                             "stderr": result.stderr[:300]}))
        whole = sh("docker", "run", "--rm", "--network", "host", "--cap-drop=ALL", "--read-only", "--entrypoint", "ffmpeg",
                   FFMPEG, "-nostdin", "-xerror", "-loglevel", "error", "-headers", f"Authorization: Bearer {self.token}\r\n",
                   "-i", f"http://127.0.0.1:{DVR_PORT}/dvr/{session}/index.m3u8", "-map", "0", "-f", "null", "-",
                   check=False, timeout=900)
        self.note("information_full_session_decode_across_discontinuity",
                  {"exit": whole.returncode, "stderr": whole.stderr[:400],
                   "meaning": "not a pass criterion; exit 183 at a recorded discontinuity matches the unexplained decode_rc=183"})

    def decode_files(self, session, group, stream="0"):
        if not group:
            return None
        files = "|".join(f"/dvr/sessions/{session}/{g['name']}" for g in group)
        return sh("docker", "run", "--rm", "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}", "--cap-drop=ALL",
                  "--read-only", "-v", f"{self.root}/dvr:/dvr:ro", "--entrypoint", "ffmpeg", FFMPEG, "-nostdin", "-xerror",
                  "-loglevel", "error", "-i", f"concat:{files}", "-map", stream, "-f", "null", "-",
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
        """The real Control Plane: it must be ready, and its telemetry must say plainly that no source is connected."""
        token = self.cp_token_file.read_text().strip()
        health = self.api("GET", "/health/ready", port=CP_PORT, token=token)
        self.check(validate.verdict(bool(health), "control_plane_ready", health))
        # Local mode of the Control Plane accepts only a loopback bind and UDP 12020-12029: not what this lab's Gateway uses.
        created = self.api("POST", "/api/v1/channels", {"name": "lab", "slot": 1, "mode": "listener", "bind_host": "127.0.0.1",
                                                          "bind_port": 12020},
                           port=CP_PORT, token=token)
        telemetry = self.api("GET", f"/api/v1/channels/{created['id']}/telemetry", port=CP_PORT, token=token)
        self.note("control_plane_telemetry", telemetry)
        self.note("identity_mapping", {"control_plane_channel_id": created["id"], "gateway_channel_id": "ch01",
                                       "dvr_channel_id": CHANNEL,
                                       "control_plane_bind": "127.0.0.1:12020 (local mode rule)", "gateway_bind": f"0.0.0.0:{INGEST} on the lab network",
                                       "linked_by": "nothing: three unrelated identifiers (see docs/standalone-lab-integration-gaps.md)"})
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
    parser.add_argument("--skip-disturbances", action="store_true", help="steady recording then Stop only (targeted reproductions)")
    parser.add_argument("--inventory-legacy", action="store_true", help="also scan the superseded bluenviron FFmpeg image")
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
