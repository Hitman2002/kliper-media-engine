"""LAB-0A: the six confirmed read-only GET endpoints, the monitor identity and the negative probes.

Two layers. The real application with a real PostgreSQL (Lab0A) and a scripted stand-in for the Engine
(ProbeContract), which can misbehave in exactly the ways the probe must never accept. No Gateway, no
Start, no media source, no guest.
"""

import importlib.util
import json
import os
from pathlib import Path
import unittest

from test_api import API, DatabaseFixture, MONITOR, auth
from control_plane.database import connect

PROBE = (
    Path(__file__).resolve().parents[2]
    / "docs/integration/clipper-lab0/probe/clipper_lab0a_probe.py"
)
spec = importlib.util.spec_from_file_location("clipper_lab0a_probe", PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)

FORBIDDEN_KEYS = (
    "remote_host",
    "allowed_cidrs",
    "expected_stream_id",
    "outgoing_stream_id",
    "name",
)
SECRET = "super-secret-monitor-token-for-leak-test"
UID = "5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01"


def serialized(result):
    return json.dumps([result.rows, result.summary, result.examples], default=str)


class Lab0A(DatabaseFixture):
    """The real application."""

    def call(self, method, path, token, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.client.request(method, path, headers=headers, json=body)
        return response.status_code, response.text, dict(response.headers)

    def seed(self):
        for slot in (1, 2):
            self.assertEqual(self.create(slot, enabled=False).status_code, 201)

    def counts(self):
        with connect(self.admin) as db:
            return {
                name: db.execute(f"SELECT count(*) c FROM {name}").fetchone()["c"]
                for name in ("channels", "lifecycle.operations", "lifecycle.snapshots")
            }

    def test_every_required_check_runs_and_passes_on_the_real_engine(self):
        self.seed()
        before = self.counts()
        result = probe.run(self.call, MONITOR)
        self.assertEqual(result.failures, [])
        self.assertTrue(result.ok)
        self.assertEqual(set(probe.REQUIRED) - result.executed, set())
        self.assertEqual(
            result.summary["stable_before"], result.summary["stable_after"]
        )
        # Not only HTTP codes: the database itself did not change.
        self.assertEqual(self.counts(), before)
        out = os.environ.get("KLIPER_LAB0A_OUT")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, "matrix.json").write_text(
                json.dumps(result.rows, indent=2) + "\n"
            )
            Path(out, "summary.json").write_text(
                json.dumps(result.summary, indent=2, default=str) + "\n"
            )
            for name, value in result.examples.items():
                Path(out, f"{name}.json").write_text(
                    probe.redact(json.dumps(value, indent=2)) + "\n"
                )

    def test_only_the_six_confirmed_get_routes_are_ever_read(self):
        self.seed()
        seen = set()
        inner = self.call

        def spy(method, path, token, body=None):
            seen.add((method, path.replace(self.slot1(), "{id}")))
            return inner(method, path, token, body)

        probe.run(spy, MONITOR)
        gets = {path for method, path in seen if method == "GET"}
        allowed = {
            "/health/live", "/health/ready", API, API + "/{id}", API + "/{id}/status",
            API + "/{id}/telemetry", API + "/00000000-0000-4000-8000-000000000000",
            API + "/00000000-0000-4000-8000-000000000000/status",
            API + "/00000000-0000-4000-8000-000000000000/telemetry", API + "/not-a-uuid",
        }  # fmt: skip
        self.assertEqual(gets - allowed, set())
        self.assertNotIn("/configuration", " ".join(gets))
        self.assertNotIn("/api/v1/operations", " ".join(gets))

    def slot1(self):
        channels = json.loads(self.call("GET", API, MONITOR)[1])
        return next(c for c in channels if c["slot"] == 1)["id"]

    def test_a_stopped_slot_without_observation_is_unknown_never_ok(self):
        self.seed()
        status = json.loads(
            self.call("GET", f"{API}/{self.slot1()}/status", MONITOR)[1]
        )
        self.assertFalse(status["reliable"])
        self.assertEqual(probe.classify(status)[0], "UNKNOWN")

    def test_classification_rules(self):
        ok = {"reliable": True, "quarantined": False, "age_seconds": 3.0}
        self.assertEqual(probe.classify(ok)[0], "OK")
        self.assertEqual(probe.classify({**ok, "age_seconds": 15.5})[0], "STALE")
        self.assertEqual(probe.classify({**ok, "age_seconds": None})[0], "STALE")
        self.assertEqual(probe.classify({**ok, "age_seconds": -1})[0], "STALE")
        self.assertEqual(probe.classify({**ok, "quarantined": True})[0], "UNKNOWN")
        self.assertEqual(probe.classify({**ok, "reliable": False})[0], "UNKNOWN")

    def test_nothing_secret_or_configuration_is_recorded(self):
        self.seed()
        result = probe.run(self.call, MONITOR)
        text = serialized(result)
        self.assertNotIn(MONITOR, text)
        self.assertNotIn("Bearer", text)
        for key in FORBIDDEN_KEYS:
            self.assertNotIn(f'"{key}"', text)
        self.assertNotIn('passphrase":', text)
        self.assertIn("passphrase_configured", text)

    def test_ready_is_503_when_the_database_is_unreachable_and_the_preflight_fails(
        self,
    ):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from psycopg.conninfo import make_conninfo
        from control_plane.app import create_app

        broken = replace(self.settings, dsn=make_conninfo(self.settings.dsn, port=9))
        with TestClient(create_app(broken), raise_server_exceptions=False) as client:
            self.assertEqual(client.get("/health/live").status_code, 200)
            self.assertEqual(client.get("/health/ready").status_code, 503)
            self.assertEqual(client.get(API, headers=auth(MONITOR)).status_code, 503)

            def call(method, path, token, body=None):
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                response = client.request(method, path, headers=headers, json=body)
                return response.status_code, response.text, dict(response.headers)

            result = probe.run(call, MONITOR)
        self.assertFalse(result.ok)
        self.assertIn("preflight/ready", " ".join(result.failures))
        self.assertEqual(
            [r["case"] for r in result.rows], ["preflight/live", "preflight/ready"]
        )


