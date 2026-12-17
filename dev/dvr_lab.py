#!/usr/bin/env python3
"""Isolated loopback DVR runs with the real gateway and synthetic SRT sources.

    python3 dev/dvr_lab.py scenario             # one channel: the DVR acceptance story
    python3 dev/dvr_lab.py capacity [--no-dvr]  # ten channels: resources and Live effect

Needs the image kliper-gateway:dvr-dev, host ffmpeg with SRT, and the control
plane Python packages. Containers are named kliper-dvr-lab-*; only those and the
processes started here are stopped. Evidence is written under --out.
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
import subprocess
import sys
import time
import urllib.request
import uuid

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "dev")]
import local_docker  # noqa: E402
from dvr import mpegts  # noqa: E402

GATEWAY = "kliper-gateway:dvr-dev"
MEDIAMTX = (
    "bluenviron/mediamtx:1.21.2@sha256:"
    "c7540465f868a02652118bea5a0daab12a29ac0f6cb8485abd535939ecddf886"
)
INGEST, API_PORT, MTX_SRT, MTX_HLS = 12030, 18880, 18891, 18892
PREFIX = "kliper-dvr-lab"


class Lab:
    def __init__(self, channels: int, out: Path, dvr: bool, file_sink: bool):
        self.out = out
        out.mkdir(parents=True, exist_ok=True)
        # Short path: a Unix socket address is limited to 107 bytes.
        self.root = Path.home() / ".cache" / PREFIX / uuid.uuid4().hex[:8]
        self.dvr, self.file_sink = dvr, file_sink
        self.processes, self.containers = [], []
        self.token = secrets.token_hex(24)
        self.password = secrets.token_hex(24)
        self.channels = [str(uuid.uuid4()) for _ in range(channels)]
        self.recorders = {}
        for directory in ("dvr/run", "secrets", "config", "logs"):
            (self.root / directory).mkdir(parents=True, mode=0o700)
        self.config = self.root / "config" / "dvr.json"
        self.private(
            self.config,
            json.dumps(
                {
                    "root": str(self.root / "dvr"),
                    "channels": {
                        c: {"name": f"ch{i + 1:02d}"}
                        for i, c in enumerate(self.channels)
                    },
                    "quota_bytes": 20 << 30,
                    "min_free_bytes": 5 << 30,
                    "archive_root": str(self.root / "archive"),
                    "public_base_url": f"http://127.0.0.1:{API_PORT}",
                    "credentials": [
                        {
                            "actor": "lab",
                            "role": "manage",
                            "digest": hashlib.sha256(self.token.encode()).hexdigest(),
                        }
                    ],
                }
            ),
        )
        self.private(self.root / "secrets" / "publish", self.password)

    @staticmethod
    def private(path: Path, text: str):
        path.write_text(text)
        path.chmod(0o600)

    def spawn(self, name, command, **kwargs):
        log = open(self.root / "logs" / f"{name}.log", "ab")
        process = subprocess.Popen(command, stdout=log, stderr=log, cwd=REPO, **kwargs)
        self.processes.append(process)
        return process

    def docker(self, name, *arguments):
        name = f"{PREFIX}-{name}"
        subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                name,
                "--label",
                "io.kliper.dvr-lab=1",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                *arguments,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=60,
        )
        self.containers.append(name)

    def start_recorder(self, channel):
        self.recorders[channel] = self.spawn(
            f"recorder-{self.channels.index(channel) + 1}",
            [
                sys.executable,
                "-m",
                "dvr.recorder",
                "--config",
                str(self.config),
                "--channel",
                channel,
            ],
        )

    def start(self):
        paths = "".join(
            f"  ch{i + 1:02d}: {{source: publisher}}\n"
            for i in range(len(self.channels))
        )
        hashed = base64.b64encode(
            hashlib.sha256(self.password.encode()).digest()
        ).decode()
        media = self.root / "config" / "mediamtx.yml"
        self.private(
            media,
            f"""authMethod: internal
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
hlsVariant: mpegts
hlsAlwaysRemux: yes
srt: yes
srtAddress: :8890
paths:
{paths}""",
        )
        self.docker(
            "mtx",
            "--cpus=2",
            "--memory=1g",
            "-p",
            f"127.0.0.1:{MTX_SRT}:8890/udp",
            "-p",
            f"127.0.0.1:{MTX_HLS}:8888",
            "-v",
            f"{media}:/mediamtx.yml:ro",
            MEDIAMTX,
            "/mediamtx.yml",
        )
        if self.dvr:
            for channel in self.channels:
                self.start_recorder(channel)
            self.spawn(
                "api",
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "--factory",
                    "dvr.api:create_app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(API_PORT),
                ],
                env=dict(os.environ, KLIPER_DVR_CONFIG=str(self.config)),
            )
            self.spawn(
                "archiver",
                [sys.executable, "-m", "dvr.archiver", "--config", str(self.config)],
            )
        for i, channel in enumerate(self.channels):
            output = self.root / f"gw{i + 1}"
            output.mkdir(mode=0o700)
            config = {
                "channel_id": f"ch{i + 1:02d}",
                "enabled": True,
                "mode": "listener",
                "bind_host": "127.0.0.1",
                "bind_port": INGEST + i,
                "remote_host": None,
                "remote_port": None,
                "stream_id_policy": "disabled",
                "expected_stream_id": None,
                "outgoing_stream_id": None,
                "latency_ms": 120,
                "encryption": False,
                "passphrase_file": None,
                "allowed_cidrs": ["127.0.0.1/32"],
                "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
                "configuration_revision": 1,
                "test_output_path": "/output/received.ts",
                "max_output_bytes": 8 << 30,
                "file_sink_enabled": self.file_sink,
                "file_sink_required": False,
                "health_path": "/output/health.json",
                "media_sink": {
                    "enabled": True,
                    "required": False,
                    "host": "127.0.0.1",
                    "port": MTX_SRT,
                    "path": f"ch{i + 1:02d}",
                    "user": "gateway",
                    "password_file": "/run/publish",
                },
                "dvr_sink": {
                    "enabled": self.dvr,
                    "socket_path": f"/run/dvr/{channel}.sock",
                },
            }
            path = self.root / "config" / f"gw{i + 1}.json"
            self.private(path, json.dumps(config))
            self.docker(
                f"gw{i + 1}",
                "--network=host",
                "--cpus=0.5",
                "--memory=256m",
                "-v",
                f"{path}:/config/channel.json:ro",
                "-v",
                f"{output}:/output",
                "-v",
                f"{self.root}/secrets/publish:/run/publish:ro",
                "-v",
                f"{self.root}/dvr/run:/run/dvr",
                GATEWAY,
            )
        time.sleep(3)

    def stop(self):
        for process in self.processes:
            if process.poll() is None:
                process.send_signal(signal.SIGCONT)
                process.terminate()
        for process in self.processes:
            try:
                process.wait(15)
            except subprocess.TimeoutExpired:
                process.kill()
        for name in reversed(self.containers):
            logs = subprocess.run(
                ["docker", "logs", name], capture_output=True, timeout=30
            )
            (self.root / "logs" / f"{name}.log").write_bytes(logs.stdout + logs.stderr)
            subprocess.run(
                ["docker", "stop", "-t", "7", name], capture_output=True, timeout=60
            )
            subprocess.run(["docker", "rm", name], capture_output=True, timeout=60)

    def health(self, number=1):
        return json.loads((self.root / f"gw{number}" / "health.json").read_text())

    def sender(self, source: Path, number=1):
        return self.spawn(
            f"sender-{number}",
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-re",
                "-stream_loop",
                "-1",
                "-i",
                str(source),
                "-map",
                "0",
                "-c",
                "copy",
                "-f",
                "mpegts",
                f"srt://127.0.0.1:{INGEST + number - 1}?mode=caller&latency=120000&pkt_size=1316",
            ],
        )

    # API

    def api(self, method, path, body=None, raw=False):
        request = urllib.request.Request(
            f"http://127.0.0.1:{API_PORT}{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Idempotency-Key": str(uuid.uuid4()),
            },
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            data = response.read()
        return data if raw else json.loads(data)

    def wait_operation(self, accepted, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            operation = self.api("GET", accepted["status_url"])
            if operation["status"] != "pending":
                return operation
            time.sleep(0.2)
        raise AssertionError("operation did not finish")

    def record(self, channel, event):
        accepted = self.api(
            "POST",
            f"/api/v1/channels/{channel}/recording/start",
            {"external_event_id": event},
        )
        assert self.wait_operation(accepted)["status"] == "succeeded"
        return accepted["session_id"]

    def finish(self, channel, session):
        accepted = self.api(
            "POST",
            f"/api/v1/channels/{channel}/recording/stop",
            {"session_id": session},
        )
        assert self.wait_operation(accepted)["status"] == "succeeded"

    def session(self, session):
        return self.api("GET", f"/api/v1/sessions/{session}")

    def ffmpeg_read(self, session, *output, start=0):
        """Play the DVR playlist over HTTP, as a player would."""
        return subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-headers",
                f"Authorization: Bearer {self.token}\r\n",
                "-live_start_index",
                str(start),
                "-i",
                f"http://127.0.0.1:{API_PORT}/dvr/{session}/index.m3u8",
                *output,
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )


def make_source(path: Path, seconds: int):
    """720p25 H.264 about 8 Mb/s, a keyframe every 2 s, two AAC tracks."""
    if path.exists():
        return
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=1280x720:rate=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-map",
            "2:a",
            "-t",
            str(seconds),
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-b:v",
            "8M",
            "-maxrate",
            "8M",
            "-bufsize",
            "8M",
            "-g",
            "50",
            "-keyint_min",
            "50",
            "-sc_threshold",
            "0",
            "-x264-params",
            "nal-hrd=cbr",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-f",
            "mpegts",
            str(path) + ".tmp",
        ],
        check=True,
        timeout=600,
    )
    os.rename(str(path) + ".tmp", path)


def media_only(data: bytes) -> bytes:
    """Drop PSI and null packets; what remains must be identical to the source."""
    program, keep = mpegts.Program(), []
    for offset in range(0, len(data) - 187, 188):
        packet = data[offset : offset + 188]
        pid = mpegts.pid_of(packet)
        if program.is_table(pid):
            program.observe(packet)
        elif pid in program.streams:
            keep.append(packet)
    return b"".join(keep)


def directory_hashes(path: Path):
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(path.iterdir())
    }


def scenario(lab: Lab, source: Path):
    report, channel = {}, lab.channels[0]
    recorder_dir = lab.root / "dvr" / "sessions"

    def note(key, value):
        report[key] = value
        print(f"{key}: {json.dumps(value)}", flush=True)

    first = lab.record(channel, "match-a")
    sender = lab.sender(source)
    time.sleep(20)

    # Watch an earlier part while recording continues.
    early = lab.api("GET", f"/dvr/{first}/index.m3u8", raw=True).decode()
    (lab.out / "playlist-recording.m3u8").write_text(early)
    before = lab.session(first)
    began = time.monotonic()
    read = lab.ffmpeg_read(first, "-t", "10", "-f", "null", "-")
    frame = lab.ffmpeg_read(
        first, "-ss", "4", "-frames:v", "1", str(lab.out / "dvr-early-frame.png")
    )
    time.sleep(4)
    after = lab.session(first)
    later = lab.api("GET", f"/dvr/{first}/index.m3u8", raw=True).decode()
    note(
        "replay_while_recording",
        {
            "reader_exit": read.returncode,
            "reader_errors": read.stderr.strip()[:300],
            "frame_exit": frame.returncode,
            "read_seconds": round(time.monotonic() - began - 4, 1),
            "segments_before": before["segment_count"],
            "segments_after": after["segment_count"],
            "state": after["state"],
            "playlist_only_appended": later.startswith(early),
            "endlist_while_recording": "#EXT-X-ENDLIST" in later,
        },
    )

    sender.kill()
    sender.wait()
    time.sleep(9)
    sender = lab.sender(source)
    time.sleep(12)
    note(
        "after_source_reconnect",
        [d["reason"] for d in lab.session(first)["discontinuities"]],
    )

    lab.recorders[channel].kill()
    lab.recorders[channel].wait()
    time.sleep(3)
    lab.start_recorder(channel)
    time.sleep(12)
    note(
        "after_recorder_kill",
        [d["reason"] for d in lab.session(first)["discontinuities"]],
    )

    # A recorder that cannot write (stopped, as on a hung disk).
    h0 = lab.health()
    lab.recorders[channel].send_signal(signal.SIGSTOP)
    time.sleep(15)
    h1 = lab.health()
    lab.recorders[channel].send_signal(signal.SIGCONT)
    time.sleep(10)
    note(
        "stalled_recorder",
        {
            "seconds": 15,
            "dvr_dropped_bytes": h1["sinks"]["dvr"]["dropped_bytes"],
            "ingest_bytes_during_stall": h1["received_bytes"] - h0["received_bytes"],
            "media_sent_during_stall": h1["sinks"]["media"]["sent_bytes"]
            - h0["sinks"]["media"]["sent_bytes"],
            "media_dropped_bytes": h1["sinks"]["media"]["dropped_bytes"],
            "file_dropped_bytes": h1["sinks"]["file"]["dropped_bytes"],
            "gateway_ready": h1["overall_ready"],
            "reasons": [d["reason"] for d in lab.session(first)["discontinuities"]],
        },
    )

    # Session A ends, B starts on the same channel while the signal continues.
    lab.finish(channel, first)
    frozen = directory_hashes(recorder_dir / first)
    second = lab.record(channel, "match-b")
    time.sleep(20)
    lab.finish(channel, second)
    final = lab.api("GET", f"/dvr/{first}/index.m3u8", raw=True).decode()
    (lab.out / "playlist-final.m3u8").write_text(final)
    (lab.out / "playlist-session-b.m3u8").write_bytes(
        lab.api("GET", f"/dvr/{second}/index.m3u8", raw=True)
    )
    decode = lab.ffmpeg_read(first, "-map", "0", "-f", "null", "-")
    note(
        "session_a",
        {
            **{
                k: lab.session(first)[k]
                for k in (
                    "state",
                    "segment_count",
                    "duration_seconds",
                    "size_bytes",
                    "has_gaps",
                )
            },
            "unchanged_after_session_b": directory_hashes(recorder_dir / first)
            == frozen,
            "endlist": final.endswith("#EXT-X-ENDLIST\n"),
            "full_decode_exit": decode.returncode,
            "decode_error_lines": len(decode.stderr.splitlines()),
        },
    )
    note(
        "session_b",
        {
            k: lab.session(second)[k]
            for k in ("state", "segment_count", "duration_seconds", "has_gaps")
        },
    )
    streams = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type",
            "-of",
            "csv=p=0",
            str(recorder_dir / first / "seg_00000001.ts"),
        ],
        text=True,
    ).split()
    note("streams_in_segment", sorted(set(streams)) + [f"count={len(set(streams))}"])
    note(
        "audio_tracks",
        len(
            {p for p in _streams(recorder_dir / first / "seg_00000001.ts") if p == 0x0F}
        )
        and sum(
            1 for t in _streams(recorder_dir / first / "seg_00000001.ts") if t == 0x0F
        ),
    )

    # Every recorded media byte is the byte the gateway received.
    received = media_only((lab.root / "gw1" / "received.ts").read_bytes())
    checked, identical = 0, 0
    for session in (first, second):
        for path in sorted((recorder_dir / session).glob("seg_*.ts")):
            checked += 1
            identical += media_only(path.read_bytes()) in received
    note(
        "byte_identity",
        {"segments": checked, "found_unchanged_in_received_stream": identical},
    )

    accepted = lab.api("POST", f"/api/v1/sessions/{first}/archive")
    note(
        "archive",
        {
            "operation": lab.wait_operation(accepted, 60)["status"],
            **lab.api("GET", f"/api/v1/sessions/{first}/archive"),
        },
    )
    note("storage", lab.api("GET", "/api/v1/storage"))
    (lab.out / "session-a.json").write_text(json.dumps(lab.session(first), indent=2))
    (lab.out / "segments-sample.json").write_text(
        json.dumps(
            lab.api("GET", f"/api/v1/sessions/{first}/segments")["segments"][:3],
            indent=2,
        )
    )
    sender.kill()
    return report


def _streams(path: Path):
    program = mpegts.Program()
    data = path.read_bytes()
    for offset in range(0, len(data), 188):
        packet = data[offset : offset + 188]
        if program.is_table(mpegts.pid_of(packet)):
            program.observe(packet)
        if program.ready:
            return list(program.streams.values())
    return []


def usage(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    status = Path(f"/proc/{pid}/status").read_text()
    io = dict(
        line.split(": ") for line in Path(f"/proc/{pid}/io").read_text().splitlines()
    )
    return {
        "cpu_s": (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
        "rss_kb": int(status.split("VmRSS:")[1].split()[0]),
        "write_bytes": int(io["write_bytes"]),
    }


def container_cpu(name):
    """(CPU seconds, memory bytes) from the container's cgroup."""
    ident = subprocess.check_output(
        ["docker", "inspect", "-f", "{{.Id}}", name], text=True
    ).strip()
    group = Path(f"/sys/fs/cgroup/system.slice/docker-{ident}.scope")
    stat = dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())
    return int(stat["usage_usec"]) / 1e6, int((group / "memory.current").read_text())


