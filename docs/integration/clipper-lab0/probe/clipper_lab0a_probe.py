"""LAB-0A read-only probe for the Clipper integration (v2).

Exactly the six confirmed GET endpoints, with the monitor identity, plus negative authorization probes that
must be refused. No other route is ever requested. Tokens are read from files and never printed or stored.

TWO MODES. "live" is the only mode the command line can reach: it requests exactly the six confirmed GET
endpoints and never sends anything but GET. "fixture" additionally sends the negative authorization probes
of the control routes (POST/PUT/PATCH/DELETE) and is reachable only from the isolated local regression tests
(run(..., mode="fixture")), never against a real guest.

What counts as success (all of it, or the run fails):
  * preflight: /health/live AND /health/ready answer HTTP 200. A 503 is a failed preflight, not an
    "expected" result. (A 503 is exercised only by a separate negative test against a broken database.)
  * every required check below was executed. A check that did not run is a failure, not a skip.
  * slot 01 exists exactly once, its id is read from the Engine's own answer, is a well formed UUID and the
    channel identity matches what the plan expects (mode and bind). With --channel-id the id must equal it.
  * stable data (id, slot, revision, desired_state, passphrase_configured, full configuration) are identical
    before and after the probes, for every channel, and the ETag still names that revision.
    HTTP 200/403/401 alone is never taken as proof that nothing changed.
  * dynamic monitoring values (observed_state, process_health, reliable, age_seconds, confirmed_at, ...) are
    only checked for type and range. They may legitimately differ between reads and are never compared.

What is recorded: only allow-listed fields and redacted results (ids shortened, no configuration bodies,
no names, hosts, stream ids, CIDRs, no URLs, no tokens). Full response bodies never leave the process.
"""

import argparse
import hashlib
import http.client
import ipaddress
import json
import math
import re
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

API = "/api/v1/channels"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
ABSENT = "00000000-0000-4000-8000-000000000000"
FRESH_SECONDS = 15.0  # the Engine's own freshness window (migration 005)
TELEMETRY = {"available": False, "reason": "supervisor_not_connected"}
EXPECTED_IDENTITY = {"mode": "listener", "bind_host": "127.0.0.1", "bind_port": 12020}
MAX_RESPONSE_BYTES = 1 << 20  # 1 MiB: far above any real answer, far below a memory problem
VERIFY_EVERY_SECONDS = 60.0  # stable data and ETags are re-proven at least this often while monitoring
# Exactly the six confirmed routes, as GET paths. Nothing else can leave this process.
ALLOWED_PATH = re.compile(r"/(health/(live|ready)|api/v1/channels(/[0-9A-Za-z-]{1,40}(/(status|telemetry))?)?)")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")
STATE_WORD = re.compile(r"[a-z][a-z0-9_-]*")

# The Engine's Status model: every key is always present, no key is ever added. Dynamic values (state, health,
# ages, timestamps) are validated for type and internal consistency, never compared between reads.
STATUS_KEYS = (
    "desired_state", "observed_state", "process_health", "source", "reliable", "age_seconds",
    "runtime_generation", "applied_revision", "last_confirmed_state", "last_confirmed_health", "confirmed_at",
    "confirmed_generation", "quarantined", "quarantine_reason", "quarantine_since", "quarantine_generation",
    "exit_confirmed",
)  # fmt: skip
STATUS_BOOLS = ("reliable", "quarantined", "exit_confirmed")
STATUS_COUNTERS = ("runtime_generation", "applied_revision", "confirmed_generation", "quarantine_generation")
STATUS_WORDS = ("observed_state", "process_health")
STATUS_OPTIONAL_WORDS = ("last_confirmed_state", "last_confirmed_health")
STATUS_TIMES = ("confirmed_at", "quarantine_since")
DYNAMIC = set(STATUS_KEYS) - {"desired_state"}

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


def classify(status):
    """Reliability and staleness rule for one /status body. Returns (verdict, reason)."""
    if not status.get("reliable"):
        return "UNKNOWN", "engine says reliable=false: show nothing but unknown"
    if status.get("quarantined"):
        return "UNKNOWN", "quarantined"
    age = status.get("age_seconds")
    if age is None or isinstance(age, bool) or age > FRESH_SECONDS or age < 0:
        return "STALE", "age_seconds missing or outside the 15 s window"
    return "OK", "reliable, not quarantined, fresh"


