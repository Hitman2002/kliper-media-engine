"""LAB-0A read-only probe for the Clipper integration (v3).

Exactly the six confirmed GET endpoints, with the monitor identity. No other route is ever requested. Tokens
are read from files and never printed or stored.

TWO MODES. "live" is the only mode the command line can reach: it requests exactly the six confirmed GET
endpoints and never sends anything but GET. "fixture" additionally sends the negative authorization probes
of the control routes (POST/PUT/PATCH/DELETE) and is reachable only from the isolated local regression tests
(run(..., mode="fixture")), never against a real guest: the real transport refuses those requests.

TRANSPORT (L-1). The real transport (http_call) talks to exactly http://127.0.0.1:18181, the endpoint of the
agreed network plan, and to nothing else: plain HTTP, GET on the six routes only, no redirect is followed,
environment proxies are ignored, answers are bounded. Local fixture tests use other ports only through
fixture_call, which refuses to work unless the isolated test environment is declared and which the command
line cannot reach.

ONE GATE FOR EVERY REQUEST. run() and poll() send every request through the same Session. After an unexpected
HTTP code (503 first of all), a redirect, a transport error, an empty or malformed answer or any failed
validation, the Session is closed and NO further request is sent, in the single run and in the monitoring.

WHAT COUNTS AS A TECHNICALLY SUCCESSFUL EXECUTION (all of it, or the run fails):
  * preflight: /health/live AND /health/ready answer HTTP 200 with their documented bodies.
  * every required check was executed. A check that did not run is a failure, not a skip.
  * slot 01 exists exactly once, its id is read from the Engine's own answer, is a well formed UUID and the
    channel identity matches the plan. Ids and slots are unique in EVERY list that is read.
  * stable data (id, slot, revision, desired_state, passphrase_configured, full configuration) and the ETags
    are identical at the start, periodically (monitoring) and in a FINAL proof, for every channel. The final
    proof re-reads the list and every channel (ETag and Status included) with the same strictness as the start; without it
    there is no pass, in the single run as in the monitoring.
  * every Status is valid for the package 2 contract: all fields, types, nulls, enumerations, calendar dates
    with time zone, internal consistency. Dynamic values are never compared between reads.

EXECUTION IS NOT ACCEPTANCE. Whether a monitoring campaign meets the agreed quality criteria is a separate
result (Poll.acceptance). The criteria below are PROPOSED and still await bilateral confirmation.

What is recorded: only allow-listed fields of VALIDATED data and redacted results (ids shortened, no
configuration bodies, names, hosts, stream ids, CIDRs, URLs or tokens). An invalid status is never published.
"""

import argparse
import datetime
import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

API = "/api/v1/channels"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
ABSENT = "00000000-0000-4000-8000-000000000000"
FRESH_SECONDS = 15.0  # the Engine's own freshness window (migration 005); the boundary is inclusive
TELEMETRY = {"available": False, "reason": "supervisor_not_connected"}
# The documented bodies of the expected negative answers (package 2: app.py, request_guard.py). A status code alone
# is not the contract: the body must be exactly this, otherwise the run stops. 405 is the framework's own answer
# for a method the route does not define (DELETE).
NEGATIVE_BODIES = {
    401: {"detail": "Authentication required"},
    403: {"detail": "Management permission required"},
    404: {"detail": "Channel not found"},
    405: {"detail": "Method Not Allowed"},
    422: {"detail": "Invalid request configuration"},
}
EXPECTED_IDENTITY = {"mode": "listener", "bind_host": "127.0.0.1", "bind_port": 12020}
LAB_ENDPOINT = "http://127.0.0.1:18181"  # the only endpoint the real transport accepts
FIXTURE_ENV = "KLIPER_LAB0A_FIXTURE_ENV"  # must equal FIXTURE_ENV_VALUE for fixture_call
FIXTURE_ENV_VALUE = "isolated-local"
MAX_RESPONSE_BYTES = 1 << 20
VERIFY_EVERY_SECONDS = 60.0
# PROPOSED acceptance criteria for a monitoring campaign. NOT formally accepted: awaiting both sides.
PROPOSED_MIN_OK_PERCENT = 95
PROPOSED_MAX_CONSECUTIVE_NON_OK = 2
ALLOWED_PATH = re.compile(r"/(health/(live|ready)|api/v1/channels(/[0-9A-Za-z-]{1,40}(/(status|telemetry))?)?)")
TIMESTAMP = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?(Z|[+-](\d{2}):(\d{2}))"
)

