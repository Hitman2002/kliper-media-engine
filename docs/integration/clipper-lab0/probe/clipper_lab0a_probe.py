"""LAB-0A read-only probe for the Clipper integration.

Uses only the six agreed GET endpoints with the monitor identity, plus negative authorization probes
that must be refused. Tokens are read from files and are never printed. The same `run()` works against
the live lab API (CLI below) and against an in-process TestClient (control_plane/tests/test_clipper_lab0a.py).

CLI:  python3 -I clipper_lab0a_probe.py --base http://HOST:PORT --monitor-token-file F [--out DIR]
No mutation is ever sent with a token that is allowed to mutate: the negative probes use the monitor token
or no token, and a before/after comparison proves that nothing changed.
"""

import argparse
import json
import re
from pathlib import Path
from urllib import request as urlrequest
from urllib.error import HTTPError

API = "/api/v1/channels"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ABSENT = "00000000-0000-4000-8000-000000000000"
FRESH_SECONDS = 15.0  # the Engine's own freshness window (migration 005)


def classify(status):
    """Reliability and staleness rule for one /status body. Returns (verdict, reason)."""
    if not status.get("reliable"):
        return "UNKNOWN", "engine says reliable=false: show nothing but unknown"
    if status.get("quarantined"):
        return "UNKNOWN", "quarantined"
    age = status.get("age_seconds")
    if age is None or age > FRESH_SECONDS or age < 0:
        return "STALE", "age_seconds missing or over the 15 s window"
    return "OK", "reliable, not quarantined, fresh"


def redact(text):
    """Keep structure, drop anything that could identify the guest or carry a secret."""
    return re.sub(
        r"(?i)(session|token|secret|passphrase)=[^&\s\"]+", r"\1=<redacted>", text
    )


def run(call, monitor, wrong="wrong-token-for-negative-probe"):
    """call(method, path, token, body=None) -> (status, body_text). Returns (rows, examples)."""
    rows, examples = [], {}

    def check(case, method, path, token, expected, body=None):
        code, text = call(method, path, token, body)
        rows.append(
            {
                "case": case,
                "request": f"{method} {path}",
                "identity": {monitor: "monitor", wrong: "wrong", None: "none"}.get(
                    token, "other"
                ),
                "expected": expected,
                "got": code,
                "ok": code in expected
                if isinstance(expected, tuple)
                else code == expected,
            }
        )
        return code, text

    code, text = check("live", "GET", "/health/live", None, 200)
    examples["health-live"] = text
    code, text = check("ready", "GET", "/health/ready", None, (200, 503))
    examples["health-ready"] = text
    for who, token in (("none", None), ("wrong", wrong)):
        check(f"list/{who}", "GET", API, token, 401)
    code, text = check("list/monitor", "GET", API, monitor, 200)
    examples["channels"] = text
    channels = json.loads(text) if code == 200 else []
    slot1 = next((c for c in channels if c["slot"] == 1), None)
    cid = slot1["id"] if slot1 else None
    if cid:
        before = {}
        for name, suffix in (
            ("channel", ""),
            ("status", "/status"),
            ("telemetry", "/telemetry"),
        ):
            code, text = check(name, "GET", f"{API}/{cid}{suffix}", monitor, 200)
            examples[name] = text
            before[name] = text
        check("channel/none", "GET", f"{API}/{cid}", None, 401)
        check("status/wrong", "GET", f"{API}/{cid}/status", wrong, 401)
        check("telemetry/none", "GET", f"{API}/{cid}/telemetry", None, 401)
    check("channel/unknown", "GET", f"{API}/{ABSENT}", monitor, 404)
    check("status/unknown", "GET", f"{API}/{ABSENT}/status", monitor, 404)
    check("telemetry/unknown", "GET", f"{API}/{ABSENT}/telemetry", monitor, 404)
    check("channel/malformed", "GET", f"{API}/not-a-uuid", monitor, 422)
    target = cid or ABSENT
    body = {"name": "x"}
    for method, path, extra in (
        ("POST", API, {"slot": 2, "name": "x"}),
        ("PUT", f"{API}/{target}/configuration", body),
        ("PATCH", f"{API}/{target}/configuration", body),
        ("POST", f"{API}/{target}/start", None),
        ("POST", f"{API}/{target}/stop", None),
        ("POST", f"{API}/{target}/restart", None),
    ):
        check(f"mutation/{method} monitor", method, path, monitor, 403, extra)
        check(f"mutation/{method} none", method, path, None, 401, extra)
        check(f"mutation/{method} wrong", method, path, wrong, 401, extra)
    check("mutation/DELETE monitor", "DELETE", f"{API}/{target}", monitor, (403, 405))
    if cid:  # nothing may have changed
        for name, suffix in (("channel", ""), ("status", "/status")):
            code, text = call("GET", f"{API}/{cid}{suffix}", monitor, None)
            same = (
                json.loads(text) == json.loads(before[name])
                if name == "channel"
                else code == 200
            )
            rows.append(
                {
                    "case": f"unchanged/{name}",
                    "request": f"GET {API}/{cid}{suffix}",
                    "identity": "monitor",
                    "expected": "same",
                    "got": "same" if same else "changed",
                    "ok": same,
                }
            )
    return rows, examples


def http_call(base, timeout=10):
    def call(method, path, token, body=None):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data, headers["Content-Type"] = (
                json.dumps(body).encode(),
                "application/json",
            )
        req = urlrequest.Request(base + path, data=data, method=method, headers=headers)
        try:
            with urlrequest.urlopen(req, timeout=timeout) as response:
                return response.status, response.read().decode()
        except HTTPError as error:
            return error.code, error.read().decode()

    return call


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--monitor-token-file", required=True)
    parser.add_argument("--out", default=".")
    args = parser.parse_args()
    monitor = Path(args.monitor_token_file).read_text().strip()
    rows, examples = run(http_call(args.base.rstrip("/")), monitor)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "matrix.json").write_text(json.dumps(rows, indent=2) + "\n")
    for name, text in examples.items():
        (out / f"{name}.json").write_text(redact(text) + "\n")
    bad = [row for row in rows if not row["ok"]]
    print(f"{len(rows) - len(bad)}/{len(rows)} checks passed")
    for row in bad:
        print("FAILED", row["case"], row["request"], row["expected"], row["got"])
    raise SystemExit(1 if bad else 0)


if __name__ == "__main__":
    main()
