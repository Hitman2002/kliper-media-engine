"""Independent content oracle. Reads decoded samples and container timestamps."""
import hashlib
import json
import struct
import subprocess

from dev.soak.media import CLOCK, require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(path, mapping, output):
    return subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
        "-protocol_whitelist", "file", "-i", str(path), "-map", mapping,
        "-threads", "1", *output, "pipe:1",
    ], timeout=30)


def video(path, source):
    expected = source["video"]
    width, height = expected["width"], expected["height"]
    raw = decode(path, "0:v:0", ["-pix_fmt", "gray", "-f", "rawvideo"])
    size = width * height
    require(len(raw) == size * expected["frame_count"], "video frame count")
    observed = []
    for index in range(expected["frame_count"]):
        frame = raw[index*size:(index+1)*size]

        def read_row(y, count):
            number = 0
            for bit in range(count):
                # Center patch avoids compression artifacts at cell edges.
                x = 12 + 24 * bit
                pixels = [p for row in range(y, y+8)
                          for p in frame[row*width+x:row*width+x+8]]
                level = sum(pixels) / 64
                require(level < 40 or level > 215, "ambiguous video marker")
                number |= int(level > 215) << bit
            return number

        slot, ordinal = read_row(12, 4), read_row(36, 5)
        require(slot == source["slot"], f"video channel marker at frame {index}")
        require(ordinal == index, f"video frame ordinal at frame {index}")
        observed.append([slot, ordinal])
    return {"markers": observed, "decoded_sha256": digest(raw)}


def audio(path, source):
    measurements = []
    for track in source["audio"]:
        index = track["track"]
        raw = decode(path, f"0:a:{index}", ["-c:a", "pcm_s16le", "-f", "s16le"])
        samples = [s[0] for s in struct.iter_unpack("<h", raw)]
        require(len(samples) == track["packet_count"] * 1024, "audio sample count")
        frequencies = []
        # AAC priming and padding are excluded from the tone measurement.
        for start in range(2048, len(samples)-2048-4800+1, 4800):
            window = samples[start:start+4800]
            require(sum(s*s for s in window) / len(window) > 100**2,
                    f"audio track {index}: silent window")
            crossings = sum(a <= 0 < b for a, b in zip(window, window[1:]))
            hz = crossings * 10
            require(abs(hz-track["tone_hz"]) <= 10, f"audio track {index}: wrong tone {hz}")
            frequencies.append(hz)
        measurements.append({"track": index, "frequency_windows_hz": frequencies,
                             "samples": len(samples), "decoded_sha256": digest(raw)})
    return measurements


def timing(path, source):
    probe = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file",
        "-show_streams", "-show_packets", "-of", "json", str(path),
    ], timeout=30))
    streams = probe["streams"]
    require([s["codec_type"] for s in streams] == ["video", "audio", "audio"],
            "stream layout")
    expected_video = source["video"]
    v = streams[0]
    require(v["codec_name"] == "h264" and v["width"] == expected_video["width"]
            and v["height"] == expected_video["height"]
            and v["r_frame_rate"] == v["avg_frame_rate"] == expected_video["fps"],
            "video profile/FPS")
    for stream, track in zip(streams[1:], source["audio"]):
        require(stream["codec_name"] == "aac" and int(stream["sample_rate"]) == track["sample_rate"]
                and stream["channels"] == track["channels"], "audio profile")
    observed = []
    for stream, expected in zip(streams, [expected_video, *source["audio"]]):
        require(stream["time_base"] == f"1/{CLOCK}", "time base")
        packets = [p for p in probe["packets"] if p["stream_index"] == stream["index"]]
        pts = [int(p["pts"]) for p in packets]
        require(pts == expected["pts"], f"stream {stream['index']}: PTS mismatch")
        require([int(p["dts"]) for p in packets] == pts, "DTS mismatch")
        step = expected["pts"][1] - expected["pts"][0]
        require(all(int(p["duration"]) == step for p in packets), "packet duration")
        observed.append(pts)
    return {"fps": v["avg_frame_rate"], "pts": observed}


def validate(path, source):
    return {"video": video(path, source), "audio": audio(path, source),
            "timing": timing(path, source), "sha256": digest(path.read_bytes())}