# Enumerations of the package 2 contract (migrations 003 to 005 and database.runtime_status).
DESIRED_STATES = ("stopped", "running")
SOURCES = ("simulation", "systemd", "none")
OBSERVED_STATES = ("unknown", "stopped", "listening", "streaming", "connecting", "running", "failed", "orphaned")
PROCESS_HEALTHS = ("unknown", "inactive", "exited", "healthy", "degraded")
STATUS_KEYS = (
    "desired_state", "observed_state", "process_health", "source", "reliable", "age_seconds",
    "runtime_generation", "applied_revision", "last_confirmed_state", "last_confirmed_health", "confirmed_at",
    "confirmed_generation", "quarantined", "quarantine_reason", "quarantine_since", "quarantine_generation",
    "exit_confirmed",
)  # fmt: skip
STATUS_BOOLS = ("reliable", "quarantined", "exit_confirmed")
STATUS_COUNTERS = ("runtime_generation", "applied_revision", "confirmed_generation", "quarantine_generation")
STATUS_TIMES = ("confirmed_at", "quarantine_since")
CHANNEL_KEYS = ("id", "slot", "configuration", "revision", "passphrase_configured", "status")

REQUIRED = (
    "preflight/live", "preflight/ready",
    "auth/list none", "auth/list wrong",
    "list/monitor", "slot01/identity", "channel/monitor", "status/monitor", "telemetry/monitor",
    "auth/channel none", "auth/status wrong", "auth/telemetry none",
    "channel/unknown", "status/unknown", "telemetry/unknown", "channel/malformed",
    "mutation/POST monitor", "mutation/POST none", "mutation/POST wrong",
    "mutation/PUT monitor", "mutation/PUT none", "mutation/PUT wrong",
    "mutation/PATCH monitor", "mutation/PATCH none", "mutation/PATCH wrong",
    "mutation/start monitor", "mutation/start none", "mutation/start wrong",
    "mutation/stop monitor", "mutation/stop none", "mutation/stop wrong",
    "mutation/restart monitor", "mutation/restart none", "mutation/restart wrong",
    "mutation/DELETE monitor",
    "stable/unchanged channels", "stable/unchanged slot01", "stable/etag",
    "status/shape", "telemetry/contract",
)  # fmt: skip

REQUIRED_LIVE = tuple(c for c in REQUIRED if not c.startswith("mutation/"))
REQUIRED_FIXTURE = REQUIRED
MODES = {"live": REQUIRED_LIVE, "fixture": REQUIRED_FIXTURE}


# ----------------------------------------------------------------------------------------------- validation


class Invalid(ValueError):
    """An answer that does not honour the documented contract. Never turned into a status."""


class Violation(Invalid):
    """Stable data, an ETag or a status changed or is invalid in the proof; names the check that failed."""

    def __init__(self, case, message):
        super().__init__(message)
        self.case = case


def classify(status):
    """Reliability and staleness of one VALIDATED /status body. Returns (verdict, reason).

    This is not a validator: call validate_status first. An invalid answer is a failure of the read, never
    a verdict. STALE here is the Engine reporting reliable=true with an age outside its own 15 s window (or
    no age). The Clipper display also shows STALE for its last good data once reads fail; that is the
    client's rule and cannot occur in this probe, which stops at the first failed read.
    """
    if not status.get("reliable"):
        return "UNKNOWN", "engine says reliable=false: show nothing but unknown"
    if status.get("quarantined"):
        return "UNKNOWN", "quarantined"
    age = status.get("age_seconds")
    if age is None or age > FRESH_SECONDS:
        return "STALE", "reliable but age_seconds missing or beyond the 15 s window"
    return "OK", "reliable, not quarantined, fresh"


def redact(text):
    """Defence in depth for any free text: drop anything shaped like a credential or a session URI."""
    return re.sub(r"(?i)(session|token|secret|passphrase)=[^&\s\"]+", r"\1=<redacted>", text)


def short(value):
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", lambda m: m.group()[:8] + "…", value)


def valid_timestamp(value):
    """RFC 3339 date-time with an explicit time zone and a real calendar date and time."""
    match = TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return False
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    if match.group(10) is not None and (int(match.group(9)) > 23 or int(match.group(10)) > 59):
        return False
    try:
        datetime.datetime(year, month, day, hour, minute, second)
    except ValueError:
        return False
    return True


