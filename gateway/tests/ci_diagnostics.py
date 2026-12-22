"""Failure-only diagnostics for gateway CI tests. Nothing here changes what a test asserts.

Used by `broadcast_probe.py` and `test_gateway.py` to explain a failure that has already
happened: decoder stderr, a structural report of the captured MPEG-TS, the gateway health fields
that describe rejection, and a short per-attempt timeline. Text is bounded and scrubbed; health is
copied through an allowlist, so a passphrase, token or stream key can never be echoed.
When `KLIPER_DIAG_DIR` is set (CI sets it and uploads the directory on failure) a failed sample
and a JSON report are also written there. The test streams are synthetic (`testsrc2`, `sine`).
"""
import json
import os
from pathlib import Path
import re
import shutil
import time
import uuid

DIAG_DIR_ENV = "KLIPER_DIAG_DIR"
TS_PACKET = 188
SYNC = 0x47
NULL_PID = 0x1FFF

# The only health fields copied out. Reservation state is not exposed by the gateway; the
# reject reason and counter are the closest observable (`handshake_failed_or_timeout` is what
# reservation expiry records).
HEALTH_KEYS = (
    "state", "overall_ready", "signal_present", "process_alive", "writer_alive", "rejected",
    "last_reject_reason", "connect_attempts", "connect_attempt_limit", "reconnect_attempts",
    "bind_failures", "heartbeat_epoch", "last_packet_epoch", "received_bytes",
    "output_written_bytes", "output_dropped_bytes", "queue_occupancy_bytes",
    "queue_high_water_bytes", "continuity_ok", "output_discontinuities", "packet_loss",
)
SRT_KEYS = ("active", "connection_index", "connection_received_packets",
            "runtime_session_received_packets", "runtime_session_detected_loss_packets",
            "runtime_session_unrecoverable_drop_packets")

# A key, an optional closing quote (JSON), a `=` or `:` separator, then the whole value: a quoted
# string (spaces allowed), an `Authorization`-style `<scheme> <credential>` pair, or a bare word.
_SECRET = re.compile(
    r"(?i)(pass(?:phrase|word)?|secret|token|authorization|api[_-]?key|streamid|stream_id)"
    r"[\"']?\s*[=:]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|(?:(?:bearer|basic|digest|token)\s+)?[^\s&,;\"']+)")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def scrub(text, limit=1800):
    """Bounded text with secret-looking assignments and control characters removed."""
    text = _CONTROL.sub("?", text or "")
    text = _SECRET.sub(lambda m: m.group(1) + "=[redacted]", text)
    return text if len(text) <= limit else "…" + text[-limit:]


def host_load():
    try:
        one, five, fifteen = os.getloadavg()
    except OSError:
        return {}
    return {"load1": round(one, 2), "load5": round(five, 2), "load15": round(fifteen, 2),
            "cpus": os.cpu_count()}


def health_subset(path):
    """Allowlisted view of a gateway health file; never raises."""
    try:
        health = json.loads(Path(path).read_text())
    except Exception as error:  # a missing or half-written file is itself evidence
        return {"health_error": type(error).__name__}
    picked = {key: health.get(key) for key in HEALTH_KEYS if key in health}
    transport = health.get("srt_transport")
    if isinstance(transport, dict):
        picked["srt_transport"] = {key: transport.get(key) for key in SRT_KEYS if key in transport}
    return picked


def ts_report(path):
    """Structure of an MPEG-TS file: alignment, sync bytes, per-PID continuity-counter breaks."""
    size = Path(path).stat().st_size
    report = {"size": size, "size_mod_188": size % TS_PACKET, "packets": size // TS_PACKET,
              "sync_errors": 0, "first_sync_errors": [], "cc_errors": 0, "first_cc_errors": [],
              "pids": {}}
    last_cc = {}
    index = 0
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(TS_PACKET * 4096)
            if not chunk:
                break
            for offset in range(0, len(chunk) - TS_PACKET + 1, TS_PACKET):
                packet = chunk[offset:offset + TS_PACKET]
                if packet[0] != SYNC:
                    report["sync_errors"] += 1
                    if len(report["first_sync_errors"]) < 5:
                        report["first_sync_errors"].append(index)
                    index += 1
                    continue
                pid = ((packet[1] & 0x1F) << 8) | packet[2]
                report["pids"][pid] = report["pids"].get(pid, 0) + 1
                if pid != NULL_PID and packet[3] & 0x10:  # payload present
                    cc = packet[3] & 0x0F
                    previous = last_cc.get(pid)
                    if previous is not None and cc not in (previous, (previous + 1) & 0x0F):
                        report["cc_errors"] += 1
                        if len(report["first_cc_errors"]) < 5:
                            report["first_cc_errors"].append(
                                {"packet": index, "pid": pid, "expected": (previous + 1) & 0x0F, "got": cc})
                    last_cc[pid] = cc
                index += 1
    report["pids"] = {hex(pid): count for pid, count in sorted(report["pids"].items())}
    return report


last_error = None  # type name of the last failed save; evidence is best effort


def diag_dir():
    value = os.environ.get(DIAG_DIR_ENV)
    if not value:
        return None
    path = Path(value)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_sample(source, stem):
    """Copy a failed sample into the diagnostics directory, if one is configured.

    Best effort: any problem returns None and never raises, so collecting evidence cannot replace
    the failure it explains. A partial copy is removed, never reported as a saved sample.
    """
    global last_error
    target = None
    try:
        target_dir = diag_dir()
        if target_dir is None or not Path(source).exists():
            return None
        target = target_dir / f"{stem}-{uuid.uuid4().hex[:8]}.ts"
        shutil.copyfile(source, target)
        if target.stat().st_size != Path(source).stat().st_size:
            raise OSError("incomplete copy")
        return str(target)
    except Exception as error:
        last_error = type(error).__name__
        try:
            if target is not None:
                target.unlink(missing_ok=True)
        except Exception:
            pass
        return None


def save_json(stem, data):
    """Write a JSON report into the diagnostics directory; best effort, never raises."""
    global last_error
    try:
        target_dir = diag_dir()
        if target_dir is None:
            return None
        target = target_dir / f"{stem}-{uuid.uuid4().hex[:8]}.json"
        target.write_text(json.dumps(data, sort_keys=True, indent=1, default=str))
        return str(target)
    except Exception as error:
        last_error = type(error).__name__
        return None


def now():
    return round(time.monotonic(), 3)
