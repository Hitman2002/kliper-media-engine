"""LAB-0A: the six confirmed read-only GET endpoints, the monitor identity and the negative probes.

Two layers. The real application with a real PostgreSQL (Lab0A) and a scripted stand-in for the Engine
(ProbeContract), which can misbehave in exactly the ways the probe must never accept. No Gateway, no
Start, no media source, no guest.
"""

import contextlib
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
        result = probe.run(self.call, MONITOR, mode="fixture")
        self.assertEqual(result.failures, [])
        self.assertTrue(result.ok)
        self.assertEqual(len(probe.MODES["fixture"]), 40)
        self.assertEqual(set(probe.MODES["fixture"]) - result.executed, set())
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

    def test_the_joint_test_mode_sends_only_the_six_confirmed_get_routes(self):
        self.seed()
        seen = set()
        inner = self.call

        def spy(method, path, token, body=None):
            seen.add((method, path.replace(self.slot1(), "{id}")))
            return inner(method, path, token, body)

        result = probe.run(spy, MONITOR)  # live is the default
        self.assertTrue(result.ok, result.failures)
        self.assertEqual({m for m, _ in seen}, {"GET"})
        allowed = {
            "/health/live", "/health/ready", API, API + "/{id}", API + "/{id}/status",
            API + "/{id}/telemetry", API + "/00000000-0000-4000-8000-000000000000",
            API + "/00000000-0000-4000-8000-000000000000/status",
            API + "/00000000-0000-4000-8000-000000000000/telemetry", API + "/not-a-uuid",
        }  # fmt: skip
        self.assertEqual({p for _, p in seen} - allowed, set())
        self.assertEqual(len(probe.MODES["live"]), 21)
        self.assertEqual(set(probe.MODES["live"]) - result.executed, set())
        self.assertFalse(any(c.startswith("mutation/") for c in result.executed))

    def test_the_fixture_mode_is_the_only_one_that_sends_mutations(self):
        self.seed()
        methods = set()
        inner = self.call

        def spy(method, path, token, body=None):
            methods.add(method)
            return inner(method, path, token, body)

        probe.run(spy, MONITOR, mode="fixture")
        self.assertEqual(methods, {"GET", "POST", "PUT", "PATCH", "DELETE"})

    def serve_app(self):
        import threading
        import time

        import uvicorn

        from control_plane.app import create_app

        server = uvicorn.Server(
            uvicorn.Config(
                create_app(self.settings), host="127.0.0.1", port=0, log_level="error"
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        self.assertTrue(server.started)
        self.addCleanup(thread.join, 10)
        self.addCleanup(setattr, server, "should_exit", True)
        port = server.servers[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}"

    def test_the_real_http_transport_against_the_real_engine(self):
        """The same probe and a short monitoring through the real transport, not through the test client."""
        self.seed()
        before = self.counts()
        base = self.serve_app()
        transport = probe.http_call(base)
        result = probe.run(transport, MONITOR)
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.executed), len(probe.MODES["live"]))
        # the real engine, real wall clock: 4 s of monitoring at the 2 s floor, final proof included
        watched = probe.poll(transport, MONITOR, duration=4.0, interval=2.0)
        self.assertTrue(watched.ok, watched.failures)
        self.assertTrue(watched.final_verified)
        self.assertGreaterEqual(watched.verifications, 2)
        self.assertEqual(self.counts(), before)

    def test_the_real_http_transport_never_sends_a_mutation(self):
        self.seed()
        base = self.serve_app()
        result = probe.run(probe.http_call(base), MONITOR, mode="fixture")
        self.assertFalse(
            result.ok
        )  # the transport refuses the fixture-only requests: nothing reached the engine
        self.assertEqual(self.counts()["lifecycle.operations"], 0)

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
        result = probe.run(self.call, MONITOR, mode="fixture")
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