def redact(text):
    """Defence in depth for any free text: drop anything shaped like a credential or a session URI."""
    return re.sub(r"(?i)(session|token|secret|passphrase)=[^&\s\"]+", r"\1=<redacted>", text)


def short(value):
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", lambda m: m.group()[:8] + "…", value)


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
    """Allow-listed monitoring fields for the record. Dynamic values, so they are not compared anywhere."""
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


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_status(status):
    """Strict shape and internal consistency of one Status. Returns a list of problems (empty = valid)."""
    if not isinstance(status, dict):
        return ["not an object"]
    problems = []
    missing = [k for k in STATUS_KEYS if k not in status]
    extra = [k for k in status if k not in STATUS_KEYS]
    if missing:
        problems.append("missing: " + ", ".join(missing))
    if extra:
        problems.append("unexpected: " + ", ".join(sorted(map(str, extra))))
    if problems:
        return problems
    if status["desired_state"] not in ("stopped", "running"):
        problems.append("desired_state is not stopped or running")
    if status["source"] not in ("simulation", "systemd", "none"):
        problems.append("source is not one of simulation, systemd, none")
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
    for key in STATUS_WORDS:
        if not (isinstance(status[key], str) and STATE_WORD.fullmatch(status[key])):
            problems.append(f"{key} is not a lowercase state word")
    for key in STATUS_OPTIONAL_WORDS:
        value = status[key]
        if value is not None and not (isinstance(value, str) and STATE_WORD.fullmatch(value)):
            problems.append(f"{key} is not a lowercase state word or null")
    for key in STATUS_TIMES:
        value = status[key]
        if value is not None and not (isinstance(value, str) and TIMESTAMP.fullmatch(value)):
            problems.append(f"{key} is not an ISO timestamp or null")
    if status["quarantine_reason"] is not None and not isinstance(status["quarantine_reason"], str):
        problems.append("quarantine_reason is not a string or null")
    if problems:
        return problems
    # Internal consistency, exactly as the Engine builds a Status (database.runtime_status).
    if status["reliable"]:
        if status["quarantined"]:
            problems.append("reliable but quarantined")
        if age is None or age > FRESH_SECONDS:
            problems.append("reliable without a fresh age")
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
    if status["quarantined"] and status["quarantine_reason"] in (None, ""):
        problems.append("quarantined without a reason")
    return problems


class Run:
    def __init__(self, call, monitor, wrong, expect, pinned, mode):
        self.call, self.monitor, self.wrong, self.mode = call, monitor, wrong, mode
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
        code, text, headers = self.call(method, path, token, body)
        ok = code in expected if isinstance(expected, tuple) else code == expected
        self.record(case, ok, f"{method} {path}", self.names.get(token, "other"), expected, code)
        wanted = expected if isinstance(expected, tuple) else (expected,)
        if not ok and (code == 0 or 300 <= code < 400 or code >= 500) and code not in wanted:
            # L-3: no answer, a redirect or a server error is never "one more mismatch": nothing else is asked.
            self.failures.append(f"{case}: unexpected HTTP {code}, the run is stopped")
            raise _Stop
        return code, text, headers

    def json(self, case, text):
        try:
            return json.loads(text)
        except ValueError:
            self.record(case + " (json)", False, expected="valid JSON", got="not JSON")
            return None


def run(call, monitor, wrong="wrong-token-for-negative-probe", expect=None, channel_id=None, mode="live"):
    """call(method, path, token, body=None) -> (status, body_text, headers). Returns the Run result."""
    if mode not in MODES:
        raise ValueError("mode must be live or fixture")
    r = Run(call, monitor, wrong, expect or EXPECTED_IDENTITY, channel_id, mode)
    try:
        _run(r)
    except _Stop:
        pass
    except (KeyError, TypeError, ValueError, AttributeError):
        r.failures.append("a response did not have the documented shape, the run is stopped")
    missing = [c for c in MODES[mode] if c not in r.executed]
    for case in missing:
        r.failures.append(f"{case}: required check was not executed")
    r.ok = not r.failures
    r.summary.update(mode=mode, ok=r.ok, failures=r.failures, executed=len(r.executed), required=len(MODES[mode]), missing=missing)
    return r


