"""Does the received stream end at an expected boundary, or has media data been lost or damaged?

Sender writes the same encoded packets to SRT and to a local file (tee). The received file is
compared packet by packet (framecrc) with the local file. Receiver: plain FFmpeg or the Gateway.
usage: tailcmp.py <ffmpeg|gateway> <duration_s> <runs> [gateway_image]
"""
import json, subprocess, sys, tempfile, time, uuid
from pathlib import Path
MEDIA = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
def run(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
kind, dur, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]); image = sys.argv[4] if len(sys.argv) > 4 else None

def crcs(root, name):
    r = run("docker", "run", "--rm", "-v", f"{root}:/m:ro", "--entrypoint", "ffmpeg", MEDIA, "-v", "error", "-i", f"/m/{name}", "-map", "0", "-c", "copy", "-f", "framecrc", "-", timeout=300)
    streams = {}
    for line in r.stdout.splitlines():
        if line.startswith("#") or not line.strip(): continue
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 6: streams.setdefault(int(p[0]), []).append((p[1], p[3], p[4], p[5]))  # dts, duration, size, crc
    return streams

def compare(sent, recv):
    out = {}
    for sid in sorted(sent):
        a, b = sent[sid], recv.get(sid, [])
        k = 0
        while k < len(b) and k < len(a) and a[k] == b[k]: k += 1
        out[f"s{sid}"] = {"sent": len(a), "recv": len(b), "common_prefix": k, "recv_is_prefix": k == len(b),
                          "equal": k == len(a) == len(b),
                          "last_recv_differs": (k == len(b) - 1 and len(b) > 0) if len(b) <= len(a) else None,
                          "last_recv_size": int(b[-1][2]) if b else None, "sent_size_at_that_index": int(a[len(b) - 1][2]) if 0 < len(b) <= len(a) else None,
                          "missing_tail": len(a) - k}
    return out

for i in range(1, n + 1):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); root.chmod(0o777)
        net = "kliper-tailcmp-" + uuid.uuid4().hex[:10]; rx = net + "-rx"
        run("docker", "network", "create", "--internal", net)
        if kind == "ffmpeg":
            cmd = ["docker", "run", "--rm", "--name", rx, "--network", net, "--network-alias", "gateway", "-v", f"{root}:/out", "--entrypoint", "ffmpeg", MEDIA,
                   "-v", "error", "-y", "-i", "srt://0.0.0.0:11020?mode=listener&latency=120000", "-c", "copy", "-f", "mpegts", "/out/rx.ts"]
        else:
            cfg = {"channel_id": "tailcmp", "enabled": True, "mode": "listener", "bind_host": "0.0.0.0", "bind_port": 11020, "remote_host": None, "remote_port": None,
                   "stream_id_policy": "disabled", "expected_stream_id": None, "outgoing_stream_id": None, "latency_ms": 120, "encryption": False, "passphrase_file": None,
                   "allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True, "reconnect_policy": {"initial_ms": 200, "max_ms": 1000}, "configuration_revision": 1,
                   "test_output_path": "/output/rx.ts", "max_output_bytes": 2147483648, "health_path": "/output/health.json", "output_queue_bytes": 4194304}
            (root / "config.json").write_text(json.dumps(cfg))
            cmd = ["docker", "run", "--rm", "--name", rx, "--network", net, "--network-alias", "gateway", "--no-healthcheck", "--cpus", "0.5", "--memory", "256m",
                   "-v", f"{root}:/output", "-v", f"{root / 'config.json'}:/config/channel.json:ro", image, "--config", "/config/channel.json"]
        recv = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(2.5)
        sender = run("docker", "run", "--rm", "--network", net, "-v", f"{root}:/o", "--entrypoint", "ffmpeg", MEDIA, "-hide_banner", "-loglevel", "error", "-re",
            "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=50", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(dur),
            "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8000000", "-minrate", "8000000", "-maxrate", "8000000", "-bufsize", "8000000", "-c:a", "aac", "-b:a", "128k",
            "-map", "0:v", "-map", "1:a", "-f", "tee", "[f=mpegts:muxrate=9000000]srt://gateway:11020?mode=caller&latency=120000|[f=mpegts:muxrate=9000000]/o/sent.ts", timeout=dur + 40)
        time.sleep(2.0)
        run("docker", "stop", "-t", "2", rx)
        try: recv.wait(timeout=10)
        except subprocess.TimeoutExpired: recv.kill()
        # the Gateway writes as another user: copy through a read-only mount
        subprocess.run(["docker", "run", "--rm", "-v", f"{root}:/m:ro", "--entrypoint", "cat", MEDIA, "/m/rx.ts"], stdout=open(root / "rx-copy.ts", "wb"), stderr=subprocess.DEVNULL)
        sent, got = crcs(root, "sent.ts"), crcs(root, "rx-copy.ts")
        dec = run("docker", "run", "--rm", "-v", f"{root}:/m:ro", "--entrypoint", "ffmpeg", MEDIA, "-v", "error", "-xerror", "-i", "/m/rx-copy.ts", "-f", "null", "-", timeout=300)
        print(json.dumps({"receiver": kind, "run": i, "dur": dur, "sender_rc": sender.returncode, "sender_err": sender.stderr[:120], "decode_rc": dec.returncode, "cmp": compare(sent, got)}), flush=True)
        run("docker", "rm", "-f", rx); run("docker", "network", "rm", net)
print("DONE")
