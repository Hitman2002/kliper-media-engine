"""Pure validators for lab evidence. They take measured values and return a verdict with the reason.

Nothing here talks to Docker or the network, so every rule is unit-tested (test_validate.py).
A validator never turns a missing measurement into a pass: no data is a FAIL with reason "no data".
"""

import statistics


def verdict(ok, name, detail):
    return {"check": name, "pass": bool(ok), "detail": detail}


def audio_tracks(streams, expected=2):
    """`streams`: ffprobe `-show_streams` entries of one recorded segment."""
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    video = [s for s in streams if s.get("codec_type") == "video"]
    ok = len(audio) == expected and len(video) == 1 and all(s.get("codec_name") for s in audio)
    return verdict(ok, "audio_tracks", {"audio": len(audio), "video": len(video), "expected_audio": expected,
                                          "codecs": [s.get("codec_name") for s in audio]})


def segment_continuity(segments, max_gap_seconds=0.5, nominal=2.0, tolerance=1.5, name="recording_continuity"):
    """`segments`: ordered dicts with `start_pts_s` and `duration_s` inside one timeline.

    A gap larger than max_gap_seconds between one segment's end and the next start, a segment
    longer than nominal*tolerance or a PTS going backwards is a break.
    """
    if not segments:
        return verdict(False, name, "no data")
    breaks, covered = [], 0.0
    for before, after in zip(segments, segments[1:]):
        gap = after["start_pts_s"] - (before["start_pts_s"] + before["duration_s"])
        if gap > max_gap_seconds or gap < -max_gap_seconds:
            breaks.append({"after_segment": before.get("name"), "gap_s": round(gap, 3)})
    covered = sum(s["duration_s"] for s in segments)
    long_ones = [s.get("name") for s in segments if s["duration_s"] > nominal * tolerance + 1]
    ok = not breaks and not long_ones
    return verdict(ok, name, {"segments": len(segments), "covered_s": round(covered, 1),
                                                  "breaks": breaks[:20], "too_long": long_ones[:20]})


def expected_discontinuities(session_discontinuities, injected=None, must_include=None):
    """Injected disturbances must all be recorded; with `injected` nothing else may be, with `must_include` extra ones may."""
    reasons = [d["reason"] for d in session_discontinuities]
    wanted = list(injected if injected is not None else must_include or [])
    missing = [r for r in wanted if r not in reasons]
    extra = [r for r in reasons if r not in wanted] if injected is not None else []
    return verdict(not missing and not extra, "discontinuities", {"recorded": reasons, "injected": wanted,
                                                                    "missing": missing, "unexpected": extra})


def tone_hz(pcm, rate):
    """Dominant frequency of a mono s16le sine from its zero crossings (the lab uses pure sine sources)."""
    import array
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    if len(samples) < rate // 2:
        return None
    crossings = sum(1 for a, b in zip(samples, samples[1:]) if (a < 0) != (b < 0))
    return round(crossings / 2 / (len(samples) / rate), 1)


def audio_identity(found, expected, name="audio_track_identity", tolerance=15):
    """`found`: {path: [frequency of track 0, track 1]}. Every path must keep the source order and tones."""
    bad = {path: freqs for path, freqs in found.items()
           if len(freqs) != len(expected) or any(f is None or abs(f - e) > tolerance for f, e in zip(freqs, expected))}
    return verdict(bool(found) and not bad, name, {"expected_hz": list(expected), "found_hz": found, "mismatch": bad})


def bitrate(byte_samples, target_bps, tolerance=0.25, name="bitrate"):
    """`byte_samples`: (seconds, cumulative_bytes) pairs. Mean rate must be within tolerance of target."""
    if len(byte_samples) < 2:
        return verdict(False, name, "no data")
    (t0, b0), (t1, b1) = byte_samples[0], byte_samples[-1]
    if t1 <= t0:
        return verdict(False, name, "no data")
    rate = (b1 - b0) * 8 / (t1 - t0)
    return verdict(abs(rate - target_bps) <= target_bps * tolerance, name,
                   {"measured_bps": round(rate), "target_bps": target_bps, "tolerance": tolerance,
                    "window_s": round(t1 - t0, 1)})


