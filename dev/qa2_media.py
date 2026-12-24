"""Extended QA-2 synthetic sources and independent media/timeline checks."""
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import json
from pathlib import Path
import subprocess

from dev.qa_media.__main__ import MANIFEST
from dev.qa_media.validate import audio, decode, digest, reference_picture
from dev.qa_proxy import marker, probe
from dev.soak.media import require

CLOCK = 90000
WIDTH, HEIGHT, FPS = 256, 144, 25
FRAME_TICKS = CLOCK // FPS
MARKER_BITS = 9
STEADY_FRAMES, RECOVERY_FRAMES = 320, 80
EPOCHS = ((STEADY_FRAMES, 900000, 0), (RECOVERY_FRAMES, 180000, STEADY_FRAMES))


def source_spec(base, count, start, ordinal_start):
    """Same channel and tones as the accepted manifest; new, longer fixture."""
    samples = count * 48000 // FPS
    require(samples % 1024 == 0, "QA-2 source must contain whole AAC useful blocks")
    packet_count = samples // 1024 + 1
    return {"channel": base["channel"], "slot": base["slot"], "ordinal_start": ordinal_start,
            "video": {"width": WIDTH, "height": HEIGHT, "fps": "25/1", "frame_count": count,
                      "pts": [start + n*FRAME_TICKS for n in range(count)]},
            "audio": [{**track, "packet_count": packet_count,
                       "pts": [start-1920+n*1920 for n in range(packet_count)]}
                      for track in base["audio"]]}


def generate_source(path, spec):
    """Generate an extended source without changing the accepted QA-1.1 files."""
    count = spec["video"]["frame_count"]
    seconds = str(count / FPS)
    filters = ["drawbox=x=0:y=0:w=256:h=56:color=black:t=fill"]
    for bit in range(4):
        if spec["slot"] & (1 << bit):
            filters.append(f"drawbox=x={8+24*bit}:y=8:w=16:h=16:color=white:t=fill")
    for bit in range(MARKER_BITS):
        filters.append(f"drawbox=x={8+24*bit}:y=32:w=16:h=16:color=white:t=fill:"
                       f"enable='mod(floor((n+{spec['ordinal_start']})/{1 << bit}),2)'")
    args = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-filter_threads", "1",
            "-f", "lavfi", "-i", f"testsrc2=s=256x144:r=25:d={seconds}"]
    for track in spec["audio"]:
        args += ["-f", "lavfi", "-i", f"sine=frequency={track['tone_hz']}:sample_rate=48000:duration={seconds}"]
    subprocess.run([*args, "-map", "0:v", "-map", "1:a", "-map", "2:a", "-vf", ",".join(filters),
                    "-c:v", "libx264", "-threads:v", "1", "-preset", "ultrafast", "-g", "25", "-bf", "0",
                    "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                    "-threads:a", "1", "-output_ts_offset", str(spec["video"]["pts"][0]/CLOCK),
                    "-muxdelay", "0", "-mpegts_copyts", "1", "-f", "mpegts", str(path)],
                   check=True, timeout=60)