def capacity(lab: Lab, source: Path, seconds: int):
    count = len(lab.channels)
    sessions = (
        [lab.record(c, f"load-{i}") for i, c in enumerate(lab.channels)]
        if lab.dvr
        else []
    )
    senders = [lab.sender(source, i + 1) for i in range(count)]
    time.sleep(10)
    names = [f"{PREFIX}-gw{i + 1}" for i in range(count)] + [f"{PREFIX}-mtx"]
    start = {n: container_cpu(n) for n in names}
    recorders = {c: usage(p.pid) for c, p in lab.recorders.items()}
    h0 = [lab.health(i + 1) for i in range(count)]
    began = time.monotonic()
    readers = []
    while time.monotonic() - began < seconds:
        if lab.dvr:  # three viewers replaying active recordings from the beginning
            readers += [
                lab.ffmpeg_read(sessions[i], "-t", "20", "-f", "null", "-").returncode
                for i in range(3)
            ]
        time.sleep(5)
    elapsed = time.monotonic() - began
    end = {n: container_cpu(n) for n in names}
    now = {c: usage(p.pid) for c, p in lab.recorders.items()}
    h1 = [lab.health(i + 1) for i in range(count)]

    def total(pick):
        return sum(pick(b) - pick(a) for a, b in zip(h0, h1))

    report = {
        "dvr": lab.dvr,
        "channels": count,
        "measured_seconds": round(elapsed, 1),
        "ingest_mbit_per_s": round(
            total(lambda h: h["received_bytes"]) * 8 / elapsed / 1e6, 1
        ),
        "live_media_sent_mbit_per_s": round(
            total(lambda h: h["sinks"]["media"]["sent_bytes"]) * 8 / elapsed / 1e6, 1
        ),
        "live_media_dropped_bytes": sum(
            h["sinks"]["media"]["dropped_bytes"] for h in h1
        ),
        "srt_unrecoverable_drops": sum(
            h["srt_transport"]["runtime_session_unrecoverable_drop_packets"] for h in h1
        ),
        "gateway_cpu_percent_of_core_total": round(
            sum(end[n][0] - start[n][0] for n in names[:-1]) / elapsed * 100, 1
        ),
        "gateway_memory_mib_total": round(
            sum(end[n][1] for n in names[:-1]) / 2**20, 1
        ),
        "mediamtx_cpu_percent": round(
            (end[names[-1]][0] - start[names[-1]][0]) / elapsed * 100, 1
        ),
        "host_load_average": os.getloadavg(),
    }
    if lab.dvr:
        report.update(
            {
                "recorder_cpu_percent_of_core_total": round(
                    sum(now[c]["cpu_s"] - recorders[c]["cpu_s"] for c in now)
                    / elapsed
                    * 100,
                    1,
                ),
                "recorder_rss_mib_total": round(
                    sum(v["rss_kb"] for v in now.values()) / 1024, 1
                ),
                "recorder_disk_write_mib_per_s": round(
                    sum(
                        now[c]["write_bytes"] - recorders[c]["write_bytes"] for c in now
                    )
                    / elapsed
                    / 2**20,
                    2,
                ),
                "dvr_dropped_bytes": sum(
                    h["sinks"]["dvr"]["dropped_bytes"] for h in h1
                ),
                "dvr_queue_high_water_bytes_max": max(
                    h["sinks"]["dvr"]["queue_high_water_bytes"] for h in h1
                ),
                "playback_reads": len(readers),
                "playback_failures": sum(1 for r in readers if r),
            }
        )
        for channel, session in zip(lab.channels, sessions):
            lab.finish(channel, session)
        views = [lab.session(s) for s in sessions]
        report["sessions_completed"] = sum(v["state"] == "completed" for v in views)
        report["sessions_with_gaps"] = sum(v["has_gaps"] for v in views)
        report["recorded_seconds_min_max"] = [
            min(v["duration_seconds"] for v in views),
            max(v["duration_seconds"] for v in views),
        ]
    for sender in senders:
        sender.kill()
    print(json.dumps(report, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("mode", choices=("scenario", "capacity"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--channels", type=int, default=10)
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--no-dvr", action="store_true")
    parser.add_argument(
        "--keep", action="store_true", help="keep the recordings of this run"
    )
    arguments = parser.parse_args()
    local_docker.require_test_host()
    scenario_run = arguments.mode == "scenario"
    lab = Lab(
        1 if scenario_run else arguments.channels,
        arguments.out.resolve(),
        not arguments.no_dvr,
        scenario_run,
    )
    source = lab.root.parent / "source-720p-8m.ts"
    try:
        make_source(source, 120)
        lab.start()
        report = (
            scenario(lab, source)
            if scenario_run
            else capacity(lab, source, arguments.seconds)
        )
        name = (
            "scenario" if scenario_run else f"capacity-{'dvr' if lab.dvr else 'no-dvr'}"
        )
        (lab.out / f"{name}.json").write_text(json.dumps(report, indent=2))
    finally:
        lab.stop()
        print(f"logs and recordings: {lab.root}")
        if not arguments.keep and sys.exc_info()[0] is None:
            shutil.rmtree(lab.root)


if __name__ == "__main__":
    main()