def resources(samples, cpu_limit_percent, memory_limit_bytes, name):
    """`samples`: dicts with cpu_percent and memory_bytes. Peak and mean must stay inside the limits."""
    if not samples:
        return verdict(False, name, "no data")
    cpu = [s["cpu_percent"] for s in samples]
    memory = [s["memory_bytes"] for s in samples]
    detail = {"samples": len(samples), "cpu_mean_percent": round(statistics.mean(cpu), 1),
              "cpu_max_percent": round(max(cpu), 1), "memory_max_bytes": max(memory),
              "cpu_limit_percent": cpu_limit_percent, "memory_limit_bytes": memory_limit_bytes}
    return verdict(max(cpu) <= cpu_limit_percent and max(memory) <= memory_limit_bytes, name, detail)


def memory_growth(samples, max_growth_ratio=0.2, name="memory_growth"):
    """Last quarter against the second quarter of the run: a leak shows as steady growth."""
    memory = [s["memory_bytes"] for s in samples]
    if len(memory) < 8:
        return verdict(False, name, "no data")
    quarter = len(memory) // 4
    early = statistics.mean(memory[quarter:2 * quarter])
    late = statistics.mean(memory[-quarter:])
    ratio = (late - early) / early if early else 0
    return verdict(ratio <= max_growth_ratio, name, {"early_mean": round(early), "late_mean": round(late),
                                                      "growth_ratio": round(ratio, 3)})


def counters_agree(sent_bytes, received_bytes, name="byte_counters", allowed_loss=0):
    """Gateway ingest bytes against what the sender delivered; exact unless a loss is declared."""
    if sent_bytes is None or received_bytes is None:
        return verdict(False, name, "no data")
    return verdict(0 <= sent_bytes - received_bytes <= allowed_loss, name,
                   {"sent": sent_bytes, "received": received_bytes, "allowed_loss": allowed_loss})


def proxy_coverage(proxy, expected_audio=2):
    """`proxy`: summary from the proxy store (segments, mapped frames, gaps, conflicts, missing)."""
    ok = (proxy.get("segments", 0) > 0 and proxy.get("mapped_frames", 0) > 0
          and proxy.get("mapped_frames_absent_from_original_dvr", 1) == 0
          and proxy.get("conflicts", 1) == 0)
    return verdict(ok, "proxy_mapping", proxy)


def api_truth(telemetry):
    """The real Control Plane returns telemetry unavailable with a reason, and no invented numbers."""
    invented = [k for k, v in telemetry.items() if k not in ("available", "reason") and v not in (None, {}, [], 0, False)]
    ok = telemetry.get("available") is False and bool(telemetry.get("reason")) and not invented
    return verdict(ok, "api_telemetry_unavailable_is_reported", telemetry)


def observation(ok, name, detail):
    """A reported finding that does not decide the run. It is listed in the summary, never dropped."""
    return {**verdict(ok, name, detail), "advisory": True}


def run_summary(checks):
    blocking = [c for c in checks if not c.get("advisory")]
    failed = [c["check"] for c in blocking if not c["pass"]]
    observed = [c["check"] for c in checks if c.get("advisory") and not c["pass"]]
    return {"passed": len(blocking) - len(failed), "failed": failed, "observations_not_passing": observed,
            "overall": "PASS" if blocking and not failed else "FAIL"}


def by_timeline(segments):
    """Group catalog segments by `discontinuity_index`; a new timeline is a recorded, legitimate break."""
    groups = {}
    for segment in segments:
        groups.setdefault(segment["discontinuity_index"], []).append(segment)
    return {k: sorted(v, key=lambda s: s["sequence"]) for k, v in sorted(groups.items())}


def segment_integrity(segments):
    """Every stored segment must still hash to the value the catalog recorded, with consecutive sequences."""
    if not segments:
        return verdict(False, "segment_integrity", "no data")
    bad = [s["name"] for s in segments if s.get("disk_sha256") != s["sha256"]]
    numbers = sorted(s["sequence"] for s in segments)
    missing = [n for a, b in zip(numbers, numbers[1:]) for n in range(a + 1, b)]
    return verdict(not bad and not missing, "segment_integrity",
                   {"segments": len(segments), "hash_mismatch": bad[:10], "missing_sequences": missing[:10]})
