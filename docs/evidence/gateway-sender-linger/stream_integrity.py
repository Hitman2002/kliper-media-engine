"""SHA-256 integrity of a complete synthetic stream through the Gateway, with and without sender linger.

The sender (same encoder settings as broadcast_probe.py) writes identical MPEG-TS bytes to the
Gateway over SRT and, through `tee`, to a local reference file. Both files are hashed. The Gateway
output is copied through a read-only mount because the Gateway writes as another user.
usage: stream_integrity.py <gateway_image> <duration_s> <runs> <linger_seconds|none>
Local-only; own Docker network and containers; temporary files are removed.
"""
import hashlib, json, subprocess, sys, tempfile, time, uuid
from pathlib import Path
MEDIA = "bluenviron/mediamtx:1.21.2-ffmpeg@sha256:c0feb4acc548d5f410d57d9046f62dfa355e2abc4098f5243de9e86430c77a95"
def run(*a, **k): return subprocess.run(a, capture_output=True, text=True, **k)
image, dur, runs, linger = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
suffix = "" if linger == "none" else f"&linger={linger}"

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()

for i in range(1, runs + 1):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp); root.chmod(0o777)
        net = "kliper-integrity-" + uuid.uuid4().hex[:10]; rx = net + "-rx"
        run("docker", "network", "create", "--internal", net)
        cfg = {"channel_id": "integrity", "enabled": True, "mode": "listener", "bind_host": "0.0.0.0", "bind_port": 11020, "remote_host": None, "remote_port": None,
               "stream_id_policy": "disabled", "expected_stream_id": None, "outgoing_stream_id": None, "latency_ms": 120, "encryption": False, "passphrase_file": None,
               "allowed_cidrs": ["0.0.0.0/0"], "allow_public_cidr": True, "reconnect_policy": {"initial_ms": 200, "max_ms": 1000}, "configuration_revision": 1,
               "test_output_path": "/output/rx.ts", "max_output_bytes": 2147483648, "health_path": "/output/health.json", "output_queue_bytes": 4194304}
        (root / "config.json").write_text(json.dumps(cfg))
        recv = subprocess.Popen(["docker", "run", "--rm", "--name", rx, "--network", net, "--network-alias", "gateway", "--no-healthcheck", "--cpus", "0.5", "--memory", "256m",
                                 "-v", f"{root}:/output", "-v", f"{root / 'config.json'}:/config/channel.json:ro", image, "--config", "/config/channel.json"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(2.5)
        start = time.monotonic()
        sender = run("docker", "run", "--rm", "--network", net, "-v", f"{root}:/o", "--entrypoint", "ffmpeg", MEDIA, "-hide_banner", "-loglevel", "error", "-re",
                     "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=50", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(dur),
                     "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "8000000", "-minrate", "8000000", "-maxrate", "8000000", "-bufsize", "8000000", "-c:a", "aac", "-b:a", "128k",
                     "-map", "0:v", "-map", "1:a", "-f", "tee",
                     f"[f=mpegts:muxrate=9000000]srt://gateway:11020?mode=caller&latency=120000{suffix}|[f=mpegts:muxrate=9000000]/o/sent.ts", timeout=dur + 60)
        sender_seconds = round(time.monotonic() - start, 2)
        time.sleep(2.0)
        health = ""
        run("docker", "stop", "-t", "2", rx)
        try: recv.wait(timeout=10)
        except subprocess.TimeoutExpired: recv.kill()
        with open(root / "rx-copy.ts", "wb") as sink:
            subprocess.run(["docker", "run", "--rm", "-v", f"{root}:/m:ro", "--entrypoint", "cat", MEDIA, "/m/rx.ts"], stdout=sink, stderr=subprocess.DEVNULL)
        decodes = {n: run("docker", "run", "--rm", "-v", f"{root}:/m:ro", "--entrypoint", "ffmpeg", MEDIA, "-v", "error", "-xerror", "-i", f"/m/{n}", "-f", "null", "-", timeout=300).returncode
                   for n in ("sent.ts", "rx-copy.ts")}
        a, b = root / "sent.ts", root / "rx-copy.ts"
        print(json.dumps({"linger": linger, "run": i, "duration": dur, "sender_rc": sender.returncode, "sender_seconds": sender_seconds,
                          "sent_bytes": a.stat().st_size, "received_bytes": b.stat().st_size, "sent_sha256": sha(a), "received_sha256": sha(b),
                          "identical": sha(a) == sha(b), "decode_rc_sent": decodes["sent.ts"], "decode_rc_received": decodes["rx-copy.ts"]}), flush=True)
        run("docker", "rm", "-f", rx); run("docker", "network", "rm", net)