class Transport(unittest.TestCase):
    """L-1: the real HTTP transport. Loopback only, never a redirect, never a proxy, bounded."""

    def serve(self, handler_class):
        import http.server
        import threading

        server = http.server.HTTPServer(("127.0.0.1", 0), handler_class)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def pair(self, mode="redirect"):
        """A front server that redirects and a second server that records what reaches it."""
        import http.server

        seen = []

        class Second(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        second = self.serve(Second)
        target = f"http://127.0.0.1:{second.server_port}"

        class Front(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302 if mode == "redirect" else 307)
                self.send_header("Location", target + "/stolen")
                self.end_headers()

            def log_message(self, *args):
                pass

        front = self.serve(Front)
        return f"http://127.0.0.1:{front.server_port}", seen

    def test_l1_a_redirect_is_not_followed_and_the_token_is_not_forwarded(self):
        for mode in ("redirect", "temporary"):
            base, seen = self.pair(mode)
            code, _, headers = probe.http_call(base)(
                "GET", "/health/live", "secret-token"
            )
            self.assertIn(
                code, (302, 307), "the redirect itself must be reported, not followed"
            )
            self.assertEqual(seen, [], "the second server must never be contacted")
            self.assertIn("Location", headers)

    def test_l1_a_redirect_fails_the_probe_and_the_monitoring(self):
        base, seen = self.pair()
        result = probe.run(probe.http_call(base), "secret-token")
        self.assertFalse(result.ok)
        self.assertEqual(seen, [])
        watched = probe.poll(
            probe.http_call(base),
            "secret-token",
            30.0,
            5.0,
            now=lambda: 0.0,
            sleep=lambda s: None,
        )
        self.assertFalse(watched.ok)
        self.assertEqual(seen, [])

    def test_l1_only_plain_http_to_a_loopback_address_is_accepted(self):
        for base in (
            "http://example.com", "http://10.0.0.5:18181", "http://192.168.1.2", "https://127.0.0.1:18181",
            "ftp://127.0.0.1", "http://user:pw@127.0.0.1:18181", "http://127.0.0.1:18181/prefix",
            "http://127.0.0.1:18181?x=1", "http://127.0.0.1:18181#f", "http://0.0.0.0:18181", "http://[::]:1",
            "http://localhost.evil.example:1", "127.0.0.1:18181", "",
        ):  # fmt: skip
            with self.subTest(base=base), self.assertRaises(probe.TransportRefused):
                probe.http_call(base)
        for base in (
            "http://127.0.0.1:18181",
            "http://127.0.0.1",
            "http://localhost:18181",
            "http://[::1]:18181",
        ):
            with self.subTest(base=base):
                probe.http_call(base)

    def test_l1_only_the_six_get_routes_can_be_requested(self):
        base, _ = self.pair()
        call = probe.http_call(base)
        for method, path in (
            ("POST", "/api/v1/channels"), ("DELETE", f"/api/v1/channels/{UID}"), ("PUT", "/health/live"),
            ("GET", "/metrics"), ("GET", "//evil.example/x"), ("GET", "http://evil.example/"),
            ("GET", f"/api/v1/channels/{UID}/configuration"), ("GET", "/api/v1/operations"),
            ("GET", "/health/live?x=1"), ("GET", f"/api/v1/channels/{UID}/../x"), ("GET", "health/live"),
        ):  # fmt: skip
            with (
                self.subTest(method=method, path=path),
                self.assertRaises(probe.TransportRefused),
            ):
                call(method, path, "secret-token")

    def test_l1_environment_proxies_are_ignored(self):
        import os

        base, seen = self.pair("redirect")
        body = []
        import http.server

        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        proxy = self.serve(Proxy)
        with unittest_env(
            http_proxy=f"http://127.0.0.1:{proxy.server_port}",
            HTTP_PROXY=f"http://127.0.0.1:{proxy.server_port}",
            no_proxy="",
        ):
            probe.http_call(base)("GET", "/health/live", "secret-token")
        self.assertEqual(body, [], "the token must not go to a proxy")
        self.assertTrue(os)

    def test_l1_the_response_size_is_bounded(self):
        import http.server

        class Big(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"x" * (probe.MAX_RESPONSE_BYTES + 10))

            def log_message(self, *args):
                pass

        server = self.serve(Big)
        code, text, _ = probe.http_call(f"http://127.0.0.1:{server.server_port}")(
            "GET", "/health/live", "t"
        )
        self.assertEqual(code, 0)
        self.assertEqual(text, "")

    def test_l1_no_answer_is_code_zero_never_a_pass(self):
        code, text, headers = probe.http_call("http://127.0.0.1:9", timeout=1)(
            "GET", "/health/live", "t"
        )
        self.assertEqual((code, text, headers), (0, "", {}))
        self.assertFalse(
            probe.run(probe.http_call("http://127.0.0.1:9", timeout=1), "t").ok
        )


@contextlib.contextmanager
def unittest_env(**values):
    import os

    old = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class FakeEngine:
    """A scripted Engine. Defaults behave like the real one; options make it misbehave."""

    def __init__(self, **options):
        self.o = {"ready": 200, "slots": [1, 2], "ids": None, "mode": "listener", "port": 12020,
                  "mutate": None, "drift": False, "telemetry": None, "etag": True, "bad_status": False,
                  "jitter": True, "now": lambda: 0.0, "change_at": None, "etag_wrong_at": None,
                  "down_at": None, "down_code": 503, "status_mutator": None}  # fmt: skip
        self.o.update(options)
        self.ids = self.o["ids"] or {1: UID, 2: "6c1f2e2b-7d1f-4a70-8b54-7c8f3d3a0b02"}
        self.revision = {s: 1 for s in self.o["slots"]}
        self.name = {s: f"Channel {s}" for s in self.o["slots"]}
        self.reads = 0
        self.requests = []
        self.requests_after_down = 0

    def channel(self, slot):
        self.reads += 1
        age = 3.0 + (self.reads % 7 if self.o["jitter"] else 0)
        return {
            "id": self.ids[slot], "slot": slot, "revision": self.revision[slot], "passphrase_configured": False,
            "configuration": {"name": self.name[slot] + ("*" if self.o["change_at"] is not None and self.o["now"]() >= self.o["change_at"] else ""), "mode": self.o["mode"], "bind_host": "127.0.0.1",
                              "bind_port": self.o["port"], "remote_host": None, "allowed_cidrs": ["127.0.0.1/32"]},
            "status": self.status(age),
        }  # fmt: skip

    def status(self, age=3.0):
        reliable = (
            int(self.o["now"]() // 60) % 2 == 0
        )  # flips every minute of the (simulated) clock
        s = {
            "desired_state": "stopped",
            "observed_state": "stopped" if reliable else "unknown",
            "process_health": "inactive" if reliable else "unknown",
            "source": "systemd", "reliable": reliable, "age_seconds": age,
            "runtime_generation": None, "applied_revision": 1 if reliable else None,
            "last_confirmed_state": None, "last_confirmed_health": None,
            "confirmed_at": f"2026-12-21T10:00:{self.reads % 60:02d}Z", "confirmed_generation": None,
            "quarantined": False, "quarantine_reason": None, "quarantine_since": None,
            "quarantine_generation": None, "exit_confirmed": reliable,
        }  # fmt: skip
        if self.o["bad_status"]:
            s["reliable"] = "yes"
        if self.o["status_mutator"]:
            s = self.o["status_mutator"](s, self.o["now"]())
        return s

    def call(self, method, path, token, body=None):
        self.requests.append((method, path))
        if self.o["down_at"] is not None and self.o["now"]() >= self.o["down_at"]:
            self.requests_after_down += 1
            return self.o["down_code"], "{}", {}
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
            if (
                self.o["etag_wrong_at"] is not None
                and self.o["now"]() >= self.o["etag_wrong_at"]
            ):
                etag = '"99"'
            return 200, json.dumps(self.channel(slot)), {"ETag": etag}
        if parts[1] == "status":
            return 200, json.dumps(self.status()), {}
        return 200, json.dumps(self.o["telemetry"] or probe.TELEMETRY), {}


class ProbeContract(unittest.TestCase):
    def run_probe(self, via="fixture", **options):
        engine = FakeEngine(**options)
        result = probe.run(engine.call, "monitor-token", mode=via)
        return engine, result

    def assertFails(self, result, fragment):
        self.assertFalse(result.ok, result.failures)
        self.assertIn(fragment, " ".join(result.failures))

    def test_a_correct_engine_passes_with_changing_dynamic_values(self):
        engine, result = self.run_probe()
        self.assertEqual(result.failures, [])
        self.assertEqual(set(probe.MODES["fixture"]) - result.executed, set())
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
        self.assertFails(
            probe.run(engine.call, "monitor-token", mode="fixture"), "slot01/identity"
        )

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
        original = probe.MODES["live"]
        probe.MODES["live"] = (*original, "never/executed")
        try:
            result = self.run_probe(via="live")[1]
            self.assertFails(result, "never/executed: required check was not executed")
        finally:
            probe.MODES["live"] = original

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

    def test_live_mode_never_sends_a_mutation_and_passes_on_a_correct_engine(self):
        engine, result = self.run_probe(via="live")
        self.assertEqual(result.failures, [])
        self.assertEqual({m for m, _ in engine.requests}, {"GET"})
        self.assertEqual(len(result.executed), len(probe.MODES["live"]))

    def test_live_mode_still_catches_a_changed_identity_and_telemetry(self):
        self.assertFails(self.run_probe(via="live", port=12021)[1], "identity_ok=False")
        telemetry = {"available": True, "reason": "x"}
        self.assertFails(
            self.run_probe(via="live", telemetry=telemetry)[1], "telemetry/contract"
        )

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            probe.run(FakeEngine().call, "monitor-token", mode="everything")

    def poll_engine(self, duration=1200.0, interval=5.0, **options):
        clock = [0.0]
        options.setdefault("now", lambda: clock[0])
        engine = FakeEngine(**options)
        result = probe.poll(
            engine.call, "monitor-token", duration, interval,
            now=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )  # fmt: skip
        return engine, result

    def test_twenty_minutes_of_monitoring_is_get_only_and_passes(self):
        engine, result = self.poll_engine()
        self.assertEqual(result.failures, [])
        self.assertTrue(result.ok)
        self.assertGreaterEqual(result.polls, 239)
        self.assertEqual({m for m, _ in engine.requests}, {"GET"})
        self.assertEqual(sum(result.verdicts.values()), result.polls)

    def test_monitoring_fails_on_changed_stable_data_a_bad_status_or_contract(self):
        self.assertFalse(self.poll_engine(drift=True)[1].ok)
        self.assertFalse(self.poll_engine(bad_status=True)[1].ok)
        self.assertFalse(
            self.poll_engine(telemetry={"available": True, "reason": "x"})[1].ok
        )
        self.assertFalse(self.poll_engine(ready=503)[1].ok)
        self.assertFalse(
            self.poll_engine(
                slots=[2], ids={2: "6c1f2e2b-7d1f-4a70-8b54-7c8f3d3a0b02"}
            )[1].ok
        )

    def test_monitoring_never_polls_faster_than_two_seconds(self):
        with self.assertRaises(ValueError):
            self.poll_engine(interval=1.0)

    def test_monitoring_counts_verdicts_without_comparing_them(self):
        _, result = self.poll_engine(duration=180.0)
        self.assertTrue(result.ok, result.failures)
        self.assertGreater(result.verdicts["OK"], 0)
        self.assertGreater(
            result.verdicts["UNKNOWN"], 0
        )  # the stand-in alternates reliable on purpose
        self.assertLessEqual(result.longest_non_ok, 12)  # one minute of non-OK at most

    # ---- L-2: stable data and ETag, fail-closed, during and at the end of the monitoring ----

    def test_l2_a_change_in_the_last_seconds_is_caught_by_the_final_check(self):
        engine, result = self.poll_engine(
            duration=1230.0, change_at=1215.0
        )  # after the last check
        self.assertFalse(result.ok)
        self.assertIn("stable", " ".join(result.failures))

    def test_l2_a_wrong_etag_in_the_last_seconds_is_caught_by_the_final_check(self):
        _, result = self.poll_engine(duration=1230.0, etag_wrong_at=1215.0)
        self.assertFalse(result.ok)
        self.assertIn("ETag", " ".join(result.failures))

    def test_l2_a_change_mid_run_stops_the_monitoring_at_once(self):
        engine, result = self.poll_engine(change_at=300.0)
        self.assertFalse(result.ok)
        self.assertLessEqual(
            result.polls, 72, "it must not keep polling for the remaining minutes"
        )
        self.assertEqual(result.summary()["aborted"], True)

    def test_l2_a_wrong_etag_from_the_start_fails_before_any_poll_counts(self):
        _, result = self.poll_engine(etag=False)
        self.assertFalse(result.ok)
        self.assertEqual(result.polls, 0)

    def test_l2_the_final_check_is_part_of_success(self):
        _, result = self.poll_engine()
        self.assertTrue(result.ok, result.failures)
        summary = result.summary()
        self.assertTrue(summary["final_verified"])
        self.assertGreaterEqual(
            summary["verifications"], 21
        )  # start, every minute, and the end

    def test_l2_a_run_that_cannot_reach_the_final_check_is_not_a_pass(self):
        engine = FakeEngine()
        calls = []

        def call(method, path, token, body=None):
            calls.append(path)
            if len(calls) > 40:
                raise OSError("connection lost")
            return engine.call(method, path, token, body)

        clock = [0.0]
        result = probe.poll(
            call, "monitor-token", 1200.0, 5.0,
            now=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )  # fmt: skip
        self.assertFalse(result.ok)
        self.assertFalse(result.summary()["final_verified"])

    def test_l2_the_list_and_the_channel_must_agree_every_time(self):
        engine = FakeEngine()
        original = engine.call
        state = {"n": 0}

        def call(method, path, token, body=None):
            code, text, headers = original(method, path, token, body)
            if path == API and token:
                state["n"] += 1
                if state["n"] >= 3:  # the list starts to disagree with the channel
                    channels = json.loads(text)
                    channels[0]["revision"] += 1
                    text = json.dumps(channels)
            return code, text, headers

        clock = [0.0]
        result = probe.poll(
            call, "monitor-token", 600.0, 5.0,
            now=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )  # fmt: skip
        self.assertFalse(result.ok)

    # ---- L-3: an unexpected 503 ends it at once; status answers are validated strictly ----

    def test_l3_an_unexpected_503_ends_the_monitoring_with_no_further_request(self):
        engine, result = self.poll_engine(down_at=300.0, down_code=503)
        self.assertFalse(result.ok)
        self.assertIn("503", " ".join(result.failures))
        self.assertEqual(engine.requests[-1][0], "GET")
        self.assertEqual(result.summary()["aborted"], True)
        # exactly one request met the outage: the monitoring did not go on asking
        down_requests = engine.requests_after_down
        self.assertEqual(down_requests, 1)

    def test_l3_any_unexpected_code_ends_it_at_once_too(self):
        for code in (500, 502, 401, 403, 404, 302):
            with self.subTest(code=code):
                engine, result = self.poll_engine(down_at=100.0, down_code=code)
                self.assertFalse(result.ok)
                self.assertEqual(engine.requests_after_down, 1)

    def test_l3_the_single_run_stops_at_the_first_unexpected_503_after_preflight(self):
        engine = FakeEngine(down_at=0.0, now=lambda: 1.0, down_code=503)
        # the preflight itself is the first request, and it ends the run (already the rule)
        result = probe.run(engine.call, "monitor-token", mode="fixture")
        self.assertFalse(result.ok)
        self.assertEqual(len(engine.requests), 1)
        later = FakeEngine()
        original = later.call
        counter = {"n": 0}

        def call(method, path, token, body=None):
            counter["n"] += 1
            if counter["n"] == 6:
                return 503, "{}", {}
            return original(method, path, token, body)

        result = probe.run(call, "monitor-token", mode="fixture")
        self.assertFalse(result.ok)
        self.assertEqual(
            counter["n"], 6, "nothing is requested after the unexpected 503"
        )
        self.assertIn("503", " ".join(result.failures))

    def test_l3_strict_status_validation(self):
        good = FakeEngine().status()
        self.assertEqual(probe.validate_status(good), [])
        reliable = {**good, "reliable": True, "observed_state": "listening", "process_health": "healthy",
                    "exit_confirmed": False, "age_seconds": 2.0, "applied_revision": 1}  # fmt: skip
        self.assertEqual(probe.validate_status(reliable), [])
        bad = {
            "missing key": {k: v for k, v in good.items() if k != "age_seconds"},
            "extra key": {**good, "bitrate": 1},
            "desired state": {**good, "desired_state": "paused"},
            "source": {**good, "source": "cloud"},
            "reliable string": {**good, "reliable": "yes"},
            "age bool": {**good, "age_seconds": True},
            "age string": {**good, "age_seconds": "3"},
            "age negative": {**good, "age_seconds": -1},
            "age nan": {**good, "age_seconds": float("nan")},
            "generation negative": {**good, "runtime_generation": -1},
            "generation float": {**good, "runtime_generation": 1.5},
            "state empty": {**good, "observed_state": ""},
            "state upper": {**good, "observed_state": "Running"},
            "state not string": {**good, "process_health": 3},
            "timestamp": {**good, "confirmed_at": "yesterday"},
            "unreliable but known state": {**good, "reliable": False, "observed_state": "running"},
            "unreliable but exit confirmed": {**good, "reliable": False, "exit_confirmed": True},
            "reliable without age": {**reliable, "age_seconds": None},
            "reliable but stale": {**reliable, "age_seconds": 40.0},
            "reliable but quarantined": {**reliable, "quarantined": True},
            "reliable with unknown health": {**reliable, "process_health": "unknown"},
            "quarantined but not orphaned": {**good, "quarantined": True, "quarantine_reason": "x"},
            "not an object": [],
        }  # fmt: skip
        for name, status in bad.items():
            with self.subTest(case=name):
                self.assertNotEqual(probe.validate_status(status), [], name)

    def test_l3_the_embedded_channel_status_is_validated_as_strictly(self):
        def broken(status, now):
            status.pop("quarantine_since")
            return status

        engine = FakeEngine(status_mutator=broken)
        result = probe.run(engine.call, "monitor-token", mode="fixture")
        self.assertFalse(result.ok)
        self.assertIn("status/shape", " ".join(result.failures))

    def test_l3_a_malformed_status_ends_the_monitoring_at_once(self):
        def broken(status, now):
            status.pop("age_seconds")
            return status

        engine, result = self.poll_engine(status_mutator=broken)
        self.assertFalse(result.ok)
        self.assertLess(result.polls, 3)

    def test_l3_a_status_that_turns_malformed_late_is_caught_where_it_happens(self):
        def broken(status, now):
            if now >= 600.0:
                status["reliable"] = "yes"
            return status

        _, result = self.poll_engine(status_mutator=broken)
        self.assertFalse(result.ok)
        self.assertLess(result.polls, 130)

    def test_l3_the_full_simulated_campaign_still_passes_with_strict_validation(self):
        engine, result = self.poll_engine()
        self.assertTrue(result.ok, result.failures)
        self.assertGreaterEqual(result.polls, 239)
        self.assertEqual({m for m, _ in engine.requests}, {"GET"})
        out = os.environ.get("KLIPER_LAB0A_OUT")
        if out:  # evidence of the simulated 20-minute campaign (simulated clock, scripted Engine)
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, "poll-summary-simulated.json").write_text(
                json.dumps(result.summary(), indent=2) + "\n"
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