def strict_equal(left, right):
    """Equality that never lets Python's bool == int (False == 0, True == 1) or int == float hide a difference.

    Types must be identical all the way down; dictionaries need the same keys, lists the same length.
    """
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(strict_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(strict_equal(a, b) for a, b in zip(left, right))
    return left == right


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _word(value, allowed):
    return isinstance(value, str) and value in allowed


def validate_status(status):
    """Strict shape and internal consistency of one Status. Returns a list of problems (empty = valid)."""
    if not isinstance(status, dict):
        return ["not an object"]
    missing = [k for k in STATUS_KEYS if k not in status]
    extra = sorted(str(k) for k in status if k not in STATUS_KEYS)
    if missing or extra:
        return (["missing: " + ", ".join(missing)] if missing else []) + (
            ["unexpected: " + ", ".join(extra)] if extra else []
        )
    problems = []
    if not _word(status["desired_state"], DESIRED_STATES):
        problems.append("desired_state is not stopped or running")
    if not _word(status["source"], SOURCES):
        problems.append("source is not one of simulation, systemd, none")
    if not _word(status["observed_state"], OBSERVED_STATES):
        problems.append("observed_state is not a known state")
    if not _word(status["process_health"], PROCESS_HEALTHS):
        problems.append("process_health is not a known health")
    for key in ("last_confirmed_state", "last_confirmed_health"):
        allowed = OBSERVED_STATES if key == "last_confirmed_state" else PROCESS_HEALTHS
        if status[key] is not None and not _word(status[key], allowed):
            problems.append(f"{key} is not a known value or null")
    for key in STATUS_BOOLS:
        if not isinstance(status[key], bool):
            problems.append(f"{key} is not a boolean")
    for key in STATUS_COUNTERS:
        value = status[key]
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            problems.append(f"{key} is not a non-negative integer or null")
    age = status["age_seconds"]
    if age is not None and (not _number(age) or age < 0):
        problems.append("age_seconds is not a non-negative finite number or null")
    for key in STATUS_TIMES:
        value = status[key]
        if value is not None and not valid_timestamp(value):
            problems.append(f"{key} is not a real RFC 3339 date-time with a time zone, or null")
    reason = status["quarantine_reason"]
    if reason is not None and not isinstance(reason, str):
        problems.append("quarantine_reason is not a string or null")
    if problems:
        return problems
    # Internal consistency, exactly as the Engine builds a Status (database.runtime_status).
    if status["reliable"]:
        if status["quarantined"]:
            problems.append("reliable but quarantined")
        if "unknown" in (status["observed_state"], status["process_health"]):
            problems.append("reliable with an unknown state or health")
    else:
        if status["exit_confirmed"]:
            problems.append("exit_confirmed without a reliable status")
        if status["applied_revision"] is not None:
            problems.append("applied_revision without a reliable status")
        if status["process_health"] != "unknown":
            problems.append("process_health is known although the status is not reliable")
        expected = "orphaned" if status["quarantined"] else "unknown"
        if status["observed_state"] != expected:
            problems.append(f"observed_state is not {expected} for an unreliable status")
    if status["quarantined"] and not reason:
        problems.append("quarantined without a reason")
    return problems


def parse_json(text):
    try:
        return json.loads(text)
    except ValueError as error:
        raise Invalid("not JSON") from error


def check_channel(channel):
    """One Channel of the documented shape with a valid status. Raises Invalid."""
    if not isinstance(channel, dict) or any(k not in channel for k in CHANNEL_KEYS):
        raise Invalid("a channel does not have the documented shape")
    if not isinstance(channel["id"], str) or not UUID_RE.fullmatch(channel["id"]):
        raise Invalid("a channel id is not a UUID")
    if isinstance(channel["slot"], bool) or not isinstance(channel["slot"], int) or channel["slot"] < 1:
        raise Invalid("a channel slot is not a positive integer")
    if isinstance(channel["revision"], bool) or not isinstance(channel["revision"], int) or channel["revision"] < 0:
        raise Invalid("a channel revision is not a non-negative integer")
    if not isinstance(channel["configuration"], dict) or not isinstance(channel["passphrase_configured"], bool):
        raise Invalid("a channel does not have the documented shape")
    problems = validate_status(channel["status"])
    if problems:
        raise Invalid("a status is not valid: " + problems[0])
    return channel


def parse_channels(text):
    """The channel list: a list of valid channels with UNIQUE ids and UNIQUE slots. Raises Invalid."""
    channels = parse_json(text)
    if not isinstance(channels, list):
        raise Invalid("the list is not a list")
    for channel in channels:
        check_channel(channel)
    if len({c["id"] for c in channels}) != len(channels):
        raise Invalid("duplicate channel ids in the list")
    if len({c["slot"] for c in channels}) != len(channels):
        raise Invalid("duplicate slots in the list")
    return channels


def stable(channel):
    """Everything about a channel that a read-only probe must leave exactly as it was."""
    return {
        "id": channel["id"],
        "slot": channel["slot"],
        "revision": channel["revision"],
        "passphrase_configured": channel["passphrase_configured"],
        "desired_state": channel["status"]["desired_state"],
        "configuration": channel["configuration"],
    }


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def project_status(status):
    """Allow-listed monitoring fields of a VALIDATED status, for the record. Dynamic, never compared."""
    age = status.get("age_seconds")
    return {
        "desired_state": status.get("desired_state"),
        "observed_state": status.get("observed_state"),
        "process_health": status.get("process_health"),
        "reliable": status.get("reliable"),
        "quarantined": status.get("quarantined"),
        "exit_confirmed": status.get("exit_confirmed"),
        "age_seconds_rounded": None if age is None else round(age),
        "verdict": classify(status)[0],
    }


# ---------------------------------------------------------------------------------------- the one gate


class Halt(Exception):
    """Unexpected answer or failure: the Session is closed and nothing more is requested."""


class Session:
    """Every request of run() and poll() passes here. After a halt nothing is sent, whatever the caller does."""

    def __init__(self, call):
        self._call = call
        self.closed = False
        self.requests = 0

    def close(self):
        self.closed = True

    def request(self, method, path, token, body=None):
        if self.closed:
            raise Halt("a request was attempted after the session was closed")
        self.requests += 1
        try:
            return self._call(method, path, token, body)
        except TransportRefused:
            self.closed = True
            raise
        except Exception as error:  # a transport that raises is a transport that did not answer
            self.closed = True
            raise Halt(f"{short(path)}: no answer ({type(error).__name__})") from error

    def read(self, path, token, expected=200):
        """A read that must succeed. Any other code ends the session at once."""
        code, text, headers = self.request("GET", path, token)
        if code != expected:
            self.closed = True
            raise Halt(f"{short(path)}: unexpected HTTP {code}, stopped")
        return text, headers


def etag_of(headers):
    for key, value in headers.items():
        if key.lower() == "etag":
            return value
    return None


def health_ok(session, token):
    for path, body in (("/health/live", {"status": "ok"}), ("/health/ready", {"status": "ready"})):
        text, _ = session.read(path, None)
        try:
            if not strict_equal(parse_json(text), body):
                raise Invalid("not the documented body")
        except Invalid as error:
            session.close()
            raise Halt(f"{path}: {error}") from error


def verify_all(session, monitor, baseline=None):
    """The proof, identical at the start, periodically and at the end, in run() and in poll().

    Reads live and ready, the list and every channel by id (with its ETag); the Status inside every one of those
    answers is validated as strictly as the /status route. Returns the stable
    data of all channels. With a baseline, anything different raises Violation. The first failure ends it.
    """
    health_ok(session, monitor)
    text, _ = session.read(API, monitor)
    try:
        channels = parse_channels(text)
    except Invalid as error:
        session.close()
        raise Violation("stable/unchanged channels", f"list: {error}") from error
    current = {c["id"]: stable(c) for c in channels}
    if baseline is not None and not strict_equal(current, baseline):
        session.close()
        raise Violation("stable/unchanged channels", "stable data of a channel changed")
    for channel_id, before in current.items():
        text, headers = session.read(f"{API}/{channel_id}", monitor)
        try:
            channel = check_channel(parse_json(text))
        except Invalid as error:
            session.close()
            raise Violation("stable/unchanged channels", f"channel: {error}") from error
        if not strict_equal(stable(channel), before):
            session.close()
            raise Violation("stable/unchanged channels", "a channel differs between the list and its own read")
        if etag_of(headers) != f'"{before["revision"]}"':
            session.close()
            raise Violation("stable/unchanged channels", "ETag does not name the revision")
    return current


# --------------------------------------------------------------------------------------------- single run


class Run:
    def __init__(self, session, monitor, wrong, expect, pinned, mode):
        self.session, self.monitor, self.wrong, self.mode = session, monitor, wrong, mode
        self.expect, self.pinned = expect, pinned
        self.rows, self.failures, self.executed = [], [], set()
        self.examples, self.summary = {}, {}
        self.names = {monitor: "monitor", wrong: "wrong", None: "none"}

    def record(self, case, ok, request="", identity="", expected="", got=""):
        self.executed.add(case)
        self.rows.append(
            {"case": case, "request": short(request), "identity": identity, "expected": expected, "got": got, "ok": bool(ok)}
        )
        if not ok:
            self.failures.append(f"{case}: expected {expected}, got {got}")
        return ok

    def http(self, case, method, path, token, expected, body=None):
        """One request with an expected answer. FAIL CLOSED: the only way out of this method that lets the run go on
        is an answer whose status is one of the expected ones AND whose body is the documented one for that status.
        Every other answer (another code, an empty, unreadable or different body) is recorded, the Session is closed
        and the run stops before another request is sent."""
        code, text, headers = self.session.request(method, path, token, body)
        wanted = expected if isinstance(expected, tuple) else (expected,)
        ok = code in wanted
        self.record(case, ok, f"{method} {path}", self.names.get(token, "other"), expected, code)
        if not ok:
            self.session.close()
            if code in (200, 201, 202, 204) and 200 not in wanted:
                raise Halt(f"{case}: the request was accepted, the run is stopped")
            raise Halt(f"{case}: unexpected HTTP {code}, the run is stopped")
        if code in NEGATIVE_BODIES:
            self._negative_body(case, code, text)
        elif code != 200:
            self.session.close()  # an expected code this probe has no documented body for: not accepted
            raise Halt(f"{case}: HTTP {code} has no documented body, the run is stopped")
        return code, text, headers

    def _negative_body(self, case, code, text):
        """An expected refusal must carry its documented body; an empty or different one ends the run."""
        try:
            good = strict_equal(parse_json(text), NEGATIVE_BODIES[code])
        except Invalid:
            good = False
        if not good:
            self.record(case + " (body)", False, "", "", f"documented HTTP {code} body", "empty or different body")
            self.session.close()
            raise Halt(f"{case}: HTTP {code} without its documented body, the run is stopped")

    def must_read(self, case, path, token, validator):
        """A 200 read with a validated body. A bad code or body records the failure and ends the run."""
        code, text, headers = self.http(case, "GET", path, token, 200)
        if code != 200:
            self.session.close()
            raise Halt(f"{case}: HTTP {code}, the run is stopped")
        try:
            return validator(text), headers
        except Invalid as error:
            self.record(case + " (body)", False, f"GET {path}", "monitor", "valid body", str(error))
            self.session.close()
            raise Halt(f"{case}: {error}") from error


def run(call, monitor, wrong="wrong-token-for-negative-probe", expect=None, channel_id=None, mode="live"):
    """call(method, path, token, body=None) -> (status, body_text, headers). Returns the Run result."""
    if mode not in MODES:
        raise ValueError("mode must be live or fixture")
    session = Session(call)
    r = Run(session, monitor, wrong, expect or EXPECTED_IDENTITY, channel_id, mode)
    try:
        _run(r)
    except Halt as stop:
        if str(stop) not in "; ".join(r.failures):
            r.failures.append(str(stop))
    except Violation as stop:
        r.record(stop.case, False, "final proof", "monitor", "stable data and ETags identical", str(stop))
    except TransportRefused as stop:
        r.failures.append(f"transport refused: {stop}")
    except (KeyError, TypeError, ValueError, AttributeError):
        r.failures.append("a response did not have the documented shape, the run is stopped")
    except BaseException:
        session.close()  # an unforeseen error must not leave a usable session behind
        raise
    missing = [c for c in MODES[mode] if c not in r.executed]
    for case in missing:
        r.failures.append(f"{case}: required check was not executed")
    r.ok = not r.failures
    if not r.ok:  # nothing unvalidated or half-proven is published
        session.close()  # a failed execution ends the session for good, whatever path led here
        r.examples.clear()
        r.summary.pop("status", None)
    r.summary.update(
        mode=mode, ok=r.ok, failures=r.failures, executed=len(r.executed), required=len(MODES[mode]),
        missing=missing, requests=session.requests,
    )  # fmt: skip
    return r


def _run(r):
    # 1. preflight: both must be 200 with their documented bodies. Anything else ends the run.
    for case, path, body in (
        ("preflight/live", "/health/live", {"status": "ok"}),
        ("preflight/ready", "/health/ready", {"status": "ready"}),
    ):
        code, text, _ = r.http(case, "GET", path, None, 200)
        if code != 200:
            raise Halt(f"{case}: HTTP {code}, the run is stopped")
        try:
            ok = strict_equal(parse_json(text), body)
        except Invalid:
            ok = False
        if not ok:
            r.record(case + " (body)", False, f"GET {path}", "none", "documented body", "other")
            raise Halt(f"{case}: not the documented body")
    for who, token in (("none", None), ("wrong", r.wrong)):
        r.http(f"auth/list {who}", "GET", API, token, 401)

    # 2. the channel list and slot 01, read from the Engine's own answer
    channels, _ = r.must_read("list/monitor", API, r.monitor, parse_channels)
    slot1 = [c for c in channels if c["slot"] == 1]
    cid = slot1[0]["id"] if len(slot1) == 1 else None
    config = slot1[0]["configuration"] if len(slot1) == 1 else {}
    identity = all(k in config and strict_equal(config[k], v) for k, v in r.expect.items())
    pinned = r.pinned is None or cid == r.pinned
    good = len(slot1) == 1 and identity and pinned
    r.record(
        "slot01/identity", good, "GET " + API, "monitor",
        "exactly one slot 01 with a valid UUID, expected identity, unique ids and slots",
        f"slots={len(slot1)} uuid_ok=True unique=True identity_ok={identity} pinned_ok={pinned}",
    )  # fmt: skip
    if not good:
        raise Halt("slot01/identity: not the expected slot 01")
    r.summary["channel_id8"] = cid[:8]
    before_all = {c["id"]: stable(c) for c in channels}
    before = before_all[cid]

    # 3. the per-channel reads and their contracts
    channel, headers = r.must_read("channel/monitor", f"{API}/{cid}", r.monitor, lambda t: check_channel(parse_json(t)))
    consistent = strict_equal(stable(channel), before)
    r.record("stable/unchanged slot01", consistent, f"GET {API}/{cid}", "monitor", "list and channel agree", consistent)
    etag_ok = etag_of(headers) == f'"{before["revision"]}"'
    r.record("stable/etag", etag_ok, f"GET {API}/{cid}", "monitor", f'ETag "{before["revision"]}"', "match" if etag_ok else "mismatch")
    if not (consistent and etag_ok):
        raise Halt("channel/monitor: the channel read disagrees with the list or its ETag")

    status, _ = r.must_read("status/monitor", f"{API}/{cid}/status", r.monitor, parse_json)
    problems = validate_status(status)
    r.record("status/shape", not problems, f"GET {API}/{cid}/status", "monitor", "strict shape", "; ".join(problems) or "ok")
    if problems:
        raise Halt("status/shape: " + problems[0])
    telemetry, _ = r.must_read("telemetry/monitor", f"{API}/{cid}/telemetry", r.monitor, parse_json)
    r.record(
        "telemetry/contract", strict_equal(telemetry, TELEMETRY), f"GET {API}/{cid}/telemetry", "monitor",
        "available=false, supervisor_not_connected (not Gateway metrics)", "ok" if strict_equal(telemetry, TELEMETRY) else "contract changed",
    )  # fmt: skip
    if not strict_equal(telemetry, TELEMETRY):
        raise Halt("telemetry/contract: changed")
    r.http("auth/channel none", "GET", f"{API}/{cid}", None, 401)
    r.http("auth/status wrong", "GET", f"{API}/{cid}/status", r.wrong, 401)
    r.http("auth/telemetry none", "GET", f"{API}/{cid}/telemetry", None, 401)
    r.http("channel/unknown", "GET", f"{API}/{ABSENT}", r.monitor, 404)
    r.http("status/unknown", "GET", f"{API}/{ABSENT}/status", r.monitor, 404)
    r.http("telemetry/unknown", "GET", f"{API}/{ABSENT}/telemetry", r.monitor, 404)
    r.http("channel/malformed", "GET", f"{API}/not-a-uuid", r.monitor, 422)

    # 4. fixture mode only: negative authorization probes of the control routes. Never sent to a real guest.
    if r.mode == "fixture":
        for label, method, path, body in (
            ("POST", "POST", API, {"slot": 2, "name": "x"}),
            ("PUT", "PUT", f"{API}/{cid}/configuration", {"name": "x"}),
            ("PATCH", "PATCH", f"{API}/{cid}/configuration", {"name": "x"}),
            ("start", "POST", f"{API}/{cid}/start", None),
            ("stop", "POST", f"{API}/{cid}/stop", None),
            ("restart", "POST", f"{API}/{cid}/restart", None),
        ):
            for who, token, expected in (("monitor", r.monitor, 403), ("none", None, 401), ("wrong", r.wrong, 401)):
                r.http(f"mutation/{label} {who}", method, path, token, expected, body)
        r.http("mutation/DELETE monitor", "DELETE", f"{API}/{cid}", r.monitor, (403, 405))

    # 5. THE FINAL PROOF, as strict as the monitoring's: list, every channel with its ETag, every embedded Status.
    # 200 on a GET proves nothing by itself, and a refusal with a 403 proves nothing about the state.
    after = verify_all(r.session, r.monitor, before_all)
    r.record("stable/unchanged channels", True, "final proof", "monitor", "all stable data and ETags identical", "identical")
    r.summary["stable_before"], r.summary["stable_after"] = digest(before), digest(after[cid])

    # 6. allow-listed record of validated data
    r.summary["status"] = project_status(status)
    r.examples["status"] = project_status(status)
    r.examples["slot01"] = {
        "id8": cid[:8], "slot": 1, "revision": before["revision"], "desired_state": before["desired_state"],
        "passphrase_configured": before["passphrase_configured"],
        "mode": before["configuration"].get("mode"), "bind_host": before["configuration"].get("bind_host"),
        "bind_port": before["configuration"].get("bind_port"),
    }  # fmt: skip
    r.examples["telemetry"] = telemetry
    r.examples["health"] = {"live": 200, "ready": 200}


# ---------------------------------------------------------------------------------------------- monitoring


class Poll:
    def __init__(self):
        self.polls = 0
        self.verifications = 0
        self.verdicts = {"OK": 0, "STALE": 0, "UNKNOWN": 0}
        self.max_age = None
        self.longest_non_ok = 0
        self.failures = []
        self.aborted = False
        self.final_verified = False
        self.ok = False  # TECHNICAL execution only. Acceptance is a separate result: acceptance().
        self.requests = 0
        self.session = None  # set by poll(); closed for good after any failed or aborted monitoring

    def acceptance(self):
        """The PROPOSED quality criteria, evaluated separately from the execution. Not formally accepted."""
        verdict = {
            "status": "PROPOSED, awaiting bilateral confirmation",
            "criteria": {
                "min_ok_percent": PROPOSED_MIN_OK_PERCENT,
                "max_consecutive_non_ok": PROPOSED_MAX_CONSECUTIVE_NON_OK,
            },
        }
        if not self.ok or self.polls == 0:
            return {**verdict, "evaluated": False, "meets_proposal": None, "reason": "the execution did not succeed"}
        ok_percent = 100 * self.verdicts["OK"] / self.polls
        meets_percent = 100 * self.verdicts["OK"] >= PROPOSED_MIN_OK_PERCENT * self.polls  # exact, no rounding
        meets_streak = self.longest_non_ok <= PROPOSED_MAX_CONSECUTIVE_NON_OK
        return {
            **verdict, "evaluated": True, "ok_percent": round(ok_percent, 4), "meets_ok_percent": meets_percent,
            "longest_non_ok_run": self.longest_non_ok, "meets_consecutive_limit": meets_streak,
            "meets_proposal": meets_percent and meets_streak,
        }  # fmt: skip

    def summary(self):
        return {
            "execution": {
                "ok": self.ok, "aborted": self.aborted, "final_verified": self.final_verified,
                "polls": self.polls, "verifications": self.verifications, "requests": self.requests,
            },
            "acceptance": self.acceptance(),
            "polls": self.polls, "verifications": self.verifications, "verdicts": self.verdicts,
            "max_age_seconds_rounded": self.max_age, "longest_non_ok_run": self.longest_non_ok,
            "final_verified": self.final_verified, "aborted": self.aborted,
            "failures": self.failures, "ok": self.ok,
        }  # fmt: skip


def poll(call, monitor, duration=1200.0, interval=5.0, expect=None, channel_id=None, now=None, sleep=None):
    """Continuous monitoring for the joint test. GET only, the six confirmed routes only. Fails closed.

    Every `interval` seconds: /status and /telemetry of slot 01. The proof (verify_all: live, ready, the list
    with unique ids and slots, every channel with its ETag, every status) is made at the start, at least every
    VERIFY_EVERY_SECONDS and once more at the end. Anything unexpected closes the Session at once and fails the
    run with no further request. `ok` means the execution succeeded INCLUDING the final proof; whether the
    verdict counts meet the proposed quality criteria is `acceptance()`, a separate and unconfirmed result.
    """
    import time

    now, sleep = now or time.monotonic, sleep or time.sleep
    if interval < 2:
        raise ValueError("never poll faster than every 2 s")
    result = Poll()
    session = Session(call)
    wanted = expect or EXPECTED_IDENTITY
    state = {"baseline": None, "cid": None, "last": None}

    def prove():
        first = state["baseline"] is None
        proven = verify_all(session, monitor, state["baseline"])
        if first:
            slot1 = [v for v in proven.values() if v["slot"] == 1]
            if len(slot1) != 1:
                session.close()
                raise Halt("list: slot 01 is not unique")
            if any(k not in slot1[0]["configuration"] or not strict_equal(slot1[0]["configuration"][k], v) for k, v in wanted.items()):
                session.close()
                raise Halt("list: slot 01 identity does not match the plan")
            if channel_id is not None and slot1[0]["id"] != channel_id:
                session.close()
                raise Halt("list: slot 01 id differs from the pinned id")
            state["cid"], state["baseline"] = slot1[0]["id"], proven
        result.verifications += 1
        state["last"] = now()

    started = now()
    try:
        prove()
        cid, run_length = state["cid"], 0
        while True:
            text, _ = session.read(f"{API}/{cid}/status", monitor)
            try:
                status = parse_json(text)
                problems = validate_status(status)
            except Invalid as error:
                problems = [str(error)]
            if problems:
                session.close()
                raise Halt("status: " + problems[0])
            verdict = classify(status)[0]
            result.verdicts[verdict] += 1
            run_length = 0 if verdict == "OK" else run_length + 1
            result.longest_non_ok = max(result.longest_non_ok, run_length)
            if status["age_seconds"] is not None:
                result.max_age = max(result.max_age or 0, round(status["age_seconds"]))
            text, _ = session.read(f"{API}/{cid}/telemetry", monitor)
            try:
                same = strict_equal(parse_json(text), TELEMETRY)
            except Invalid:
                same = False
            if not same:
                session.close()
                raise Halt("telemetry: the contract changed")
            result.polls += 1
            if now() - state["last"] >= VERIFY_EVERY_SECONDS:
                prove()
            if now() - started + interval > duration:
                break
            sleep(interval)
        prove()  # the final proof: whatever happened since the last periodic one is covered
        result.final_verified = True
    except Halt as stop:
        result.failures.append(str(stop))
        result.aborted = True
    except Violation as stop:
        result.failures.append(str(stop))
        result.aborted = True
    except TransportRefused as stop:
        result.failures.append(f"transport refused: {stop}")
        result.aborted = True
    except BaseException:
        session.close()  # an unforeseen error must not leave a usable session behind
        raise
    result.requests = session.requests
    result.ok = not result.failures and result.final_verified and result.polls > 0
    if not result.ok:
        session.close()  # a failed or aborted monitoring ends the session for good, whatever path led here
    result.session = session
    return result


# ---------------------------------------------------------------------------------------------- transport


class TransportRefused(ValueError):
    """The base URL or a request is outside what this probe may ever send."""


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx is reported as it is, never followed, so the token cannot go anywhere else


def _split(base):
    parts = urlsplit(base)
    try:
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise TransportRefused("the base URL is malformed") from error
    if parts.scheme != "http" or host is None:
        raise TransportRefused("the base URL must be plain http://host[:port]")
    if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise TransportRefused("the base URL must not carry credentials, a path, a query or a fragment")
    return parts, host, port


def _transport(root, timeout):
    opener = urlrequest.build_opener(urlrequest.ProxyHandler({}), _NoRedirect)

    def call(method, path, token, body=None):
        if method != "GET" or body is not None or not ALLOWED_PATH.fullmatch(path):
            raise TransportRefused("only GET on the six confirmed routes can be sent")
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urlrequest.Request(root + path, method="GET", headers=headers)
        try:
            with opener.open(req, timeout=timeout) as response:
                data = response.read(MAX_RESPONSE_BYTES + 1)
                if len(data) > MAX_RESPONSE_BYTES:
                    return 0, "", {}
                return response.status, data.decode("utf-8", "replace"), dict(response.headers)
        except HTTPError as error:
            data = error.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                return 0, "", {}
            return error.code, data.decode("utf-8", "replace"), dict(error.headers)
        except (URLError, OSError, http.client.HTTPException, ValueError):
            return 0, "", {}

    return call


def http_call(base, timeout=10):
    """THE real transport: exactly http://127.0.0.1:18181 (LAB_ENDPOINT), GET on the six routes, no redirect,
    no environment proxy, bounded answers. Any other base, even another loopback address or port, is refused
    before a single request. The token goes in one header to that one host."""
    parts, host, port = _split(base)
    if (host, port) != ("127.0.0.1", 18181):
        raise TransportRefused(f"the real LAB-0A transport accepts only {LAB_ENDPOINT}")
    return _transport(LAB_ENDPOINT, timeout)


def fixture_call(base, timeout=10):
    """Local regression tests only: any loopback address and port, but only inside the declared, isolated test
    environment. The command line never reaches this function."""
    if os.environ.get(FIXTURE_ENV) != FIXTURE_ENV_VALUE:
        raise TransportRefused("fixture transport is only available in the isolated local test environment")
    parts, host, _ = _split(base)
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if not loopback:
        raise TransportRefused("the fixture transport must still name a loopback address")
    return _transport(f"http://{parts.netloc}", timeout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=LAB_ENDPOINT, help=f"must be exactly {LAB_ENDPOINT}")
    parser.add_argument("--monitor-token-file", required=True)
    parser.add_argument("--channel-id", help="optional pin: slot 01 must have exactly this id")
    parser.add_argument("--expect-mode", default=EXPECTED_IDENTITY["mode"])
    parser.add_argument("--expect-bind-host", default=EXPECTED_IDENTITY["bind_host"])
    parser.add_argument("--expect-bind-port", type=int, default=EXPECTED_IDENTITY["bind_port"])
    parser.add_argument("--out", default=".")
    parser.add_argument("--poll-seconds", type=float, help="continuous monitoring instead of the single probe")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args()
    try:
        transport = http_call(args.base)
    except TransportRefused as error:
        print(f"REFUSED: {error}")
        raise SystemExit(2)
    monitor = Path(args.monitor_token_file).read_text().strip()
    expect = {"mode": args.expect_mode, "bind_host": args.expect_bind_host, "bind_port": args.expect_bind_port}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.poll_seconds:
        watched = poll(transport, monitor, args.poll_seconds, args.interval, expect, args.channel_id)
        (out / "poll-summary.json").write_text(json.dumps(watched.summary(), indent=2) + "\n")
        print(
            f"EXECUTION {'PASS' if watched.ok else 'FAIL'}: {watched.polls} polls, {watched.verifications} proofs, "
            f"final proof {'made' if watched.final_verified else 'NOT made'}, verdicts {watched.verdicts}"
        )
        accepted = watched.acceptance()
        if accepted["evaluated"]:
            print(
                f"PROPOSED criteria (unconfirmed, not an acceptance): {accepted['ok_percent']} % OK, longest non-OK run "
                f"{accepted['longest_non_ok_run']} -> {'meets' if accepted['meets_proposal'] else 'does NOT meet'} the proposal"
            )
        for failure in watched.failures[:20]:
            print("FAILED", short(failure))
        raise SystemExit(0 if watched.ok else 1)
    result = run(transport, monitor, expect=expect, channel_id=args.channel_id)
    (out / "matrix.json").write_text(json.dumps(result.rows, indent=2) + "\n")
    (out / "summary.json").write_text(json.dumps(result.summary, indent=2, default=str) + "\n")
    for name, value in result.examples.items():
        (out / f"{name}.json").write_text(redact(json.dumps(value, indent=2)) + "\n")
    print(f"{'PASS' if result.ok else 'FAIL'}: {sum(r['ok'] for r in result.rows)}/{len(result.rows)} checks, "
          f"{len(result.executed)}/{len(MODES[result.mode])} required executed ({result.mode})")  # fmt: skip
    for failure in result.failures:
        print("FAILED", short(failure))
    raise SystemExit(0 if result.ok else 1)


if __name__ == "__main__":
    main()