def picture(path, spec):
    """QA-1.2 spatial/motion criteria over the extended ordinal domain."""
    count = spec["video"]["frame_count"]
    luma, chroma = WIDTH*HEIGHT, WIDTH*HEIGHT//4
    size = luma + 2*chroma
    raw = decode(path, "0:v:0", ["-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-f", "rawvideo"])
    target = reference_picture(WIDTH, HEIGHT, "25/1", count)
    require(len(raw) == len(target) == count*size, "QA-2 video frame count")
    planes = [(0, WIDTH, HEIGHT, 56, 8), (luma, WIDTH//2, HEIGHT//2, 28, 4),
              (luma+chroma, WIDTH//2, HEIGHT//2, 28, 4)]
    max_mae = max_tile = 0.0
    motions = []
    previous = previous_ref = None
    for n in range(count):
        frame, ref = raw[n*size:(n+1)*size], target[n*size:(n+1)*size]
        ordinal = n + spec["ordinal_start"]
        require(marker(frame, WIDTH, 12, 4) == spec["slot"], "QA-2 channel marker")
        require(marker(frame, WIDTH, 36, MARKER_BITS) == ordinal, f"QA-2 ordinal {ordinal}")
        for offset, stride, rows, top, tile in planes:
            start, stop = offset + top*stride, offset + rows*stride
            actual, expected = frame[start:stop], ref[start:stop]
            if offset == 0:
                if previous is not None:
                    change = sum(abs(a-b) for a, b in zip(actual, previous))
                    expected_change = sum(abs(a-b) for a, b in zip(expected, previous_ref))
                    require(expected_change > 0, f"QA-2 reference motion at {ordinal}")
                    ratio = change / expected_change
                    require(0.65 <= ratio <= 1.50, f"QA-2 motion at {ordinal}: {ratio:.4f}")
                    motions.append(ratio)
                previous, previous_ref = actual, expected
            errors = [abs(a-b) for a, b in zip(actual, expected)]
            mae = sum(errors) / len(errors)
            local = max(sum(sum(errors[row*stride+x:row*stride+x+tile]) for row in range(y, y+tile)) /
                        (tile*tile) for y in range(0, rows-top, tile) for x in range(0, stride, tile))
            require(mae <= 4 and local <= 25, f"QA-2 picture at {ordinal}: MAE {mae:.4f}, tile {local:.4f}")
            max_mae, max_tile = max(max_mae, mae), max(max_tile, local)
    return {"frames": count, "ordinal_start": spec["ordinal_start"], "decoded_sha256": digest(raw),
            "max_plane_mae": max_mae, "max_tile_mae": max_tile,
            "motion_min": min(motions), "motion_max": max(motions)}


def actual_packets(path, spec, offset=0):
    """Use packet payload hashes as well as decoded presentation and full audio timing."""
    data = probe(path, "-show_streams", "-show_packets", "-show_data_hash", "sha256")
    streams = data["streams"]
    require([s["codec_type"] for s in streams] == ["video", "audio", "audio"], "QA-2 stream layout")
    require(all(s["time_base"] == "1/90000" for s in streams), "QA-2 time base")
    v = streams[0]
    require(v["width"] == WIDTH and v["height"] == HEIGHT and v["codec_name"] == "h264" and
            v["pix_fmt"] == "yuv420p", "QA-2 video profile")
    pts = [int(f["pts"]) for f in probe(path, "-select_streams", "v:0", "-show_frames",
                                       "-show_entries", "frame=pts")["frames"]]
    require(pts == [p+offset for p in spec["video"]["pts"]], "QA-2 video PTS continuity")
    packets = [[p for p in data["packets"] if p["stream_index"] == s["index"]] for s in streams]
    require(sorted(int(p["pts"]) for p in packets[0]) == pts, "QA-2 video packet/presentation PTS")
    tracks = []
    for index, (s, expected) in enumerate(zip(streams[1:], spec["audio"])):
        require(s["codec_name"] == "aac" and int(s["sample_rate"]) == expected["sample_rate"]
                and s["channels"] == expected["channels"], "QA-2 audio profile")
        packet_list = packets[index+1]
        wanted = [p+offset for p in expected["pts"]]
        require([int(p["pts"]) for p in packet_list] == wanted and
                [int(p["dts"]) for p in packet_list] == wanted and
                all(int(p["duration"]) == 1920 for p in packet_list), f"QA-2 audio track {index} PTS continuity")
        tracks.append([p["data_hash"] for p in packet_list])
    return {"video_pts": pts, "audio_payload_hashes": tracks}


def validate_input(path, spec):
    return {"picture": picture(path, spec), "packets": actual_packets(path, spec),
            "audio": audio(path, spec), "sha256": digest(path.read_bytes())}


def generate_inputs(root):
    """Preserve accepted specification and generate two new epochs per channel."""
    accepted = json.loads(MANIFEST.read_text())
    specs = []
    root.mkdir()
    for base in accepted["sources"]:
        epochs = []
        for number, (count, start, ordinal_start) in enumerate(EPOCHS):
            spec = source_spec(base, count, start, ordinal_start)
            path = root / f"{base['channel']}-{number}.ts"
            generate_source(path, spec)
            spec["file"] = path.name
            epochs.append(spec)
        specs.append({"channel": base["channel"], "slot": base["slot"], "epochs": epochs})
    require(len(specs) == 10, "QA-2 ten channels")
    (root / "manifest.json").write_text(json.dumps(specs, indent=2)+"\n")
    return specs


def join_segments(paths, target):
    with target.open("wb") as out:
        for path in paths:
            out.write(path.read_bytes())
    return target


def segment_pts(path):
    return [int(f["pts"]) for f in probe(path, "-select_streams", "v:0", "-show_frames",
                                       "-show_entries", "frame=pts")["frames"]]


def utc_us(text):
    return (datetime.fromisoformat(text)-datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(microseconds=1)


def validate_map(meta, path, spec, session, timeline, generation, sequence, original_pts, offset):
    pts = segment_pts(path)
    require(bool(pts), "QA-2 empty proxy segment")
    require(meta["session"] == session and meta["original_timeline_id"] == timeline["timeline"]
            and meta["proxy_generation"] == meta["discontinuity"] == generation
            and meta["sequence"] == sequence and meta["contract_version"] == "2.0"
            and meta["source"] == "proxy" and meta["closed"] is True and meta["frame_step"] == 1
            and meta["backend"] == "cpu", "QA-2 proxy identity")
    require(meta["original_pts"] == timeline["anchor_pts"] and meta["start_original_pts"] == spec["video"]["pts"][0],
            "QA-2 proxy original anchor")
    require(pts == [x+offset for x in original_pts], "QA-2 proxy segment PTS")
    require(meta["mux_offset_ticks"] == offset, "QA-2 proxy mux offset")
    indexes = [(p-spec["video"]["pts"][0])//FRAME_TICKS for p in original_pts]
    require(meta["frames"] == [[i,o,p] for i,o,p in zip(indexes, original_pts, pts)], "QA-2 exact proxy map")
    end = original_pts[-1]+FRAME_TICKS
    require(meta["original_ticks"] == [original_pts[0],end] and
            meta["proxy_ticks"] == [pts[0],end+offset] and
            Fraction(str(meta["duration"])) == Fraction(end-original_pts[0], CLOCK), "QA-2 proxy spans")
    for key, point in (("program_date_time",original_pts[0]), ("utc_end",end)):
        expected = timeline["anchor_utc_us"] + round(Fraction((point-timeline["anchor_pts"])*100,9))
        require(abs(utc_us(meta[key])-expected) <= 1, f"QA-2 proxy {key}")
    return pts
