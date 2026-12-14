"""Offline fixtures and live MPEG-TS checks. No network input to FFmpeg."""
import hashlib
import ipaddress
import json
import http.client
import re
import subprocess
import time
from urllib.parse import urlsplit, urljoin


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


class Catalog(list):
    def __init__(self):
        super().__init__([{}, {}])
        self.order = {}


def fixtures(folder, generate=False):
    catalog = Catalog()
    records, samples = {}, {}
    for i, name in enumerate(channels(), 1):
        path = folder / (name + ".ts")
        if generate:
            encode(path, i)
        data = path.read_bytes()
        samples[name] = packets(data, True)
        catalog.order[name] = samples[name]
        require(len(samples[name][0]) == 200 and len(samples[name][1]) == 376,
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


# 90 kHz TS clock. One fixture loop is 376 AAC frames, including priming.
CLOCK = 90000
WRAP = 1 << 33
STEP = (3600, 1920)
CYCLE = 376 * STEP[1]


def timestamps(data):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-f", "mpegts", "-show_entries",
        "packet=stream_index,pts,dts,duration", "-of", "json", "pipe:0"
    ], input=data, timeout=6)
    result = [[], []]
    for p in json.loads(raw)["packets"]:
        result[p["stream_index"]].append(tuple(int(p[k]) for k in ("pts", "dts", "duration")))
    return result


def delta(a, b):
    return (a-b+WRAP//2) % WRAP - WRAP//2


class Timeline:
    """Compare both tracks to the same cyclic media clock, including the AAC lead."""
    def __init__(self):
        self.origin = None
        self.position = [0, 0]
        self.begin = [0, 0]
        self.total = [0, 0]

    @staticmethod
    def tick(track, index):
        if track:
            return index*1920 - 1920
        cycle, offset = divmod(index, 200)
        return cycle*CYCLE + offset*3600

    def covered(self):
        return [(self.tick(i, self.position[i])-self.begin[i])/CLOCK for i in range(2)]

    def accept(self, expected, tracks, times, duration):
        require(all(len(times[i]) == len(tracks[i]) > 0 for i in range(2)), "missing access units")
        pos = self.position.copy()
        origin = self.origin
        if origin is None:
            matches = [i for i, v in enumerate(expected[0]) if v == tracks[0][0]]
            require(len(matches) == 1, "video: ambiguous or foreign first frame")
            pos[0] = matches[0]
            origin = times[0][0][0] - self.tick(0, pos[0])
            pos[1] = round((delta(times[1][0][0], origin)+1920)/1920)
            self.begin = [self.tick(i, pos[i]) for i in range(2)]
            require(abs(self.begin[0]-self.begin[1]) <= 10*1920, "audio start skew")
        first = self.tick(0, pos[0])
        for i, name in enumerate(("video", "audio")):
            for digest, (pts, dts, length) in zip(tracks[i], times[i]):
                want = origin+self.tick(i, pos[i])
                require(digest == expected[i][pos[i] % len(expected[i])],
                        f"{name}: wrong access unit at {pos[i]}")
                require(abs(delta(pts, want)) <= 2 and abs(delta(dts, want)) <= 2,
                        f"{name}: PTS/DTS at {pos[i]}, offsets {delta(pts,want)}/{delta(dts,want)}")
                require(length == STEP[i], f"{name}: invalid packet duration {length}")
                pos[i] += 1
        end = self.tick(0, pos[0])
        require(abs(duration*CLOCK - (end-first)) <= 2, "video: EXTINF mismatch")
        # MediaMTX groups AAC into PES packets. The next segment must continue
        # at the *exact* next ordinal, even where the two boundaries differ.
        require(abs(end-self.tick(1, pos[1])) <= 10*1920, "audio end skew")
        self.origin, self.position = origin, pos
        self.total = [v+len(track) for v, track in zip(self.total, tracks)]


class HLS:
    port = 8888

    def __init__(self, host, name, catalog):
        self.host, self.name, self.catalog = host, name, catalog
        self.url = self.last = self.end = None
        self.updated = time.monotonic()
        self.count = 0

        self.timeline = Timeline()
        self.redirects = 0

    def get(self, uri):
        host = ipaddress.ip_address(self.host)
        require(host.version == 4 and (host.is_loopback or host.is_private)
                and not host.is_unspecified and not host.is_link_local, "non-local HLS host")
        require(self.name in channels(), "unknown HLS channel")
        require(re.fullmatch(r"[a-zA-Z0-9_.-]+(?:[?][a-zA-Z0-9_.=&%-]+)?", uri)
                and ".." not in uri, "non-local HLS URI")
        target = f"/{self.name}/{uri}"
        original = urlsplit(target).path
        visited = set()
        for hop in range(4):
            require(target not in visited, "HLS redirect loop")
            visited.add(target)
            conn = http.client.HTTPConnection(self.host, self.port, timeout=4)
            try:
                # Deliberately stateless: no Cookie header or ambient proxy.
                conn.request("GET", target)
                res = conn.getresponse()
                if res.status in (301, 302, 303, 307, 308):
                    loc = res.getheader("Location", "")
                    require(hop < 3 and re.fullmatch(r"[a-zA-Z0-9_./?=&%-]+", loc)
                            and not loc.startswith("//") and ".." not in loc
                            and "%" not in loc.split("?")[0], "unsafe HLS redirect")
                    target = urljoin(target, loc)
                    require(urlsplit(target).path == original, "HLS redirect changed path")
                    self.redirects += 1
                    continue
                if res.status != 200:
                    raise OSError(f"{self.name}: HTTP {res.status}")
                data = res.read(8 << 20)
                require(0 < len(data) < 8 << 20, "bad HLS object size")
                return data
            finally:
                conn.close()
        raise ValueError("too many HLS redirects")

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
            self.timeline.accept(self.catalog.order[self.name], streams, timestamps(data), duration)
            self.last, self.end = seq, self.timeline.covered()[0]
            self.count += 1
            self.updated = time.monotonic()
        require(time.monotonic()-self.updated < 8, f"{self.name}: HLS stalled")
