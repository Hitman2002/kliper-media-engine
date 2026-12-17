"""Local, synthetic integration test. Run python3 -m proxy.check EMPTY_DIRECTORY."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from .branch import Branch, Profile
from .timeline import Epoch, RecorderEpoch


def run(*args):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", *args])


def source(path, fps, gop, offset):
    # Large visible number plus 10 machine-readable bits, MSB on the left.
    bars = ",".join(f"drawbox=x={i*96}:y=0:w=96:h=96:c=white:t=fill:"
                    f"enable='bitand(n,{1 << (9-i)})'" for i in range(10))
    run("-f", "lavfi", "-i", f"testsrc2=s=1920x1080:r={fps}:d=6",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:d=6",
        "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:d=6",
        "-map", "0:v", "-map", "1:a", "-map", "2:a",
        "-metadata:s:a:0", "language=srp", "-metadata:s:a:1", "language=eng",
        "-vf", f"drawbox=x=0:y=0:w=960:h=96:c=black:t=fill,{bars},"
        "drawtext=font=DejaVuSans:fontsize=104:text='%{n}':x=50:y=160:fontcolor=white:box=1",
        "-c:v", "libx264", "-threads", "3", "-preset", "ultrafast",
        "-g", str(gop), "-sc_threshold", "0", "-c:a", "aac", "-output_ts_offset", str(offset),
        "-muxdelay", "0", path)


def probe(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "packet=stream_index,pts,size,flags:stream=width,height,codec_name", "-of", "json", path]))


def numbers(path):
    raw = run("-threads", "2", "-i", path, "-an", "-vf",
              "scale=1920:1080,crop=960:96:0:0,scale=10:1:flags=area,format=gray",
              "-fps_mode", "passthrough", "-f", "rawvideo", "-")
    return [sum((v > 127) << (9-j) for j, v in enumerate(raw[i:i+10]))
            for i in range(0, len(raw), 10)]


def test(root, fps, epoch_id, gop, offset, profile):
    path = root / f"original-{epoch_id}.ts"
    source(path, fps, gop, offset)
    data = path.read_bytes()
    original = probe(path)["packets"]
    pts = sorted(p["pts"] for p in original if p["stream_index"] == 0)
    epoch = RecorderEpoch("match", datetime(2026, 1, 1, tzinfo=timezone.utc), epoch_id,
                  pts[0], epoch_id*8000000, fps, epoch_id, epoch_id, pts[0])
    original_hls(root, path, epoch, pts)
    b = Branch(root, epoch, profile, record=True)
    peak = ticks = 0
    for i in range(0, len(data), 32768):
        while b.input.qsize() > 60 and not b.done.is_set():
            time.sleep(.01)
        if not b.offer(data[i:i+32768]):
            break
        stat = Path(f"/proc/{b.process.pid}/stat").read_text().split()
        peak = max(peak, int(stat[23])*4096)
        ticks = int(stat[13])+int(stat[14])
    status = b.finish()
    print(status, flush=True)
    assert not status["failure"] and not status["dvr_missed"]
    manifest = b.directory / "index.m3u8"
    assert "#EXT-X-ENDLIST" in manifest.read_text()
    total = sum(float(line[8:-1]) for line in manifest.read_text().splitlines()
                if line.startswith("#EXTINF:"))
    assert abs(total - 6) < .02
    assert data == path.read_bytes()
    frames = []
    while item := b.dvr.poll():
        receipt, raw, payload = item
        meta = json.loads(raw)
        assert b.dvr.ack(dict(receipt, type="ack", status="stored"))
        assert payload == (b.directory / f"{meta['sequence']:09d}.ts").read_bytes()
        frames.extend(meta["frames"])
    out = probe(manifest)
    assert len(out["streams"]) == 3
    video = out["streams"][0]
    assert (video["width"], video["height"], video["codec_name"]) == (1280, 720, "h264")
    packets = out["packets"]
    for track in (1, 2):
        assert [p["pts"] for p in original if p["stream_index"] == track] == [
            p["pts"] for p in packets if p["stream_index"] == track]
    src, dest = numbers(path), numbers(manifest)
    assert src == list(range(len(pts))) and len(dest) == len(frames)
    errors = [dest[j]-src[pts.index(t)] for j, (_, t, _) in enumerate(frames)]
    assert not any(errors) and len(dest) == len(pts[::b.step])
    result = dict(fps=fps, epoch=epoch_id, original_pts=pts[0], frames=len(dest),
                  kbps=round(sum(int(p["size"]) for p in packets if not p["stream_index"])*8/6000),
                  in_error=errors[len(errors)//5], out_error=errors[-len(errors)//5],
                  max_error=max(map(abs, errors)), rss_sample_mb=round(peak/1e6),
                  cpu_sample_ticks=ticks, sha256=hashlib.sha256(data).hexdigest())
    assert 0.75 * profile.kbps <= result["kbps"] <= 1.20 * profile.kbps
    print(result, flush=True)
    (root / f"result-{epoch_id}.json").write_text(json.dumps(result, indent=2))


def isolation(root):
    """Keep receiving after killing a live proxy, then reconnect with reset PTS."""
    path = root / "original-0.ts"
    epoch = Epoch("fault", datetime(2026, 1, 1, tzinfo=timezone.utc), 0, 900000, 0, "25/1")
    b = Branch(root, epoch, Profile(backend="cpu", gop=25))
    received = hashlib.sha256()
    after = peak = ticks = 0
    size = path.stat().st_size
    started = time.monotonic()
    killed = None
    with path.open("rb") as stream:
        while chunk := stream.read(32768):
            received.update(chunk)
            if killed is not None:
                after += len(chunk)
            elif b.last_segment is not None:
                assert "#EXT-X-ENDLIST" not in (b.directory / "index.m3u8").read_text()
                b.process.kill()
                killed = time.monotonic() - started
            else:
                assert b.offer(chunk)
                stat = Path(f"/proc/{b.process.pid}/stat").read_text().split()
                peak = max(peak, int(stat[23])*4096)
                ticks = int(stat[13])+int(stat[14])
            time.sleep(max(0, started + 6*stream.tell()/size - time.monotonic()))
    assert b.finish()["failure"] and after > 0
    assert received.digest() == hashlib.sha256(path.read_bytes()).digest()
    print("kill", killed, "after", after, "RSS", peak, "ticks", ticks, flush=True)
    reset = Epoch("fault", epoch.utc_anchor, 1, 180000, 8000000, "30/1")
    other = Branch(root, reset, Profile(backend="cpu", gop=60))
    with (root / "original-1.ts").open("rb") as stream:
        while chunk := stream.read(65536):
            while other.input.qsize() > 64 and not other.done.is_set():
                time.sleep(.01)
            assert other.offer(chunk)
    assert not other.finish()["failure"]
    assert "00:00:08.000000" in (other.directory / "index.m3u8").read_text()


def original_hls(root, path, epoch, pts):
    """Build a finite Clipper fixture, preserving original video packet PTS."""
    folder = root / "original" / str(epoch.discontinuity)
    folder.mkdir(parents=True)
    index = folder / "index.m3u8"
    run("-copyts", "-i", path, "-map", "0:v:0", "-map", "0:a", "-c", "copy",
        "-muxdelay", "0", "-hls_time", "2", "-hls_list_size", "0", index)
    rows = []
    all_pts = []
    for line in index.read_text().splitlines():
        if line.startswith("#EXTINF"):
            if not all_pts:
                rows.extend([f"#EXT-X-DISCONTINUITY-SEQUENCE:{epoch.discontinuity}",
                             "#EXT-X-DISCONTINUITY"])
            rows.append("#EXT-X-PROGRAM-DATE-TIME:" + epoch.utc(pts[len(all_pts)]))
        if line.endswith(".ts"):
            packets = probe(folder / line)["packets"]
            all_pts.extend(sorted(p["pts"] for p in packets if p["stream_index"] == 0))
        rows.append(line)
    assert pts == all_pts
    index.write_text("\n".join(rows) + "\n")
    assert numbers(index) == list(range(len(pts)))


def rolling(root):
    """Slow DVR consumer must not stall a live playlist starting near zero PTS."""
    src = root / "loop.ts"
    run("-stream_loop", "3", "-i", root / "original-0.ts", "-map", "0", "-c", "copy", "-muxdelay", "0", src)
    pts = next(x["pts"] for x in probe(src)["packets"] if not x["stream_index"])
    epoch = Epoch("rolling", datetime.now(timezone.utc), 0, pts, 0, "25/1")
    b = Branch(root, epoch, Profile(height=360, kbps=900, backend="cpu", gop=50), record=True)
    with src.open("rb") as stream:
        while chunk := stream.read(65536):
            while b.input.qsize() > 60 and not b.done.is_set():
                time.sleep(.01)
            if not b.offer(chunk):
                break
    assert not b.finish()["failure"]
    meta, _ = b.dvr.get()
    assert meta["frames"][0][1] == pts
    assert meta["frames"][0][2] == pts + meta["mux_offset_ticks"]
    print("rolling offset", meta["mux_offset_ticks"], "missed", b.missed)
    assert b.missed == 9
    assert len(numbers(b.directory / "index.m3u8")) == 250


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    directory.mkdir()
    test(directory, "25/1", 0, 75, 10, Profile(backend="cpu"))
    for i, (rate, gop, offset, proxy_gop) in enumerate([
        ("30/1", 45, 2, 60), ("50/1", 150, 21, 100),
        ("60000/1001", 90, 1, 120), ("25/1", 40, 3, 25)
    ], 1):
        test(directory, rate, i, gop, offset,
             Profile(backend="cpu", gop=proxy_gop, fps="half" if i == 4 else "source"))
    isolation(directory)
    rolling(directory)
