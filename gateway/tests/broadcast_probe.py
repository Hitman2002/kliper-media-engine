"""Local-only measured MPEG-TS broadcast probe; output stays in a disposable directory."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

import ci_diagnostics

MEDIA = os.environ.get("KLIPER_TEST_FFMPEG_IMAGE", "kliper-ffmpeg-srt:phase1a1-test")  # libsrt 1.5.7, GATEWAY-SEC-1.1
# GATEWAY-SEC-1.2 (F-SEC11-1): libsrt's receiver discards packets that have not yet reached their play time when the
# sender's SHUTDOWN arrives, so a sender that closes right after its last write loses up to `latency` of stream tail
# (the last TS packet in this test), with libsrt 1.5.3 and 1.5.7 alike. FFmpeg's srt:// output closes immediately and
# `linger` does not address it (it waits for the sender buffer, not for the receiver's play time). The sender therefore
# pipes FFmpeg into `srt-send`, which drains and then holds the connection for LATENCY_MS + margin before closing. The
# Gateway and the decode criteria (`-xerror`) are unchanged.
LATENCY_MS = 120
SENDER_HOLD_MS = LATENCY_MS + 380


def sender_command(ffmpeg_args):
    """Shell-free argv: ffmpeg writes MPEG-TS to stdout, srt-send relays it and keeps the link open past the latency."""
    script = ('set -o pipefail; ffmpeg "$@" -f mpegts pipe:1 | '
              f'/usr/local/bin/srt-send gateway 11020 {LATENCY_MS} {SENDER_HOLD_MS}')
    return ["sh", "-c", script, "sh", *ffmpeg_args]


def run(*args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, **kwargs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--duration", type=int, default=15)
    ap.add_argument("--video-mbps", type=float, default=8)
    ap.add_argument("--mux-mbps", type=float)
    ap.add_argument("--size", default="1280x720")
    ap.add_argument("--fps", type=int, default=50)
    ap.add_argument("--queue-mib", type=int, default=4, choices=(1, 4, 8))
    ap.add_argument("--vbr", action="store_true")
    ap.add_argument("--decode", action="store_true")
    ap.add_argument("--max-output-bytes", type=int, default=2147483648)
    ap.add_argument("--low-source", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev"))
    import local_docker
    local_docker.require_test_host()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.chmod(root, 0o777)
        network = "kliper-broadcast-probe-" + uuid.uuid4().hex[:12]
        container = network + "-gateway"
        created = run("docker", "network", "create", "--internal", network)
        if created.returncode:
            raise RuntimeError(created.stderr)
        cfg = {
            "channel_id": "broadcast-local", "enabled": True, "mode": "listener",
            "bind_host": "0.0.0.0", "bind_port": 11020,
            "remote_host": None, "remote_port": None,
            "stream_id_policy": "disabled", "expected_stream_id": None,
            "outgoing_stream_id": None, "latency_ms": 120,
            "encryption": False, "passphrase_file": None,
            "allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True,
            "reconnect_policy": {"initial_ms": 200, "max_ms": 1000},
            "configuration_revision": 1, "test_output_path": "/output/pilot.ts",
            "max_output_bytes": args.max_output_bytes, "health_path": "/output/health.json",
            "output_queue_bytes": args.queue_mib * 1048576
        }
        (root / "config.json").write_text(json.dumps(cfg))
        gateway = subprocess.Popen(["docker", "run", "--rm", "--name", container,
                                    "--network", network, "--network-alias", "gateway",
                                    "--no-healthcheck", "--cpus", "0.5", "--memory", "256m",
                                    "--memory-swap", "256m", "-v", f"{root}:/output",
                                    "-v", f"{root / 'config.json'}:/config/channel.json:ro",
                                    args.image, "--config", "/config/channel.json"],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(50):
                if (root / "health.json").exists():
                    break
                time.sleep(.1)
            def cpu_usec():
                result = run("docker", "exec", container, "cat", "/sys/fs/cgroup/cpu.stat")
                return int(next(x.split()[1] for x in result.stdout.splitlines()
                                if x.startswith("usage_usec ")))

            load_before = ci_diagnostics.host_load()
            cpu_start = cpu_usec()
            start = time.monotonic()
            target = int(args.video_mbps * 1000000)
            if args.low_source:
                rate_args = []
            elif args.vbr:
                rate_args = ["-crf", "20", "-maxrate", str(target * 2),
                             "-bufsize", str(target * 2), "-g", str(args.fps * 5),
                             "-keyint_min", str(args.fps * 5), "-sc_threshold", "0"]
            else:
                rate_args = ["-b:v", str(target), "-minrate", str(target),
                             "-maxrate", str(target), "-bufsize", str(target)]
            mux_rate = int(args.mux_mbps * 1000000) if args.mux_mbps else target + 1000000
            mux_args = [] if args.low_source or args.vbr else ["-muxrate", str(mux_rate)]
            sender = run("docker", "run", "--rm", "--network", network,
                         "--entrypoint", "sh", MEDIA,
                         *sender_command(["-hide_banner", "-loglevel", "error",
                                          "-re", "-f", "lavfi", "-i", f"testsrc2=size={args.size}:rate={args.fps}",
                                          "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                                          "-t", str(args.duration), "-c:v", "libx264", "-preset", "ultrafast",
                                          *rate_args, "-c:a", "aac", "-b:a", "128k", *mux_args])[1:],
                         timeout=args.duration + 30)
            elapsed = time.monotonic() - start
            load_after = ci_diagnostics.host_load()
            cpu_end = cpu_usec() if gateway.poll() is None else cpu_start
            for _ in range(50):
                if (root / "health.json").exists():
                    current = json.loads((root / "health.json").read_text())
                    if (current.get("received_bytes", 0) > 0 and
                        current.get("queue_occupancy_bytes") == 0 and
                        current.get("output_written_bytes", -1) == (root / "pilot.ts").stat().st_size and
                        current.get("received_bytes", 0) ==
                        current.get("output_written_bytes", -1) + current.get("output_dropped_bytes", 0)):
                        break
                time.sleep(.1)
            size = (root / "pilot.ts").stat().st_size if (root / "pilot.ts").exists() else 0
            health = json.loads((root / "health.json").read_text())
            decode_rc = None
            diagnostics = {}
            codecs = []
            vbr_stats = {}
            if args.decode and size:
                probe = run("docker", "run", "--rm", "-v", f"{root}:/media:ro",
                            "--entrypoint", "ffprobe", MEDIA, "-v", "error",
                            "-show_entries", "stream=codec_type", "-of", "json", "/media/pilot.ts",
                            timeout=30)
                if probe.returncode == 0:
                    codecs = [x["codec_type"] for x in json.loads(probe.stdout)["streams"]]
                decode = run("docker", "run", "--rm", "-v", f"{root}:/media:ro",
                             "--entrypoint", "ffmpeg", MEDIA, "-v", "error", "-xerror",
                             "-i", "/media/pilot.ts", "-f", "null", "-", timeout=300)
                decode_rc = decode.returncode
                if decode_rc != 0:
                    # Failure-only evidence; none of it feeds back into decode_rc or any assertion,
                    # and a problem collecting it must never hide the failure it explains.
                    diagnostics["decode_stderr"] = ci_diagnostics.scrub(decode.stderr, 4000)
                    try:
                        # The gateway writes pilot.ts as another user; read it through the same
                        # read-only mount the decoder used.
                        copy = root / "pilot-copy.ts"
                        with open(copy, "wb") as sink:
                            copied = subprocess.run(["docker", "run", "--rm", "-v", f"{root}:/media:ro",
                                                     "--entrypoint", "cat", MEDIA, "/media/pilot.ts"],
                                                    stdout=sink, stderr=subprocess.DEVNULL, timeout=120)
                        if copied.returncode != 0 or copy.stat().st_size != size:
                            # A partial copy would give a misleading structure report; say so instead.
                            raise OSError("incomplete sample copy")
                        diagnostics["ts"] = ci_diagnostics.ts_report(copy)
                        diagnostics["sample"] = ci_diagnostics.save_sample(copy, "pilot-decode-failed")
                        full = run("docker", "run", "--rm", "-v", f"{root}:/media:ro",
                                   "--entrypoint", "ffmpeg", MEDIA, "-v", "warning",
                                   "-i", "/media/pilot.ts", "-f", "null", "-", timeout=300)
                        diagnostics["decode_all_errors_rc"] = full.returncode
                        diagnostics["decode_all_errors"] = ci_diagnostics.scrub(full.stderr, 4000)
                    except Exception as error:
                        diagnostics["collection_error"] = type(error).__name__
                if args.vbr:
                    packets = run("docker", "run", "--rm", "-v", f"{root}:/media:ro",
                                  "--entrypoint", "ffprobe", MEDIA, "-v", "error",
                                  "-show_packets", "-show_entries", "packet=pts_time,size,flags",
                                  "-of", "csv=p=0", "/media/pilot.ts", timeout=60)
                    if packets.returncode == 0:
                        by_second = {}
                        for line in packets.stdout.splitlines():
                            parts = line.split(",")
                            if len(parts) < 3:
                                continue
                            try:
                                sec = int(float(parts[0]))
                                amount = int(parts[1])
                            except ValueError:
                                continue
                            by_second[sec] = by_second.get(sec, 0) + amount
                        full = list(by_second.values())[1:-1]
                        if full:
                            vbr_stats = {"peak_1s_mbps": round(max(full) * 8 / 1000000, 3),
                                         "min_1s_mbps": round(min(full) * 8 / 1000000, 3)}
            print(json.dumps({"image": args.image, "seconds": round(elapsed, 2),
                              "sender_rc": sender.returncode, "gateway_running": gateway.poll() is None,
                              "output_bytes": size, "measured_mbps": round(size * 8 / elapsed / 1000000, 3),
                              "cpu_cores": round((cpu_end - cpu_start) / 1000000 / elapsed, 4),
                              "queue_mib": args.queue_mib, "codecs": codecs, "decode_rc": decode_rc,
                              "vbr": vbr_stats,
                              "health": health,
                              "host_load": {"before": load_before, "after": load_after},
                              "sender_stderr": ci_diagnostics.scrub(sender.stderr, 600),
                              "diagnostics": diagnostics}, sort_keys=True))
            if diagnostics:
                ci_diagnostics.save_json("broadcast-decode-failed", diagnostics)
            if gateway.poll() is not None:
                out, err = gateway.communicate(timeout=5)
                print("GATEWAY_STDOUT_TAIL", out[-2000:])
                print("GATEWAY_STDERR_TAIL", err[-300:])
        finally:
            run("docker", "stop", "-t", "2", container, timeout=8)
            if gateway.poll() is None:
                gateway.communicate(timeout=5)
            run("docker", "rm", "-f", container)
            run("docker", "network", "rm", network)


if __name__ == "__main__":
    main()