class _Stop(Exception):
    pass


def _run(r):
    # 1. preflight: both must be 200. Anything else ends the run, nothing else is attempted.
    live, _, _ = r.http("preflight/live", "GET", "/health/live", None, 200)
    ready, _, _ = r.http("preflight/ready", "GET", "/health/ready", None, 200)
    if live != 200 or ready != 200:
        raise _Stop
    for who, token in (("none", None), ("wrong", r.wrong)):
        r.http(f"auth/list {who}", "GET", API, token, 401)

    # 2. the channel list and slot 01, read from the Engine's own answer
    code, text, _ = r.http("list/monitor", "GET", API, r.monitor, 200)
    channels = r.json("list/monitor", text) if code == 200 else None
    if not isinstance(channels, list):
        raise _Stop
    slot1 = [c for c in channels if isinstance(c, dict) and c.get("slot") == 1]
    cid = slot1[0].get("id") if len(slot1) == 1 else None
    well_formed = isinstance(cid, str) and bool(UUID_RE.fullmatch(cid))
    unique = len({c.get("id") for c in channels}) == len(channels)
    config = slot1[0].get("configuration", {}) if len(slot1) == 1 else {}
    identity = all(config.get(k) == v for k, v in r.expect.items())
    pinned = r.pinned is None or cid == r.pinned
    r.record(
        "slot01/identity",
        len(slot1) == 1 and well_formed and unique and identity and pinned,
        "GET " + API,
        "monitor",
        "exactly one slot 01 with a valid UUID, expected identity, unique ids",
        f"slots={len(slot1)} uuid_ok={well_formed} unique={unique} identity_ok={identity} pinned_ok={pinned}",
    )
    if not (len(slot1) == 1 and well_formed and unique and identity and pinned):
        raise _Stop
    r.summary["channel_id8"] = cid[:8]
    before_all = {c["id"]: stable(c) for c in channels}
    before = before_all[cid]

    # 3. the three per-channel reads and their contracts
    code, text, headers = r.http("channel/monitor", "GET", f"{API}/{cid}", r.monitor, 200)
    channel = r.json("channel/monitor", text) if code == 200 else None
    consistent = isinstance(channel, dict) and stable(channel) == before
    r.record("stable/unchanged slot01", consistent, f"GET {API}/{cid}", "monitor", "list and channel agree", consistent)
    etag_ok = isinstance(channel, dict) and headers.get("etag", headers.get("ETag")) == f'"{before["revision"]}"'
    r.record("stable/etag", etag_ok, f"GET {API}/{cid}", "monitor", f'ETag "{before["revision"]}"', "match" if etag_ok else "mismatch")

    code, text, _ = r.http("status/monitor", "GET", f"{API}/{cid}/status", r.monitor, 200)
    status = r.json("status/monitor", text) if code == 200 else None
    problems = validate_status(status)
    embedded = [validate_status(c.get("status")) for c in channels] + [
        validate_status((channel or {}).get("status"))
    ]
    problems += [f"embedded status: {p}" for found in embedded for p in found]
    r.record("status/shape", not problems, f"GET {API}/{cid}/status", "monitor", "strict shape", "; ".join(problems) or "ok")
    code, text, _ = r.http("telemetry/monitor", "GET", f"{API}/{cid}/telemetry", r.monitor, 200)
    telemetry = r.json("telemetry/monitor", text) if code == 200 else None
    r.record(
        "telemetry/contract", telemetry == TELEMETRY, f"GET {API}/{cid}/telemetry", "monitor",
        "available=false, supervisor_not_connected (not Gateway metrics)", "ok" if telemetry == TELEMETRY else "contract changed",
    )  # fmt: skip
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

    # 5. stable data must be exactly as before, for every channel. 200 on a GET proves nothing by itself.
    code, text, _ = r.call("GET", API, r.monitor, None)
    after_list = json.loads(text) if code == 200 else []
    after_all = {c["id"]: stable(c) for c in after_list}
    same_all = after_all == before_all
    r.record("stable/unchanged channels", same_all, "GET " + API, "monitor", "all stable data identical", "identical" if same_all else "CHANGED")
    code, text, headers = r.call("GET", f"{API}/{cid}", r.monitor, None)
    after_one = stable(json.loads(text)) if code == 200 else None
    r.summary["stable_before"], r.summary["stable_after"] = digest(before), digest(after_one)
    if after_one != before:
        r.record("stable/unchanged slot01", False, f"GET {API}/{cid}", "monitor", "identical", "CHANGED")

    # 6. allow-listed record of the dynamic values (never compared)
    if isinstance(status, dict):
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
        self.ok = False

    def summary(self):
        return {
            "polls": self.polls, "verifications": self.verifications, "verdicts": self.verdicts,
            "max_age_seconds_rounded": self.max_age, "longest_non_ok_run": self.longest_non_ok,
            "final_verified": self.final_verified, "aborted": self.aborted,
            "failures": self.failures, "ok": self.ok,
        }  # fmt: skip


