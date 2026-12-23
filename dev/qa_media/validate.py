"""Independent content oracle. Reads decoded samples and container timestamps."""
import hashlib
import json
import math
import struct
import subprocess
from functools import lru_cache

from dev.soak.media import CLOCK, require


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(path, mapping, output):
    return subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
        "-protocol_whitelist", "file", "-i", str(path), "-map", mapping,
        "-threads", "1", *output, "pipe:1",
    ], timeout=30)


@lru_cache(maxsize=1)
def reference_picture(width, height, fps, frame_count):
    """Uncompressed testsrc2 specification, independent of fixture encoding."""
    return subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1",
        "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r={fps}",
        "-frames:v", str(frame_count), "-threads", "1", "-pix_fmt", "yuv420p",
        "-f", "rawvideo", "pipe:1",
    ], timeout=30)


def picture_content(path, expected):
    width, height = expected["width"], expected["height"]
    count = expected["frame_count"]
    raw = decode(path, "0:v:0", ["-pix_fmt", "yuv420p", "-f", "rawvideo"])
    reference = reference_picture(width, height, expected["fps"], count)
    luma_size = width * height
    chroma_size = luma_size // 4
    size = luma_size + 2 * chroma_size
    require(len(raw) == len(reference) == count * size, "video picture sample count")
    # Compare the entire region below the marker rows, in all three planes.
    # A chroma tile covers the same spatial 8x8 region as a luma tile.
    planes = [("Y", 0, width, height, 56, 8),
              ("U", luma_size, width//2, height//2, 28, 4),
              ("V", luma_size + chroma_size, width//2, height//2, 28, 4)]
    measurements = []
    previous_luma = previous_reference = None
    for index in range(count):
        record = {"frame": index, "planes": {}}
        base = index * size
        for name, offset, stride, rows, top, tile in planes:
            start = base + offset + top * stride
            stop = base + offset + rows * stride
            actual, target = raw[start:stop], reference[start:stop]
            if name == "Y":
                if previous_luma is not None:
                    # The sums share identical sample counts, so their ratio
                    # is also the ratio of mean absolute frame-to-frame change.
                    change = sum(abs(a-b) for a, b in zip(actual, previous_luma))
                    expected_change = sum(abs(a-b) for a, b in zip(target, previous_reference))
                    ratio = change / expected_change
                    require(0.65 <= ratio <= 1.50,
                            f"video motion at frame {index}: ratio {ratio:.3f}")
                    record["luma_motion_ratio"] = ratio
                previous_luma, previous_reference = actual, target
            errors = [abs(a-b) for a, b in zip(actual, target)]
            mae = sum(errors) / len(errors)
            # Every spatial tile must match, so a locally damaged region
            # cannot hide in the mean error of an otherwise intact picture.
            max_tile = max(
                sum(sum(errors[row*stride+x:row*stride+x+tile])
                    for row in range(y, y+tile)) / (tile*tile)
                for y in range(0, rows-top, tile) for x in range(0, stride, tile)
            )
            require(mae <= 4 and max_tile <= 25,
                    f"video reference content at frame {index}, plane {name}: "
                    f"MAE {mae:.3f}, max tile MAE {max_tile:.3f}")
            record["planes"][name] = {"mae": mae, "max_tile_mae": max_tile}
        measurements.append(record)
    return measurements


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
    return {"markers": observed, "decoded_sha256": digest(raw),
            "picture_frames": picture_content(path, expected)}


def audio(path, source):
    measurements = []
    for track in source["audio"]:
        index = track["track"]
        raw = decode(path, f"0:a:{index}", ["-c:a", "pcm_s16le", "-f", "s16le"])
        samples = [s[0] for s in struct.iter_unpack("<h", raw)]
        require(len(samples) == track["packet_count"] * 1024, "audio sample count")
        # This fixture has one AAC priming frame and exactly 1.28 s of
        # useful audio. Derive the interval from the declared video duration.
        rate = track["sample_rate"]
        fps_num, fps_den = map(int, source["video"]["fps"].split("/"))
        useful_count = source["video"]["frame_count"] * rate * fps_den // fps_num
        priming = 1024
        require(priming + useful_count <= len(samples), "audio useful sample count")
        useful = samples[priming:priming + useful_count]
        location = f"audio track {index}"
        rms = []
        # Short level windows expose local dropouts, including the last samples.
        level_size = rate // 50
        for start in range(0, len(useful), level_size):
            window = useful[start:start+level_size]
            level = math.sqrt(sum(s*s for s in window) / len(window))
            require(level > 100, f"{location}: silent window at sample {start}")
            rms.append(level)
        window_size = rate // 10  # 100 ms; final 80 ms is also whole cycles.
        angle = 2 * math.pi * track["tone_hz"] / rate
        cosine = [math.cos(angle * n) for n in range(window_size)]
        sine = [math.sin(angle * n) for n in range(window_size)]
        frequencies, fractions = [], []
        for start in range(0, len(useful), window_size):
            window = useful[start:start+window_size]
            energy = sum(s*s for s in window)
            # Phase-independent projection onto the expected sinusoid. For
            # whole-cycle windows, this is the fraction of total PCM energy
            # at the target frequency, including energy outside that tone.
            real = sum(s*c for s, c in zip(window, cosine))
            imag = sum(s*c for s, c in zip(window, sine))
            fraction = 2 * (real*real + imag*imag) / (len(window) * energy)
            require(fraction >= 0.90,
                    f"{location}: wrong tone at sample {start} (energy fraction {fraction:.4f})")
            crossings = sum(a <= 0 < b for a, b in zip(window, window[1:]))
            frequencies.append(round(crossings * rate / len(window)))
            fractions.append(fraction)
        measurements.append({"track": index, "frequency_windows_hz": frequencies,
                             "tone_energy_fractions": fractions, "rms_windows": rms,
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