class FakeEngine:
    """A scripted Engine. Defaults behave like the real one; options make it misbehave."""

    def __init__(self, **options):
        self.o = {"ready": 200, "slots": [1, 2], "ids": None, "mode": "listener", "port": 12020,
                  "mutate": None, "drift": False, "telemetry": None, "etag": True, "bad_status": False,
                  "jitter": True}  # fmt: skip
        self.o.update(options)
        self.ids = self.o["ids"] or {1: UID, 2: "6c1f2e2b-7d1f-4a70-8b54-7c8f3d3a0b02"}
        self.revision = {s: 1 for s in self.o["slots"]}
        self.name = {s: f"Channel {s}" for s in self.o["slots"]}
        self.reads = 0
        self.requests = []

    def channel(self, slot):
        self.reads += 1
        age = 3.0 + (self.reads % 7 if self.o["jitter"] else 0)
        return {
            "id": self.ids[slot], "slot": slot, "revision": self.revision[slot], "passphrase_configured": False,
            "configuration": {"name": self.name[slot], "mode": self.o["mode"], "bind_host": "127.0.0.1",
                              "bind_port": self.o["port"], "remote_host": None, "allowed_cidrs": ["127.0.0.1/32"]},
            "status": self.status(age),
        }  # fmt: skip

    def status(self, age=3.0):
        s = {"desired_state": "stopped", "observed_state": "stopped" if self.reads % 2 else "unknown",
             "process_health": "inactive", "source": "systemd", "reliable": bool(self.reads % 2),
             "age_seconds": age, "runtime_generation": None, "applied_revision": None,
             "confirmed_at": f"2026-12-21T10:00:{self.reads % 60:02d}Z", "quarantined": False,
             "exit_confirmed": True}  # fmt: skip
        if self.o["bad_status"]:
            s["reliable"] = "yes"
        return s

    def call(self, method, path, token, body=None):
        self.requests.append((method, path))
        if path == "/health/live":
            return 200, '{"status":"ok"}', {}
        if path == "/health/ready":
            return self.o["ready"], '{"status":"ready"}', {}
        if token != "monitor-token":
            return 401, "{}", {}
        if method != "GET":
            if (
                self.o["mutate"] == "silent"
            ):  # refuses, but changes the configuration anyway
                self.name[1] = "Changed"
            if self.o["mutate"] == "bump":
                self.revision[1] += 1
            if self.o["mutate"] == "accept":
                self.revision[1] += 1
                return 200, "{}", {}
            return 403, "{}", {}
        if path == API:
            return 200, json.dumps([self.channel(s) for s in self.o["slots"]]), {}
        parts = path[len(API) + 1 :].split("/")
        if not parts[0] or parts[0] == "not-a-uuid":
            return 422, "{}", {}
        slot = next((s for s in self.o["slots"] if self.ids[s] == parts[0]), None)
        if slot is None:
            return 404, "{}", {}
        if len(parts) == 1:
            self.gets = getattr(self, "gets", 0) + 1
            if self.o["drift"] and self.gets == 2:  # the final re-read
                self.revision[slot] += 1
            etag = f'"{self.revision[slot]}"' if self.o["etag"] else '"99"'
            return 200, json.dumps(self.channel(slot)), {"ETag": etag}
        if parts[1] == "status":
            return 200, json.dumps(self.status()), {}
        return 200, json.dumps(self.o["telemetry"] or probe.TELEMETRY), {}


