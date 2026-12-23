"""Local QA-1.2 oracle for the actual CPU Proxy 2.0 output of QA-1.1 fixtures."""
import argparse
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import json
from pathlib import Path
import subprocess

from dev.qa_media.__main__ import MANIFEST, inspect, run as generate, verify_integrity
from dev.qa_media.validate import audio, decode, digest, reference_picture
from dev.soak.media import CLOCK, require
from proxy.coordinator import Generation
from proxy.profile import Profile
from proxy.timeline import RecorderEpoch

REFERENCE = Path(__file__).resolve().parents[1] / "docs/evidence/qa-1.1/run-a.json"
ANCHOR = datetime(2026, 1, 1, tzinfo=timezone.utc)
ANCHOR_US = 1767225600000000
POLICIES = {"source": 1, "half": 2}


def profile(policy):
    return Profile(height=144, kbps=3500, gop=25, fps=policy, codec="h264",
                   audio="copy", backend="cpu", cpu_preset="medium")


def session(source, policy):
    return f"qa12-{source['channel']}-{policy}"


def verified_input(folder):
    """Retain the accepted transport, decoded content and timing fingerprints."""
    previous = json.loads(REFERENCE.read_text())
    require(digest(MANIFEST.read_bytes()) == previous["manifest_sha256"], "QA-1.1 manifest")
    verify_integrity(folder, previous)
    result = inspect(folder)
    require(len(result["results"]) == len(previous["results"]) == 10, "QA-1.1 channel count")
    for actual, expected in zip(result["results"], previous["results"]):
        require(actual["channel"] == expected["channel"] and actual["timing"] == expected["timing"],
                "QA-1.1 channel/timing")
        require(actual["video"]["decoded_sha256"] == expected["video"]["decoded_sha256"],
                "QA-1.1 video fingerprint")
        require([t["decoded_sha256"] for t in actual["audio"]] ==
                [t["decoded_sha256"] for t in expected["audio"]], "QA-1.1 audio fingerprints")
    return result


def probe(path, *args):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", *args,
        "-of", "json", str(path),
    ], timeout=30))


def marker(frame, width, top, count):
    number = 0
    for bit in range(count):
        x = 12 + 24 * bit
        patch = [sample for y in range(top, top + 8)
                 for sample in frame[y*width+x:y*width+x+8]]
        level = sum(patch) / len(patch)
        require(level < 40 or level > 215, "ambiguous Proxy marker")
        number |= int(level > 215) << bit
    return number


