"""Offline fixtures and live MPEG-TS checks. No network input to FFmpeg."""
import hashlib
import http.client
import re
import subprocess
import time
from urllib.parse import urlsplit


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def channels():
    return [f"ch{i:02}" for i in range(1, 11)]


def encode(path, i):
    # The moving pattern, position of the white tag and tone identify the input.
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-n", "-filter_threads", "1",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25",
        "-f", "lavfi", "-i", f"sine=frequency={400+i*100}:sample_rate=48000",
        "-vf", f"hue=h={i*31},drawbox=x={i*100}:y=40:w=75:h=75:color=white:t=fill",
        "-t", "8", "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
        "-g", "50", "-sc_threshold", "0", "-bf", "0", "-pix_fmt", "yuv420p",
        "-b:v", "8M", "-maxrate", "8M", "-bufsize", "8M",
        "-c:a", "aac", "-b:a", "128k", "-muxrate", "9000000", str(path)
    ], check=True, timeout=120)


def packets(data, decode=False):
    # Strip container-dependent metadata before hashing compressed access units.
    args = ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-f", "mpegts",
            "-i", "pipe:0", "-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
            "-bsf:v", "filter_units=pass_types=1|5", "-bsf:a", "aac_adtstoasc",
            "-f", "framehash", "pipe:1"]
    if decode:
        args += ["-map", "0:v:0", "-map", "0:a:0", "-threads", "1", "-f", "null", "-"]
        args.insert(1, "-xerror")
    result = subprocess.run(args, input=data, capture_output=True, timeout=10)
    require(not result.returncode, "TS probe/decode failed: " + result.stderr.decode()[-200:])
    streams = [[], []]
    for line in result.stdout.decode().splitlines():
        if line and not line.startswith("#"):
            fields = line.split(",")
            streams[int(fields[0])].append(fields[5].strip())
    require(all(len(s) >= 8 for s in streams), "short or missing audio/video")
    return streams


def identify(streams, catalog, name, partial=False):
    for track, values in enumerate(streams):
        # A growing file can begin/end inside a PES packet.
        if partial:
            values = values[2:-2]
        hits = 0
        for value in values:
            owners = catalog[track].get(value, set())
            require(name in owners, f"{name}: foreign or unknown track {track}")
            hits += owners == {name}
        require(hits >= len(values) * .8, f"{name}: ambiguous track {track}")


def fixtures(folder, generate=False):
    catalog = [{}, {}]
    records, samples = {}, {}
    for i, name in enumerate(channels(), 1):
        path = folder / (name + ".ts")
        if generate:
            encode(path, i)
        data = path.read_bytes()
        samples[name] = packets(data, True)
        require(len(samples[name][0]) == 200 and len(samples[name][1]) >= 375,
                f"{name}: invalid source length")
        records[name] = dict(sha256=hashlib.sha256(data).hexdigest(),
                             bytes=len(data), tone_hz=400+i*100, tag_x=i*100,
                             udp=11019+i, hls=f"/{name}/index.m3u8",
                             recording=f"{name}/out/record.ts")
        for track, values in enumerate(samples[name]):
            for v in values:
                catalog[track].setdefault(v, set()).add(name)
    for name, sample in samples.items():
        identify(sample, catalog, name)
    return catalog, records


def file_probe(path, catalog, name):
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size // 188 - 25000) * 188)
        data = f.read(25000 * 188)
    identify(packets(data), catalog, name, partial=True)


def playlist(text):
    require(text.startswith("#EXTM3U") and not any(x in text for x in
            ("#EXT-X-DISCONTINUITY", "#EXT-X-GAP", "#EXT-X-ENDLIST")), "HLS break")
    seq = int(re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text)[1])
    durations = re.findall(r"#EXTINF:([\d.]+)", text)
    uris = [l for l in text.splitlines() if l and not l.startswith("#")]
    require(len(uris) == len(durations) > 0, "bad HLS playlist")
    return [(seq+i, u, float(durations[i])) for i, u in enumerate(uris)]


class HLS:
    def __init__(self, host, name, catalog):
        self.host, self.name, self.catalog = host, name, catalog
        self.url = self.last = self.end = None
        self.updated = time.monotonic()
        self.count = 0

    def get(self, uri):
        path = urlsplit(uri)
        require(not path.scheme and not path.netloc and
                re.fullmatch(r"[a-zA-Z0-9_.-]+", path.path) and ".." not in path.path,
                "non-local HLS URI")
        conn = http.client.HTTPConnection(self.host, 8888, timeout=4)
        try:
            conn.request("GET", f"/{self.name}/{uri}")
            res = conn.getresponse()
            if res.status != 200:
                raise OSError(f"{self.name}: HTTP {res.status}")
            data = res.read(8 << 20)
            require(0 < len(data) < 8 << 20, "bad HLS object size")
            return data
        finally:
            conn.close()

    def update(self):
        if not self.url:
            master = self.get("index.m3u8").decode()
            self.url = next(x for x in master.splitlines() if x and not x.startswith("#"))
        items = playlist(self.get(self.url).decode())
        if self.last is None:
            items = items[-1:]
        else:
            require(items[-1][0] >= self.last, f"{self.name}: HLS rewind")
        for seq, uri, duration in items:
            if self.last is not None:
                if seq <= self.last:
                    continue
                require(seq == self.last + 1, f"{self.name}: HLS gap")
            data = self.get(uri)
            streams = packets(data, True)
            identify(streams, self.catalog, self.name)
            start = float(subprocess.check_output([
                "ffprobe", "-v", "error", "-f", "mpegts", "-select_streams", "v:0",
                "-show_entries", "packet=pts_time", "-of", "csv=p=0", "pipe:0"
            ], input=data, timeout=6).decode().split(",")[0].splitlines()[0])
            require(abs(duration - len(streams[0])/25) < .12, "HLS duration mismatch")
            if self.end is not None:
                require(abs(start - self.end) < .12, f"{self.name}: HLS PTS break")
            self.last, self.end = seq, start + duration
            self.count += 1
            self.updated = time.monotonic()
        require(time.monotonic()-self.updated < 8, f"{self.name}: HLS stalled")