class ProbeContract(unittest.TestCase):
    def run_probe(self, **options):
        engine = FakeEngine(**options)
        result = probe.run(engine.call, "monitor-token")
        return engine, result

    def assertFails(self, result, fragment):
        self.assertFalse(result.ok, result.failures)
        self.assertIn(fragment, " ".join(result.failures))

    def test_a_correct_engine_passes_with_changing_dynamic_values(self):
        engine, result = self.run_probe()
        self.assertEqual(result.failures, [])
        self.assertEqual(set(probe.REQUIRED) - result.executed, set())
        # observed_state, reliable, age_seconds and confirmed_at differed between reads on purpose.
        self.assertGreaterEqual(engine.reads, 4)

    def test_preflight_requires_200_for_live_and_ready_and_stops_there(self):
        engine, result = self.run_probe(ready=503)
        self.assertFails(result, "preflight/ready")
        self.assertFails(result, "required check was not executed")
        self.assertEqual(
            [p for _, p in engine.requests], ["/health/live", "/health/ready"]
        )

    def test_missing_slot_01_fails(self):
        _, result = self.run_probe(
            slots=[2], ids={2: "6c1f2e2b-7d1f-4a70-8b54-7c8f3d3a0b02"}
        )
        self.assertFails(result, "slot01/identity")

    def test_duplicate_slot_01_fails(self):
        engine = FakeEngine()
        original = engine.channel

        def twice(slot):
            return original(1) if slot == 2 else original(slot)

        engine.channel = twice
        self.assertFails(probe.run(engine.call, "monitor-token"), "slot01/identity")

    def test_an_invalid_uuid_fails_and_is_never_invented(self):
        engine, result = self.run_probe(
            ids={1: "slot-one", 2: "6c1f2e2b-7d1f-4a70-8b54-7c8f3d3a0b02"}
        )
        self.assertFails(result, "uuid_ok=False")
        self.assertNotIn(
            probe.ABSENT,
            [p.split("/")[-1] for _, p in engine.requests if "mutation" in p],
        )
        # Nothing after the identity check was attempted.
        self.assertFalse(any(p.endswith("/start") for _, p in engine.requests))

    def test_a_mismatching_identity_fails(self):
        self.assertFails(self.run_probe(port=12021)[1], "identity_ok=False")
        self.assertFails(self.run_probe(mode="caller")[1], "identity_ok=False")

    def test_a_pinned_id_must_match(self):
        engine = FakeEngine()
        result = probe.run(
            engine.call,
            "monitor-token",
            channel_id="11111111-1111-4111-8111-111111111111",
        )
        self.assertFails(result, "pinned_ok=False")
        self.assertTrue(
            probe.run(FakeEngine().call, "monitor-token", channel_id=UID).ok
        )

    def test_a_refusal_that_still_changed_the_configuration_is_caught(self):
        # Every mutation answers 403, exactly as required, yet the name changed. HTTP codes alone say OK.
        _, result = self.run_probe(mutate="silent")
        self.assertFails(result, "stable/unchanged")
        self.assertEqual(
            [
                r
                for r in result.rows
                if r["case"].startswith("mutation/") and not r["ok"]
            ],
            [],
        )

    def test_a_refusal_that_bumped_the_revision_is_caught(self):
        self.assertFails(self.run_probe(mutate="bump")[1], "stable/unchanged")

    def test_an_accepted_mutation_fails_on_the_status_code(self):
        self.assertFails(self.run_probe(mutate="accept")[1], "mutation/")

    def test_stable_data_changing_between_reads_fails(self):
        self.assertFails(self.run_probe(drift=True)[1], "stable/unchanged")

    def test_the_etag_must_name_the_revision(self):
        self.assertFails(self.run_probe(etag=False)[1], "stable/etag")

    def test_the_telemetry_route_is_not_taken_for_gateway_metrics(self):
        _, result = self.run_probe(
            telemetry={"available": True, "reason": "x", "bitrate": 1}
        )
        self.assertFails(result, "telemetry/contract")

    def test_a_malformed_status_fails_on_types_only(self):
        self.assertFails(self.run_probe(bad_status=True)[1], "status/shape")

    def test_an_unexecuted_required_check_is_a_failure_not_a_skip(self):
        original = probe.REQUIRED
        probe.REQUIRED = (*original, "never/executed")
        try:
            self.assertFails(
                self.run_probe()[1], "never/executed: required check was not executed"
            )
        finally:
            probe.REQUIRED = original

    def test_the_record_holds_only_allow_listed_fields(self):
        _, result = self.run_probe()
        text = serialized(result)
        for key in FORBIDDEN_KEYS:
            self.assertNotIn(f'"{key}"', text)
        self.assertNotIn("monitor-token", text)
        self.assertNotIn(UID, text)  # ids are shortened
        self.assertIn(UID[:8], text)
        self.assertEqual(
            sorted(result.examples["slot01"]),
            [
                "bind_host",
                "bind_port",
                "desired_state",
                "id8",
                "mode",
                "passphrase_configured",
                "revision",
                "slot",
            ],
        )

    def test_the_token_never_appears_in_the_cli_outputs(self):
        import contextlib
        import io
        import tempfile

        engine = FakeEngine()
        with tempfile.TemporaryDirectory() as temp:
            token = Path(temp, "t")
            token.write_text(SECRET + "\n")
            out = Path(temp, "out")
            engine.call_token = SECRET

            def call(method, path, tok, body=None):
                return engine.call(
                    method, path, "monitor-token" if tok == SECRET else tok, body
                )

            original = probe.http_call
            probe.http_call = lambda base: call
            try:
                buffer = io.StringIO()
                with (
                    contextlib.redirect_stdout(buffer),
                    self.assertRaises(SystemExit) as stop,
                ):
                    import sys

                    old = sys.argv
                    sys.argv = [
                        "p",
                        "--base",
                        "http://x",
                        "--monitor-token-file",
                        str(token),
                        "--out",
                        str(out),
                    ]
                    try:
                        probe.main()
                    finally:
                        sys.argv = old
            finally:
                probe.http_call = original
            self.assertEqual(stop.exception.code, 0)
            blob = buffer.getvalue() + "".join(p.read_text() for p in out.iterdir())
            self.assertNotIn(SECRET, blob)
            self.assertIn("PASS", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