def picture(path, source, ordinals):
    """Compare to original ordinals, including half-rate frame-to-frame motion."""
    spec = source["video"]
    width, height = spec["width"], spec["height"]
    luma = width * height
    chroma = luma // 4
    size = luma + 2 * chroma
    raw = decode(path, "0:v:0", ["-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-f", "rawvideo"])
    expected = reference_picture(width, height, spec["fps"], spec["frame_count"])
    require(len(raw) == len(ordinals) * size, "Proxy frame count")
    require(len(expected) == spec["frame_count"] * size, "reference frame count")
    planes = [("Y", 0, width, height, 56, 8),
              ("U", luma, width//2, height//2, 28, 4),
              ("V", luma + chroma, width//2, height//2, 28, 4)]
    records = []
    previous = previous_expected = None
    for n, ordinal in enumerate(ordinals):
        frame = raw[n*size:(n+1)*size]
        target = expected[ordinal*size:(ordinal+1)*size]
        require(marker(frame, width, 12, 4) == source["slot"], "Proxy channel marker")
        require(marker(frame, width, 36, 5) == ordinal, "Proxy original frame ordinal")
        record = {"ordinal": ordinal, "planes": {}}
        for plane, offset, stride, rows, top, tile in planes:
            start, stop = offset + top*stride, offset + rows*stride
            candidate, reference = frame[start:stop], target[start:stop]
            if plane == "Y":
                if previous is not None:
                    change = sum(abs(a-b) for a, b in zip(candidate, previous))
                    expected_change = sum(abs(a-b) for a, b in zip(reference, previous_expected))
                    require(expected_change > 0, "reference motion")
                    ratio = change / expected_change
                    require(0.65 <= ratio <= 1.50, f"Proxy motion at ordinal {ordinal}: {ratio:.3f}")
                    record["motion_ratio"] = ratio
                previous, previous_expected = candidate, reference
            errors = [abs(a-b) for a, b in zip(candidate, reference)]
            mae = sum(errors) / len(errors)
            max_tile = max(sum(sum(errors[row*stride+x:row*stride+x+tile])
                               for row in range(y, y+tile)) / (tile*tile)
                           for y in range(0, rows-top, tile) for x in range(0, stride, tile))
            require(mae <= 4 and max_tile <= 25,
                    f"Proxy reference picture at ordinal {ordinal}, {plane}: MAE {mae:.3f}, tile {max_tile:.3f}")
            record["planes"][plane] = {"mae": mae, "max_tile_mae": max_tile}
        records.append(record)
    return {"frames": records, "decoded_sha256": digest(raw)}


def validate_case(path, metadata, original, source, policy):
    """Check one closed segment for this 1.28 s source (<2 s HLS target)."""
    require(path.is_file(), "missing Proxy segment")
    step = POLICIES[policy]
    spec = source["video"]
    ordinals = list(range(0, spec["frame_count"], step))
    original_pts = [spec["pts"][n] for n in ordinals]
    data = probe(path, "-show_streams", "-show_packets")
    streams = data["streams"]
    require([s["codec_type"] for s in streams] == ["video", "audio", "audio"], "Proxy stream layout")
    v = streams[0]
    fps = Fraction(spec["fps"]) / step
    require(v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p" and
            (v["width"], v["height"]) == (spec["width"], spec["height"]), "Proxy video profile")
    require(all(s["time_base"] == "1/90000" for s in streams), "Proxy time base")
    for stream, track in zip(streams[1:], source["audio"]):
        require(stream["codec_name"] == "aac" and int(stream["sample_rate"]) == track["sample_rate"]
                and stream["channels"] == track["channels"], "Proxy audio profile")
    # Count real decoded presentations before checking CFR/profile metadata.
    # Rawvideo output must not duplicate frames to fill gaps in the timeline.
    presented = [int(f["pts"]) for f in probe(path, "-select_streams", "v:0", "-show_frames",
                                                      "-show_entries", "frame=pts")["frames"]]
    require(len(presented) == len(original_pts), "Proxy frame count (presentation)")
    pictures = picture(path, source, ordinals)
    require(v["avg_frame_rate"] == f"{fps.numerator}/{fps.denominator}", "Proxy video FPS")
    tracks = audio(path, source)  # Same full-duration AAC copy for both FPS policies.
    packets = [[p for p in data["packets"] if p["stream_index"] == s["index"]] for s in streams]
    require(sorted(int(p["pts"]) for p in packets[0]) == presented, "Proxy packet/presentation PTS")
    offset = presented[0] - original_pts[0]
    require(presented == [pts + offset for pts in original_pts], "Proxy video PTS offset")
    expected_frames = [[n, orig, pts] for n, orig, pts in zip(ordinals, original_pts, presented)]
    require(metadata["frames"] == expected_frames, "Proxy exact frame map")
    require(metadata["mux_offset_ticks"] == offset, "Proxy map offset")
    require(metadata["contract_version"] == "2.0" and metadata["session"] == session(source, policy)
            and metadata["source"] == "proxy" and metadata["closed"] is True and metadata["backend"] == "cpu"
            and metadata["sequence"] == metadata["proxy_generation"] == metadata["original_timeline_id"]
            == metadata["discontinuity"] == 0 and metadata["frame_step"] == step
            and metadata["fps"] == spec["fps"], "Proxy segment identity")
    end = spec["pts"][-1] + (spec["pts"][1] - spec["pts"][0])
    require(metadata["original_ticks"] == [original_pts[0], end]
            and metadata["proxy_ticks"] == [presented[0], end + offset], "Proxy half-open spans")
    require(metadata["original_pts"] == metadata["start_original_pts"] == spec["pts"][0]
            and metadata["elapsed_us"] == 0 and metadata["utc_anchor_us"] == ANCHOR_US
            and datetime.fromisoformat(metadata["utc_anchor"]) == ANCHOR
            and datetime.fromisoformat(metadata["program_date_time"]) == ANCHOR
            and datetime.fromisoformat(metadata["utc_end"]) == ANCHOR + timedelta(
                microseconds=round(Fraction((end-original_pts[0])*100, 9)))
            and Fraction(str(metadata["duration"])) == Fraction(end-original_pts[0], CLOCK),
            "Proxy UTC/duration map")
    require(metadata["tracks"] == [{k: s[k] for k in ("index", "codec_type", "codec_name", "time_base")}
                                   for s in streams], "Proxy track map")
    for index, (track, measured) in enumerate(zip(source["audio"], tracks)):
        audio_packets = packets[index+1]
        expected_pts = [pts + offset for pts in track["pts"]]
        require([int(p["pts"]) for p in audio_packets] == expected_pts
                and [int(p["dts"]) for p in audio_packets] == expected_pts
                and all(int(p["duration"]) == track["pts"][1]-track["pts"][0] for p in audio_packets),
                f"Proxy audio track {index}: PTS or duration")
        original_aac = decode(original, f"0:a:{index}", ["-c:a", "copy", "-f", "adts"])
        proxy_aac = decode(path, f"0:a:{index}", ["-c:a", "copy", "-f", "adts"])
        require(proxy_aac == original_aac, f"Proxy audio track {index}: AAC copy")
        original_pcm = decode(original, f"0:a:{index}", ["-c:a", "pcm_s16le", "-f", "s16le"])
        require(measured["decoded_sha256"] == digest(original_pcm), f"Proxy audio track {index}: PCM copy")
        measured["aac_sha256"] = digest(proxy_aac)
        measured["pts"] = expected_pts
    original_raw = decode(original, "0:v:0", ["-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-f", "rawvideo"])
    frame_size = spec["width"] * spec["height"] * 3 // 2
    selected = b"".join(original_raw[n*frame_size:(n+1)*frame_size] for n in ordinals)
    return {"channel": source["channel"], "policy": policy, "session": session(source, policy),
            "segment_sha256": digest(path.read_bytes()), "frames": expected_frames,
            "pictures": pictures["frames"], "decoded_video_sha256": pictures["decoded_sha256"],
            "selected_original_video_sha256": digest(selected),
            "audio": tracks, "mux_offset_ticks": offset,
            "original_ticks": metadata["original_ticks"], "proxy_ticks": metadata["proxy_ticks"]}


def validate_playlist(path, metadata, segment_name):
    """The published one-segment playlist must describe the validated map."""
    lines = path.read_text().splitlines()
    require("#EXT-X-ENDLIST" in lines and "#EXT-X-MEDIA-SEQUENCE:0" in lines,
            "Proxy playlist completion/sequence")
    require([line for line in lines if line and not line.startswith("#")] == [segment_name],
            "Proxy playlist segment list")
    require([line.removeprefix("#EXT-X-PROGRAM-DATE-TIME:") for line in lines
             if line.startswith("#EXT-X-PROGRAM-DATE-TIME:")] == [metadata["program_date_time"]],
            "Proxy playlist PDT")
    require([Fraction(line.removeprefix("#EXTINF:").split(",", 1)[0]) for line in lines
             if line.startswith("#EXTINF:")] == [Fraction(str(metadata["duration"]))],
            "Proxy playlist duration")


def produce(root, original, source, policy):
    original_start = source["video"]["pts"][0]
    epoch = RecorderEpoch.from_observer({
        "session": session(source, policy), "utc_anchor_us": ANCHOR_US, "discontinuity": 0,
        "elapsed_us": 0, "original_pts": original_start, "fps": source["video"]["fps"],
    }, 0, original_start)
    generation = Generation(epoch)
    require(generation.start(root, profile(policy))["state"] == "RUNNING", "Proxy start")
    try:
        payload = original.read_bytes()
        for start in range(0, len(payload), 32712):
            require(generation.offer(payload[start:start+32712]), "Proxy declined input")
        status = generation.branch.finish()
        require(not status["failure"] and status["exit"] == 0, f"Proxy failed: {status}")
        packet = generation.outbox.poll()
        require(packet is not None, "missing closed Proxy segment")
        key, raw, media = packet
        meta = json.loads(raw)
        path = generation.branch.directory / "000000000.ts"
        require(path.is_file(), "missing closed Proxy segment file")
        require(path.read_bytes() == media and path.with_suffix(".json").read_bytes() == raw
                and key["ts_sha256"] == digest(media) and key["content_sha256"] == digest(raw),
                "Proxy delivery identity")
        result = validate_case(path, meta, original, source, policy)
        validate_playlist(generation.branch.directory / "index.m3u8", meta, path.name)
        require(generation.outbox.ack(dict(key, type="ack", status="stored")), "Proxy delivery ACK")
        require(generation.outbox.poll() is None, "unexpected extra segment")
        final = generation.finish(0)
        require(final["state"] == "COMPLETED" and final["confirmed"] == 1 and not final["losses"]
                and final["last_confirmed_range"] == meta["original_ticks"], "Proxy completion")
        result["segment"] = str(path.relative_to(root))
        result["final"] = final
        return result
    finally:
        if generation.final is None:
            generation.finish(0)


def run(out, inputs=None):
    out.mkdir(parents=True, exist_ok=False)
    if inputs is None:
        inputs = out / "input"
        generate(inputs)
    reference = verified_input(inputs)
    results = []
    for policy in POLICIES:
        for source in reference["manifest"]["sources"]:
            results.append(produce(out, inputs / source["file"], source, policy))
    evidence = {"manifest_sha256": digest(MANIFEST.read_bytes()),
                "tools": reference["tools"], "profiles": {p: vars(profile(p)) for p in POLICIES},
                "results": results}
    (out / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--input", type=Path, help="existing accepted QA-1.1 input directory")
    args = parser.parse_args()
    run(args.out, args.input)