class _Abort(Exception):
    pass


def poll(call, monitor, duration=1200.0, interval=5.0, expect=None, channel_id=None, now=None, sleep=None):
    """Continuous monitoring for the joint test. GET only, the six confirmed routes only. Fails closed.

    Every `interval` seconds: /status and /telemetry of slot 01. Stable data is proven at the start, at least
    every VERIFY_EVERY_SECONDS, and ONCE MORE AT THE END: all channels (list and by id) unchanged against the
    first reading, the ETag naming the revision, every Status strictly valid, live and ready 200.
    Anything unexpected ends the run at once and makes it fail, with no further request: any HTTP code other
    than 200 (a 503 first of all), no answer, a redirect, a malformed or inconsistent answer, a change of stable
    data or ETag. A run is a pass only if the final proof was made. OK, STALE and UNKNOWN are counted as
    verdicts; they are dynamic and never compared. Judging them is the plan's job (section 3 of the test plan).
    """
    import time

    now, sleep = now or time.monotonic, sleep or time.sleep
    if interval < 2:
        raise ValueError("never poll faster than every 2 s")
    result = Poll()
    wanted = expect or EXPECTED_IDENTITY
    baseline = {}
    cid = None
    last_verified = None

    def get(path):
        try:
            code, text, headers = call("GET", path, monitor, None)
        except TransportRefused:
            raise
        except Exception as error:  # a transport that raises is a transport that did not answer
            raise _Abort(f"{short(path)}: no answer ({type(error).__name__})") from error
        if code != 200:
            raise _Abort(f"{short(path)}: unexpected HTTP {code}, monitoring stopped")
        return text, headers

    def parse(text, what):
        try:
            return json.loads(text)
        except ValueError as error:
            raise _Abort(f"{what}: not JSON") from error

    def verify():
        nonlocal cid, last_verified
        for path in ("/health/live", "/health/ready"):
            get(path)
        text, _ = get(API)
        channels = parse(text, "list")
        if not isinstance(channels, list) or not all(isinstance(c, dict) for c in channels):
            raise _Abort("list: not a list of channels")
        try:
            now_stable = {c["id"]: stable(c) for c in channels}
            problems = [p for c in channels for p in validate_status(c["status"])]
        except (KeyError, TypeError) as error:
            raise _Abort("list: a channel does not have the documented shape") from error
        if problems:
            raise _Abort("list: a status is not valid: " + problems[0])
        if cid is None:
            slot1 = [c for c in channels if c.get("slot") == 1]
            if len(slot1) != 1 or not UUID_RE.fullmatch(str(slot1[0].get("id"))):
                raise _Abort("list: slot 01 is not unique or its id is not a UUID")
            config = slot1[0].get("configuration", {})
            if any(config.get(k) != v for k, v in wanted.items()):
                raise _Abort("list: slot 01 identity does not match the plan")
            if channel_id is not None and slot1[0]["id"] != channel_id:
                raise _Abort("list: slot 01 id differs from the pinned id")
            cid = slot1[0]["id"]
            baseline.update(now_stable)
        elif now_stable != baseline:
            raise _Abort("stable data of a channel changed during monitoring")
        for channel_id_, before in baseline.items():
            text, headers = get(f"{API}/{channel_id_}")
            channel = parse(text, "channel")
            try:
                same = stable(channel) == before and not validate_status(channel["status"])
            except (KeyError, TypeError) as error:
                raise _Abort("channel: not the documented shape") from error
            if not same:
                raise _Abort("stable data of a channel changed during monitoring")
            etag = headers.get("ETag", headers.get("etag"))
            if etag != f'"{before["revision"]}"':
                raise _Abort("ETag does not name the revision")
        result.verifications += 1
        last_verified = now()

    started = now()
    try:
        verify()
        run_length = 0
        while True:
            text, _ = get(f"{API}/{cid}/status")
            status = parse(text, "status")
            problems = validate_status(status)
            if problems:
                raise _Abort("status: " + problems[0])
            verdict = classify(status)[0]
            result.verdicts[verdict] += 1
            run_length = 0 if verdict == "OK" else run_length + 1
            result.longest_non_ok = max(result.longest_non_ok, run_length)
            if status["age_seconds"] is not None:
                result.max_age = max(result.max_age or 0, round(status["age_seconds"]))
            text, _ = get(f"{API}/{cid}/telemetry")
            if parse(text, "telemetry") != TELEMETRY:
                raise _Abort("telemetry: the contract changed")
            result.polls += 1
            if now() - last_verified >= VERIFY_EVERY_SECONDS:
                verify()
            if now() - started + interval > duration:
                break
            sleep(interval)
        verify()  # the final proof: whatever happened in the last minute is covered
        result.final_verified = True
    except _Abort as stop:
        result.failures.append(str(stop))
        result.aborted = True
    except TransportRefused as stop:
        result.failures.append(f"transport refused: {stop}")
        result.aborted = True
    result.ok = not result.failures and result.final_verified and result.polls > 0
    return result


class TransportRefused(ValueError):
    """The base URL or a request is outside what this probe may ever send."""


class _NoRedirect(urlrequest.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a 3xx is reported as it is, never followed, so the token cannot go anywhere else


def http_call(base, timeout=10):
    """The only transport. Plain HTTP to a loopback address, GET on the six routes, no redirects, no proxy.

    The token travels in one header to exactly the host named in `base`. A redirect is returned to the caller
    as an unexpected answer (and fails the run); it is never followed. Environment proxies are ignored.
    Answers larger than MAX_RESPONSE_BYTES and any failure to answer are reported as code 0, which is never a pass.
    """
    parts = urlsplit(base)
    try:
        host, port = parts.hostname, parts.port
    except ValueError as error:
        raise TransportRefused("the base URL is malformed") from error
    if parts.scheme != "http" or host is None:
        raise TransportRefused("the base URL must be plain http://host[:port]")
    if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise TransportRefused("the base URL must not carry credentials, a path, a query or a fragment")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
    if not loopback:
        raise TransportRefused("the base URL must name a loopback address: the LAB-0A plan never leaves the host")
    root = f"http://{parts.netloc}"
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--monitor-token-file", required=True)
    parser.add_argument("--channel-id", help="optional pin: slot 01 must have exactly this id")
    parser.add_argument("--expect-mode", default=EXPECTED_IDENTITY["mode"])
    parser.add_argument("--expect-bind-host", default=EXPECTED_IDENTITY["bind_host"])
    parser.add_argument("--expect-bind-port", type=int, default=EXPECTED_IDENTITY["bind_port"])
    parser.add_argument("--out", default=".")
    parser.add_argument("--poll-seconds", type=float, help="continuous monitoring instead of the single probe")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args()
    monitor = Path(args.monitor_token_file).read_text().strip()
    expect = {"mode": args.expect_mode, "bind_host": args.expect_bind_host, "bind_port": args.expect_bind_port}
    try:
        transport = http_call(args.base)
    except TransportRefused as error:
        print(f"REFUSED: {error}")
        raise SystemExit(2)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.poll_seconds:
        watched = poll(transport, monitor, args.poll_seconds, args.interval, expect, args.channel_id)
        (out / "poll-summary.json").write_text(json.dumps(watched.summary(), indent=2) + "\n")
        print(
            f"{'PASS' if watched.ok else 'FAIL'}: {watched.polls} polls, {watched.verifications} verifications, "
            f"final proof {'made' if watched.final_verified else 'NOT made'}, verdicts {watched.verdicts}"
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
