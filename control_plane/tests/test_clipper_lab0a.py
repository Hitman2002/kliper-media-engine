"""LAB-0A: the six confirmed read-only GET endpoints, the monitor identity and the negative probes.

Two layers. The real application with a real PostgreSQL (Lab0A) and a scripted stand-in for the Engine
(ProbeContract), which can misbehave in exactly the ways the probe must never accept. No Gateway, no
Start, no media source, no guest.
"""

import contextlib
import importlib.util
import json
import re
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


def setUpModule():
    """The fixture transport exists only inside this declared, isolated local test environment."""
    os.environ[probe.FIXTURE_ENV] = probe.FIXTURE_ENV_VALUE


def tearDownModule():
    os.environ.pop(probe.FIXTURE_ENV, None)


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

    def content(self):
        """Count and content digest of every base table in schemas public and lifecycle."""
        with connect(self.admin) as db:
            tables = db.execute(
                "SELECT table_schema s, table_name t FROM information_schema.tables "
                "WHERE table_type = 'BASE TABLE' AND table_schema IN ('public', 'lifecycle') ORDER BY 1, 2"
            ).fetchall()
            return {
                f"{t['s']}.{t['t']}": tuple(
                    db.execute(
                        f"SELECT count(*) c, md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) h "
                        f"FROM {t['s']}.{t['t']} x"
                    )
                    .fetchone()
                    .values()
                )
                for t in tables
            }

    def test_the_content_of_all_tables_is_known_and_unchanged_after_every_matrix_case(
        self,
    ):
        self.seed()
        before = self.content()
        self.assertEqual(len(before), 15, sorted(before))
        for body in (b"", b"\xff", b"{}"):
            seen = []

            def wrap(app, body=body, seen=seen):
                async def inner(scope, receive, send):
                    seen.append(scope["path"])
                    hit = len(seen) == 3

                    async def respond(event):
                        if hit and event["type"] == "http.response.start":
                            event = {
                                "type": "http.response.start",
                                "status": 403,
                                "headers": [
                                    (b"content-length", str(len(body)).encode())
                                ],
                            }
                        elif hit and event["type"] == "http.response.body":
                            event = {"type": "http.response.body", "body": body}
                        await send(event)

                    await app(scope, receive, respond)

                return inner

            result = probe.run(probe.fixture_call(self.serve_app(wrap=wrap)), MONITOR)
            self.assertFalse(result.ok)
            self.assertEqual(len(seen), 3)
            self.assertEqual(self.content(), before)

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
            seen.add(
                (
                    method,
                    re.sub(
                        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                        lambda m: m.group() if m.group() == probe.ABSENT else "{id}",
                        path,
                    ),
                )
            )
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

    def serve_app(self, port=0, wrap=None):
        import threading
        import time

        import uvicorn

        from control_plane.app import create_app

        server = uvicorn.Server(
            uvicorn.Config(
                wrap(create_app(self.settings)) if wrap else create_app(self.settings),
                host="127.0.0.1",
                port=port,
                log_level="error",
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        if not server.started and port:
            self.skipTest(f"127.0.0.1:{port} is in use on this machine")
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
        transport = probe.fixture_call(base)
        result = probe.run(transport, MONITOR)
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.executed), len(probe.MODES["live"]))
        # the real engine, real wall clock: 4 s of monitoring at the 2 s floor, final proof included
        watched = probe.poll(transport, MONITOR, duration=4.0, interval=2.0)
        self.assertTrue(watched.ok, watched.failures)
        self.assertTrue(watched.final_verified)
        self.assertGreaterEqual(watched.verifications, 2)
        self.assertEqual(self.counts(), before)

    def test_the_real_transport_against_the_exact_agreed_endpoint(self):
        """http_call itself, not the fixture transport, on exactly 127.0.0.1:18181, with the real Engine."""
        self.seed()
        before = self.counts()
        self.serve_app(port=18181)
        transport = probe.http_call(probe.LAB_ENDPOINT)
        result = probe.run(transport, MONITOR)
        self.assertEqual(result.failures, [])
        self.assertEqual(len(result.executed), len(probe.MODES["live"]))
        watched = probe.poll(transport, MONITOR, duration=4.0, interval=2.0)
        self.assertTrue(watched.ok, watched.failures)
        self.assertTrue(watched.final_verified)
        self.assertEqual(self.counts(), before)

    def test_a_changed_final_etag_over_real_http_fails_the_run_and_the_monitoring(self):
        """The ETag header of the second AUTHORISED read of slot 01 is changed; the body stays identical."""
        self.seed()
        cid = self.slot1()
        for mode in ("run", "poll"):
            seen = {"n": 0}

            def wrap(app, seen=seen):
                async def inner(scope, receive, send):
                    authorised = any(
                        k == b"authorization" for k, _ in scope.get("headers", [])
                    )
                    hit = (
                        scope["type"] == "http"
                        and scope["path"] == f"{API}/{cid}"
                        and authorised
                    )
                    if hit:
                        seen["n"] += 1

                    async def respond(event):
                        if (
                            hit
                            and seen["n"] >= 2
                            and event["type"] == "http.response.start"
                        ):
                            event["headers"] = [
                                (k, b'"99"' if k.lower() == b"etag" else v)
                                for k, v in event["headers"]
                            ]
                        await send(event)

                    await app(scope, receive, respond)

                return inner

            transport = probe.fixture_call(self.serve_app(wrap=wrap))
            if mode == "run":
                result = probe.run(transport, MONITOR, channel_id=cid)
                self.assertFalse(
                    result.ok, "the single run must fail on the final ETag"
                )
                self.assertIn("ETag", " ".join(result.failures))
            else:
                watched = probe.poll(
                    transport, MONITOR, duration=4.0, interval=2.0, channel_id=cid
                )
                self.assertFalse(watched.ok)
                self.assertFalse(watched.final_verified)
            self.assertGreaterEqual(seen["n"], 2)

    def test_l3b_over_real_http_a_changed_code_with_an_empty_unreadable_or_wrong_body_stops_the_run(
        self,
    ):
        self.seed()
        for body in (b"", b"\xff", b"{}"):
            seen = []

            def wrap(app, body=body, seen=seen):
                async def inner(scope, receive, send):
                    seen.append(scope["path"])
                    hit = len(seen) == 3

                    async def respond(event):
                        if hit and event["type"] == "http.response.start":
                            event = {
                                "type": "http.response.start",
                                "status": 403,
                                "headers": [
                                    (b"content-length", str(len(body)).encode())
                                ],
                            }
                        elif hit and event["type"] == "http.response.body":
                            event = {"type": "http.response.body", "body": body}
                        await send(event)

                    await app(scope, receive, respond)

                return inner

            transport = probe.fixture_call(self.serve_app(wrap=wrap))
            result = probe.run(transport, MONITOR)
            self.assertFalse(result.ok)
            self.assertEqual(len(seen), 3)

    def test_l3c_over_real_http_a_failed_run_or_monitoring_closes_its_session_and_the_database_is_unchanged(
        self,
    ):
        self.seed()
        cid = self.slot1()
        before = self.content()
        cases = {
            "empty live": ("/health/live", 1, {"body": b""}),
            "empty ready": ("/health/ready", 1, {"body": b""}),
            "wrong 403 with empty body": (API, 1, {"status": 403, "body": b""}),
            "wrong ETag": (f"{API}/{cid}", 2, {"etag": b'"999"'}),
            "invalid telemetry": (f"{API}/{cid}/telemetry", 1, {"body": b'{"available":0,"reason":"supervisor_not_connected"}'}),
        }  # fmt: skip
        for name, (target, nth, change) in cases.items():
            for mode in ("run", "poll"):
                if mode == "poll" and name == "wrong 403 with empty body":
                    continue  # the monitoring has no negative probes
                with self.subTest(case=name, mode=mode):
                    seen = []

                    def wrap(app, target=target, nth=nth, change=change, seen=seen):
                        async def inner(scope, receive, send):
                            authorised = any(
                                k == b"authorization"
                                for k, _ in scope.get("headers", [])
                            )
                            seen.append(scope["path"])
                            hit = scope["path"] == target and (nth == 1 or authorised)
                            if hit:
                                seen_hits = sum(1 for x in seen if x == target)
                                hit = seen_hits >= nth

                            async def respond(event):
                                if hit and event["type"] == "http.response.start":
                                    headers = [
                                        (k, v)
                                        for k, v in event["headers"]
                                        if k not in (b"content-length",)
                                    ]
                                    if "etag" in change:
                                        headers = [
                                            (k, change["etag"] if k == b"etag" else v)
                                            for k, v in headers
                                        ]
                                    if "body" in change:
                                        headers.append(
                                            (
                                                b"content-length",
                                                str(len(change["body"])).encode(),
                                            )
                                        )
                                    event = {
                                        "type": "http.response.start",
                                        "status": change.get("status", event["status"]),
                                        "headers": headers,
                                    }
                                elif (
                                    hit
                                    and event["type"] == "http.response.body"
                                    and "body" in change
                                ):
                                    event = {
                                        "type": "http.response.body",
                                        "body": change["body"],
                                    }
                                await send(event)

                            await app(scope, receive, respond)

                        return inner

                    transport = probe.fixture_call(self.serve_app(wrap=wrap))
                    if mode == "run":
                        result = probe.run(transport, MONITOR, channel_id=cid)
                    else:
                        result = probe.poll(
                            transport,
                            MONITOR,
                            duration=4.0,
                            interval=2.0,
                            channel_id=cid,
                        )
                    self.assertFalse(result.ok)
                    self.assertTrue(
                        result.session.closed,
                        "the failed execution left its session open",
                    )
                    count = len(seen)
                    with self.assertRaises(probe.Halt):
                        result.session.request("GET", "/health/live", None)
                    self.assertEqual(
                        len(seen), count, "the explicit request reached the server"
                    )
                    self.assertEqual(self.content(), before)

    def test_the_real_http_transport_never_sends_a_mutation(self):
        self.seed()
        base = self.serve_app()
        result = probe.run(probe.fixture_call(base), MONITOR, mode="fixture")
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
        self.assertNotEqual(
            probe.validate_status({**FakeEngine().status(), "age_seconds": -1}), []
        )  # invalid, not a verdict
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
            code, _, headers = probe.fixture_call(base)(
                "GET", "/health/live", "secret-token"
            )
            self.assertIn(
                code, (302, 307), "the redirect itself must be reported, not followed"
            )
            self.assertEqual(seen, [], "the second server must never be contacted")
            self.assertIn("Location", headers)

    def test_l1_a_redirect_fails_the_probe_and_the_monitoring(self):
        base, seen = self.pair()
        result = probe.run(probe.fixture_call(base), "secret-token")
        self.assertFalse(result.ok)
        self.assertEqual(seen, [])
        watched = probe.poll(
            probe.fixture_call(base),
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
                probe.fixture_call(base)
        for base in (
            "http://127.0.0.1:18181",
            "http://127.0.0.1",
            "http://localhost:18181",
            "http://[::1]:18181",
        ):
            with self.subTest(base=base):
                probe.fixture_call(base)

    def test_l1_only_the_six_get_routes_can_be_requested(self):
        base, _ = self.pair()
        call = probe.fixture_call(base)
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
            probe.fixture_call(base)("GET", "/health/live", "secret-token")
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
        code, text, _ = probe.fixture_call(f"http://127.0.0.1:{server.server_port}")(
            "GET", "/health/live", "t"
        )
        self.assertEqual(code, 0)
        self.assertEqual(text, "")

    def test_l1_no_answer_is_code_zero_never_a_pass(self):
        code, text, headers = probe.fixture_call("http://127.0.0.1:9", timeout=1)(
            "GET", "/health/live", "t"
        )
        self.assertEqual((code, text, headers), (0, "", {}))
        self.assertFalse(
            probe.run(probe.fixture_call("http://127.0.0.1:9", timeout=1), "t").ok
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
                  "down_at": None, "down_code": 503, "status_mutator": None,
                  "hook": None, "etag_from_get": None}  # fmt: skip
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
        result = self._call(method, path, token, body)
        if self.o["hook"]:
            result = self.o["hook"](self, method, path, *result) or result
        return result

    def _call(self, method, path, token, body=None):
        if self.o["down_at"] is not None and self.o["now"]() >= self.o["down_at"]:
            self.requests_after_down += 1
            return self.o["down_code"], "{}", {}
        if path == "/health/live":
            return 200, '{"status":"ok"}', {}
        if path == "/health/ready":
            return self.o["ready"], '{"status":"ready"}', {}
        if token != "monitor-token":
            return 401, '{"detail":"Authentication required"}', {}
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
            return 403, '{"detail":"Management permission required"}', {}
        if path == API:
            return 200, json.dumps([self.channel(s) for s in self.o["slots"]]), {}
        parts = path[len(API) + 1 :].split("/")
        if not parts[0] or parts[0] == "not-a-uuid":
            return 422, '{"detail":"Invalid request configuration"}', {}
        slot = next((s for s in self.o["slots"] if self.ids[s] == parts[0]), None)
        if slot is None:
            return 404, '{"detail":"Channel not found"}', {}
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
            self.detail_gets = getattr(self, "detail_gets", 0) + 1
            if self.o["etag_from_get"] and self.detail_gets >= self.o["etag_from_get"]:
                etag = '"99"'  # the body stays identical, only the ETag header is wrong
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
        self.assertFails(result, "not a UUID")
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
            "reliable with an unknown health": {**reliable, "process_health": "unknown"},
            "unknown observed state word": {**good, "observed_state": "SYNTHETIC_REVIEW_MARKER"},
            "unknown health word": {**good, "process_health": "melting"},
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

    # ======================= Phase 3A.1.4: the independent review's findings =======================

    def timestamps(self, value):
        status = {**FakeEngine().status(), "confirmed_at": value}
        return probe.validate_status(status)

    def test_l3_dates_are_real_calendar_dates_with_a_time_zone(self):
        for good in (
            "2026-12-21T10:00:00Z", "2026-12-21T10:00:00.123456Z", "2026-12-21T10:00:00+01:00",
            "2026-02-28T23:59:59-05:30", "2028-02-29T00:00:00Z",
        ):  # fmt: skip
            with self.subTest(value=good):
                self.assertEqual(self.timestamps(good), [])
        for bad in (
            "2026-02-30T27:01:00Z", "2026-02-30T10:00:00Z", "2026-13-01T10:00:00Z", "2026-12-32T10:00:00Z",
            "2027-02-29T10:00:00Z", "2026-12-21T24:00:00Z", "2026-12-21T10:60:00Z", "2026-12-21T10:00:60Z",
            "2026-12-21T10:00:00", "2026-12-21 10:00:00Z", "2026-12-21T10:00:00+25:00",
            "2026-12-21T10:00:00+01:60", "2026-12-21T10:00:00.1234567Z", "yesterday", "", 20261221, True,
        ):  # fmt: skip
            with self.subTest(value=bad):
                self.assertNotEqual(self.timestamps(bad), [])

    def test_l3_a_null_is_allowed_only_where_the_contract_allows_it(self):
        good = (
            FakeEngine().status()
        )  # an unreliable-looking base that is valid with these nulls
        good = {**good, "reliable": False, "observed_state": "unknown", "process_health": "unknown",
                "applied_revision": None, "exit_confirmed": False}  # fmt: skip
        nullable = ("age_seconds", "runtime_generation", "applied_revision", "last_confirmed_state",
                    "last_confirmed_health", "confirmed_at", "confirmed_generation", "quarantine_reason",
                    "quarantine_since", "quarantine_generation")  # fmt: skip
        for key in nullable:
            with self.subTest(nullable=key):
                self.assertEqual(probe.validate_status({**good, key: None}), [])
        for key in (
            "desired_state",
            "observed_state",
            "process_health",
            "source",
            "reliable",
            "quarantined",
            "exit_confirmed",
        ):
            with self.subTest(not_nullable=key):
                self.assertNotEqual(probe.validate_status({**good, key: None}), [])

    def test_l3_an_invalid_date_ends_the_monitoring_with_no_further_request(self):
        def bad_date(engine, method, path, code, text, headers):
            if path.endswith("/status") and engine.o["now"]() >= 10.0:
                value = json.loads(text)
                value["confirmed_at"] = "2026-02-30T27:01:00Z"
                return code, json.dumps(value), headers

        engine, result = self.poll_engine(duration=60.0, hook=bad_date)
        self.assertFalse(result.ok)
        self.assertFalse(result.final_verified)
        self.assertTrue(result.summary()["aborted"])
        self.assertEqual(
            engine.requests[-1][1].rsplit("/", 1)[-1],
            "status",
            "the last request was the invalid answer",
        )

    def after_fault(self, fault, *, mode, **options):
        """Run with one scripted fault. Returns the number of requests the Engine saw AFTER the faulty answer."""
        state = {"n": 0, "fault_at": None}

        def hook(engine, method, path, code, text, headers):
            state["n"] += 1
            answer = fault(engine, method, path, code, text, headers, state)
            if answer is not None and state["fault_at"] is None:
                state["fault_at"] = state["n"]
                return answer

        engine = FakeEngine(hook=hook, **options)
        if mode == "run":
            result = probe.run(engine.call, "monitor-token", mode="live")
        else:
            clock = [0.0]
            engine.o["now"] = lambda: clock[0]
            result = probe.poll(
                engine.call, "monitor-token", 60.0, 5.0, now=lambda: clock[0],
                sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            )  # fmt: skip
        self.assertIsNotNone(state["fault_at"], "the fault was never reached")
        return len(engine.requests) - state["fault_at"], result

    def test_l3_after_any_fault_no_request_follows_in_the_single_run_and_in_the_monitoring(
        self,
    ):
        def on(path_end, answer, nth=1):
            def fault(engine, method, path, code, text, headers, state):
                if path.endswith(path_end):
                    state[path_end] = state.get(path_end, 0) + 1
                    if state[path_end] == nth:
                        return answer(code, text, headers)

            return fault

        faults = {
            "503 on a detail": on(f"/channels/{UID}", lambda c, t, h: (503, "", {}), 2),
            "503 on the list": on("/api/v1/channels", lambda c, t, h: (503, "", {}), 2),
            "503 on a status": on("/status", lambda c, t, h: (503, "", {})),
            "transport error": on("/status", lambda c, t, h: (0, "", {})),
            "redirect": on("/status", lambda c, t, h: (302, "", {"Location": "http://elsewhere.example/"})),
            "empty 200 on ready": on("/health/ready", lambda c, t, h: (200, "", h)),
            "wrong body on live": on("/health/live", lambda c, t, h: (200, '{"status":"fine"}', h)),
            "not JSON": on("/status", lambda c, t, h: (200, "{", h)),
            "empty telemetry": on("/telemetry", lambda c, t, h: (200, "", h)),
            "bad date": on("/status", lambda c, t, h: (200, json.dumps({**json.loads(t), "confirmed_at": "2026-02-30T27:01:00Z"}), h)),
            "string boolean": on("/status", lambda c, t, h: (200, json.dumps({**json.loads(t), "reliable": "yes"}), h)),
        }  # fmt: skip
        for name, fault in faults.items():
            for mode in ("run", "poll"):
                with self.subTest(fault=name, mode=mode):
                    after, result = self.after_fault(fault, mode=mode)
                    self.assertFalse(result.ok)
                    self.assertEqual(
                        after, 0, "the Engine saw a request after the faulty answer"
                    )

    # ---- Phase 3A.1.6: L-3a (strict types) and L-3b (bodies of the expected refusals)

    def telemetry_fault(self, mutate):
        def fault(engine, method, path, code, text, headers, state):
            if path.endswith("/telemetry") and code == 200:
                return 200, json.dumps(mutate(json.loads(text))), headers

        return fault

    def test_l3a_telemetry_must_be_exactly_the_documented_body_with_a_real_boolean(
        self,
    ):
        bad = {
            "available 0": lambda t: {**t, "available": 0},
            "available 0.0": lambda t: {**t, "available": 0.0},
            "available 'false'": lambda t: {**t, "available": "false"},
            "available ''": lambda t: {**t, "available": ""},
            "available null": lambda t: {**t, "available": None},
            "available []": lambda t: {**t, "available": []},
            "available 1": lambda t: {**t, "available": 1},
            "available true": lambda t: {**t, "available": True},
            "reason changed": lambda t: {**t, "reason": "other"},
            "reason missing": lambda t: {"available": False},
            "extra key": lambda t: {**t, "extra": 1},
            "not an object": lambda t: [t],
        }
        for name, mutate in bad.items():
            for mode in ("run", "poll"):
                with self.subTest(fault=name, mode=mode):
                    after, result = self.after_fault(
                        self.telemetry_fault(mutate), mode=mode
                    )
                    self.assertFalse(result.ok)
                    self.assertEqual(
                        after, 0, "a request followed the invalid telemetry"
                    )
                    if mode == "run":
                        self.assertNotIn("telemetry", result.examples)
                    else:
                        self.assertFalse(result.final_verified)
                        self.assertFalse(
                            result.acceptance()["evaluated"],
                            "a failed execution is not rated",
                        )

    def test_l3a_the_documented_boolean_false_still_passes_in_both_modes(self):
        _, result = self.run_probe()
        self.assertEqual(result.failures, [])
        self.assertIs(result.examples["telemetry"]["available"], False)
        _, watched = self.poll_engine()
        self.assertTrue(watched.ok, watched.failures)

    def test_l3a_no_comparison_lets_a_number_stand_for_a_boolean(self):
        self.assertFalse(probe.strict_equal({"a": 0}, {"a": False}))
        self.assertFalse(probe.strict_equal({"a": 1}, {"a": True}))
        self.assertFalse(probe.strict_equal([0.0], [False]))
        self.assertFalse(probe.strict_equal(1, 1.0))
        self.assertFalse(probe.strict_equal({"a": 0}, {"a": 0, "b": 1}))
        self.assertTrue(
            probe.strict_equal(
                {"a": False, "b": [1, "x", None]}, {"b": [1, "x", None], "a": False}
            )
        )

    def test_l3a_a_boolean_that_turns_into_a_number_in_stable_data_is_a_change(self):
        def list_says_false_detail_says_zero(engine, method, path, code, text, headers):
            if (
                code == 200
                and (path == API or path.startswith(API + "/"))
                and not path.endswith(("/status", "/telemetry"))
            ):
                value = json.loads(text)
                flag = 0 if path != API else False
                for channel in value if isinstance(value, list) else [value]:
                    channel["configuration"]["flag"] = flag
                return 200, json.dumps(value), headers

        for mode in ("run", "poll"):
            with self.subTest(mode=mode):
                engine = FakeEngine(hook=list_says_false_detail_says_zero)
                if mode == "run":
                    result = probe.run(engine.call, "monitor-token", mode="live")
                else:
                    clock = [0.0]
                    engine.o["now"] = lambda: clock[0]
                    result = probe.poll(
                        engine.call, "monitor-token", 60.0, 5.0, now=lambda: clock[0],
                        sleep=lambda n: clock.__setitem__(0, clock[0] + n),
                    )  # fmt: skip
                self.assertFalse(result.ok)
                self.assertRegex(
                    engine.requests[-1][1],
                    rf"/channels/{UID}$",
                    "stopped on the first detail read",
                )

    def refusal_fault(self, code, answer, method=None):
        def fault(engine, method_, path, got, text, headers, state):
            if got == code and (method is None or method_ == method):
                return got, answer, headers

        return fault

    def test_l3b_an_expected_refusal_without_its_documented_body_stops_the_run(self):
        wrong = {
            "empty": "",
            "empty object": "{}",
            "not JSON": "refused",
            "other detail": '{"detail":"nope"}',
            "extra key": '{"detail":"%s","x":1}',
            "detail not a string": '{"detail":0}',
            "a list": "[]",
        }
        for code in (401, 404, 422):
            for name, body in wrong.items():
                with self.subTest(code=code, body=name):
                    detail = probe.NEGATIVE_BODIES[code]["detail"]
                    after, result = self.after_fault(
                        self.refusal_fault(code, body.replace("%s", detail)), mode="run"
                    )
                    self.assertFalse(result.ok)
                    self.assertEqual(
                        after, 0, "a request followed the refusal without its body"
                    )
                    self.assertIn("(body)", " ".join(result.failures))

    def test_l3b_fixture_refusals_403_and_405_are_checked_the_same_way(self):
        for code, method in ((403, "POST"), (405, "DELETE")):
            for body in ("", "{}", "forbidden"):
                with self.subTest(code=code, body=body):
                    state = {"n": 0, "at": None}

                    def hook(
                        engine,
                        m,
                        path,
                        got,
                        text,
                        headers,
                        state=state,
                        code=code,
                        method=method,
                        body=body,
                    ):
                        state["n"] += 1
                        if (
                            m == method
                            and got in (403, code)
                            and state["at"] is None
                            and (got == code or m == "DELETE" and code == 405)
                        ):
                            state["at"] = state["n"]
                            return code, body, headers

                    engine = FakeEngine(hook=hook)
                    result = probe.run(engine.call, "monitor-token", mode="fixture")
                    self.assertIsNotNone(state["at"])
                    self.assertFalse(result.ok)
                    self.assertEqual(len(engine.requests) - state["at"], 0)

    def test_l3b_valid_refusals_are_preserved_including_the_real_405_for_delete(self):
        def delete_405(engine, method, path, code, text, headers):
            if method == "DELETE":
                return 405, '{"detail":"Method Not Allowed"}', headers

        engine = FakeEngine(hook=delete_405)
        result = probe.run(engine.call, "monitor-token", mode="fixture")
        self.assertEqual(result.failures, [])
        self.assertEqual(set(probe.MODES["fixture"]) - result.executed, set())
        _, live = self.run_probe(via="live")
        self.assertEqual(live.failures, [])

    def test_l3b_other_unexpected_codes_still_behave_as_before(self):
        # a plain code mismatch is recorded, and 5xx / redirects / no answer still stop the run at once
        for code in (500, 502, 302, 0):
            with self.subTest(code=code):
                after, result = self.after_fault(
                    self.refusal_fault(401, "", None)
                    if False
                    else (
                        lambda e, m, p, c, t, h, st, code=code: (
                            (code, "", {}) if c == 401 else None
                        )
                    ),
                    mode="run",
                )
                self.assertFalse(result.ok)
                self.assertEqual(after, 0)

    # ---- Phase 3A.1.8: L-3b closed for every status/body combination, not just the reviewed examples

    DOC = {
        401: '{"detail":"Authentication required"}',
        403: '{"detail":"Management permission required"}',
        404: '{"detail":"Channel not found"}',
        405: '{"detail":"Method Not Allowed"}',
        422: '{"detail":"Invalid request configuration"}',
    }
    BODIES = {
        "empty": "", "unreadable": "\ufffd\x00\ufffd", "broken JSON": "{", "list": "[]", "number": "0", "null": "null",
        "string": '"refused"', "empty object": "{}", "other detail": '{"detail":"other"}', "detail number": '{"detail":0}',
        "extra key": '{"detail":"%s","x":1}', "wrong key": '{"message":"%s"}',
    }  # fmt: skip

    def drive(self, mode, hook):
        """One run in `mode` ("live", "fixture", "poll") with an answer rewriter; returns (engine, result)."""
        engine = FakeEngine(hook=hook)
        if mode == "poll":
            clock = [0.0]
            engine.o["now"] = lambda: clock[0]
            result = probe.poll(
                engine.call, "monitor-token", 10.0, 5.0, now=lambda: clock[0],
                sleep=lambda n: clock.__setitem__(0, clock[0] + n),
            )  # fmt: skip
        else:
            result = probe.run(engine.call, "monitor-token", mode=mode)
        return engine, result

    def trace(self, mode):
        seen = []

        def hook(engine, method, path, code, text, headers):
            seen.append((method, path, code, text))

        engine, result = self.drive(mode, hook)
        self.assertTrue(result.ok, result.failures)
        return seen

    def inject(self, mode, index, code, body):
        count = {"n": 0}

        def hook(engine, method, path, got, text, headers):
            count["n"] += 1
            if count["n"] == index + 1:
                return code, body, headers

        engine, result = self.drive(mode, hook)
        self.assertGreater(
            len(engine.requests), index, "the request to replace was never made"
        )
        return len(engine.requests) - (index + 1), result

    def test_l3b_matrix_every_negative_probe_fails_closed_for_every_status_and_body(
        self,
    ):
        for mode in ("live", "fixture"):
            clean = self.trace(mode)
            negatives = [(i, c) for i, (_, _, c, _) in enumerate(clean) if c != 200]
            self.assertGreaterEqual(len(negatives), 7)
            firsts = {}
            for i, c in negatives:
                firsts.setdefault(c, i)
            for index, expected in negatives:
                full = (
                    index == firsts[expected]
                )  # the full grid for one probe per expected code
                for got in (401, 403, 404, 405, 422, 200, 500, 302, 0):
                    for name, body in self.BODIES.items() if full else [("empty", "")]:
                        for documented in (False, True):
                            if not documented and not full and got != expected:
                                continue
                            text = (
                                self.DOC.get(got, "")
                                if documented
                                else body.replace("%s", self.DOC.get(got, "x{}")[11:-2])
                            )
                            accepted = (
                                (403, 405)
                                if clean[index][0] == "DELETE"
                                else (expected,)
                            )
                            if documented and got in accepted:
                                continue  # the one valid answer: covered by the positive test below
                            with self.subTest(
                                mode=mode,
                                probe=index,
                                expected=expected,
                                got=got,
                                body=name,
                                documented=documented,
                            ):
                                after, result = self.inject(mode, index, got, text)
                                self.assertFalse(result.ok)
                                self.assertEqual(
                                    after,
                                    0,
                                    "a request followed an invalid or unexpected answer",
                                )
                                self.assertNotIn("telemetry", result.examples)
                                self.assertNotIn("status", result.examples)

    def test_l3b_matrix_the_valid_expected_refusals_still_pass(self):
        for mode in ("live", "fixture"):
            clean = self.trace(mode)
            self.assertTrue(
                all(c in (200, 401, 403, 404, 405, 422) for _, _, c, _ in clean)
            )
            for _, _, c, text in clean:
                if c != 200:
                    self.assertEqual(
                        text.replace(" ", ""), self.DOC[c].replace(" ", "")
                    )

    def test_l3b_matrix_the_monitoring_stops_on_every_status_and_body_of_every_read(
        self,
    ):
        clean = self.trace("poll")
        for index in range(len(clean)):
            for got, name, body in [
                (c, "documented", self.DOC.get(c, ""))
                for c in (401, 403, 404, 405, 422, 500, 302, 0)
            ] + [(200, n, b) for n, b in self.BODIES.items()]:
                with self.subTest(read=index, got=got, body=name):
                    after, result = self.inject(
                        "poll", index, got, body.replace("%s", "x")
                    )
                    self.assertFalse(result.ok)
                    self.assertFalse(result.final_verified)
                    self.assertEqual(after, 0)

    def test_l3b_minimal_reproduction_of_the_review_three_requests_in_total(self):
        for body in ("", "\xff", "{}"):
            seen = []
            engine = FakeEngine()

            def call(method, path, token, payload=None, body=body):
                code, raw, headers = engine.call(method, path, token, payload)
                seen.append(path)
                if len(seen) == 3:
                    assert code == 401
                    return 403, body, headers
                return code, raw, headers

            result = probe.run(call, "monitor-token")
            self.assertFalse(result.ok)
            self.assertEqual(len(seen), 3)

    # ---- Phase 3A.1.10: a failed execution closes the session for good, without the test closing it

    def assertSessionClosedForGood(self, engine, result):
        """The result's own session is closed, and an explicit extra GET never reaches the transport."""
        self.assertFalse(result.ok)
        self.assertTrue(
            result.session.closed, "the failed execution left its session open"
        )
        before = len(engine.requests)
        for path in ("/health/live", "/health/ready", API):
            with self.assertRaises(probe.Halt):
                result.session.request("GET", path, None)
            with self.assertRaises(probe.Halt):
                result.session.read(path, "monitor-token")
        self.assertEqual(
            len(engine.requests),
            before,
            "a request reached the transport after the failure",
        )

    def test_l3c_every_failed_execution_leaves_a_closed_session_in_run_and_poll(self):
        for mode in ("live", "fixture", "poll"):
            clean = self.trace(mode)
            for index in range(len(clean)):
                for got, body in [(200, b) for b in self.BODIES.values()] + [
                    (c, self.DOC.get(c, ""))
                    for c in (401, 403, 404, 405, 422, 500, 302, 0)
                ]:
                    count = {"n": 0}

                    def hook(
                        engine,
                        method,
                        path,
                        code,
                        text,
                        headers,
                        count=count,
                        index=index,
                        got=got,
                        body=body,
                    ):
                        count["n"] += 1
                        if count["n"] == index + 1:
                            return got, body.replace("%s", "x"), headers

                    engine, result = self.drive(mode, hook)
                    if result.ok:
                        continue  # a replacement that equals the valid answer; nothing to close
                    with self.subTest(mode=mode, read=index, got=got, body=body[:20]):
                        self.assertSessionClosedForGood(engine, result)

    def test_l3c_the_named_failures_of_the_review_close_the_session(self):
        def empty(path_end):
            def fault(engine, method, path, code, text, headers, state):
                if path == path_end and code == 200:
                    return 200, "", headers

            return fault

        def etag(engine, method, path, code, text, headers, state):
            tail = path[len(API) + 1 :]
            if path.startswith(API + "/") and "/" not in tail and code == 200:
                state["etag_reads"] = state.get("etag_reads", 0) + 1
                if state["etag_reads"] == 2:
                    return 200, text, {**headers, "ETag": '"999"'}

        cases = {
            "empty live": empty("/health/live"),
            "empty ready": empty("/health/ready"),
            "wrong ETag": etag,
            "invalid telemetry": self.telemetry_fault(lambda t: {**t, "available": 0}),
            "503": lambda e, m, p, c, t, h, st: (
                (503, "", {}) if p.endswith("/status") else None
            ),
            "transport error": lambda e, m, p, c, t, h, st: (
                (0, "", {}) if p.endswith("/status") else None
            ),
            "no JSON": lambda e, m, p, c, t, h, st: (
                (200, "{", h) if p.endswith("/status") else None
            ),
        }
        for name, fault in cases.items():
            for mode in ("run", "poll"):
                with self.subTest(fault=name, mode=mode):
                    state = {"n": 0, "fault_at": None}
                    holder = {}

                    def hook(engine, method, path, code, text, headers):
                        holder["engine"] = engine
                        state["n"] += 1
                        answer = fault(engine, method, path, code, text, headers, state)
                        if answer is not None and state["fault_at"] is None:
                            state["fault_at"] = state["n"]
                            return answer

                    engine, result = self.drive(
                        "live" if mode == "run" else "poll", hook
                    )
                    self.assertIsNotNone(state["fault_at"])
                    self.assertEqual(len(engine.requests) - state["fault_at"], 0)
                    self.assertSessionClosedForGood(engine, result)

    def test_l3c_a_transport_that_raises_or_refuses_closes_the_session_and_a_valid_run_keeps_working(
        self,
    ):
        for exc in (RuntimeError("boom"), probe.TransportRefused("no")):

            def call(*a, exc=exc):
                raise exc

            for runner in (
                lambda c: probe.run(c, "monitor-token"),
                lambda c: probe.poll(
                    c, "monitor-token", 10.0, 5.0, now=lambda: 0.0, sleep=lambda n: None
                ),
            ):
                result = runner(call)
                self.assertFalse(result.ok)
                self.assertTrue(result.session.closed)
        engine, result = self.run_probe(via="fixture")
        self.assertEqual(result.failures, [])
        self.assertTrue(
            result.ok
        )  # valid negative answers keep the run going to the end

    def test_l3_a_session_that_is_closed_sends_nothing_even_if_asked(self):
        seen = []
        session = probe.Session(lambda *a: seen.append(a) or (200, "{}", {}))
        session.close()
        with self.assertRaises(probe.Halt):
            session.request("GET", "/health/live", None)
        self.assertEqual(seen, [])

    def test_l3_an_invalid_status_is_never_published(self):
        def marker(status, now):
            status["process_health"] = "SYNTHETIC_REVIEW_MARKER"
            return status

        result = probe.run(
            FakeEngine(status_mutator=marker).call, "monitor-token", mode="fixture"
        )
        self.assertFalse(result.ok)
        self.assertNotIn(
            "SYNTHETIC_REVIEW_MARKER",
            json.dumps([result.summary, result.examples, result.rows]),
        )
        self.assertNotIn("status", result.summary)
        self.assertEqual(result.examples, {})

    # ---- L-2: the single run proves the end as strictly as the monitoring ----

    def test_l2_a_changed_final_etag_with_an_identical_body_fails_the_single_run(self):
        engine = FakeEngine(
            etag_from_get=2
        )  # initial detail read right, the final one wrong
        result = probe.run(engine.call, "monitor-token", mode="live")
        self.assertFalse(result.ok)
        self.assertIn("ETag", " ".join(result.failures))
        self.assertEqual(result.summary.get("stable_after"), None)

    def test_l2_a_changed_final_etag_fails_the_monitoring_too(self):
        _, result = self.poll_engine(duration=60.0, etag_from_get=5)
        self.assertFalse(result.ok)
        self.assertFalse(result.final_verified)

    def test_l2_duplicate_ids_and_duplicate_slots_are_refused_in_every_list(self):
        def duplicate(field):
            def hook(engine, method, path, code, text, headers):
                if path == API and code == 200:
                    engine.lists = getattr(engine, "lists", 0) + 1
                    if engine.lists >= engine.o["from_list"]:
                        channels = json.loads(text)
                        channels[1][field] = channels[0][field]
                        return code, json.dumps(channels), headers

            return hook

        for field in ("id", "slot"):
            with self.subTest(field=field, where="first list of the run"):
                result = probe.run(
                    FakeEngine(hook=duplicate(field), from_list=1).call,
                    "monitor-token",
                    mode="live",
                )
                self.assertFalse(result.ok)
            with self.subTest(field=field, where="the final list of the run"):
                result = probe.run(
                    FakeEngine(hook=duplicate(field), from_list=2).call,
                    "monitor-token",
                    mode="live",
                )
                self.assertFalse(result.ok)
                self.assertIn("duplicate", " ".join(result.failures))
            with self.subTest(field=field, where="a later list of the monitoring"):
                _, result = self.poll_engine(
                    duration=120.0, hook=duplicate(field), from_list=2
                )
                self.assertFalse(result.ok)
                self.assertIn("duplicate", " ".join(result.failures))

    def test_l2_without_the_final_proof_the_single_run_is_not_a_pass(self):
        def no_final(engine, method, path, code, text, headers):
            engine.lists = getattr(engine, "lists", 0) + (path == API and code == 200)
            if path == API and code == 200 and engine.lists == 2:
                return 503, "", {}

        result = probe.run(FakeEngine(hook=no_final).call, "monitor-token", mode="live")
        self.assertFalse(result.ok)
        self.assertIn("stable/unchanged channels", " ".join(result.failures))

    def test_l2_the_single_run_final_proof_checks_every_final_status(self):
        def bad_final(engine, method, path, code, text, headers):
            # the final reads (the second list and the second detail read) carry an invalid status
            if code != 200:
                return None
            if path == API:
                engine.lists = getattr(engine, "lists", 0) + 1
                if engine.lists >= 2:
                    channels = json.loads(text)
                    channels[0]["status"]["reliable"] = "yes"
                    return code, json.dumps(channels), headers
            if path == f"{API}/{UID}":
                engine.details = getattr(engine, "details", 0) + 1
                if engine.details >= 2:
                    channel = json.loads(text)
                    channel["status"]["reliable"] = "yes"
                    return code, json.dumps(channel), headers

        result = probe.run(
            FakeEngine(hook=bad_final).call, "monitor-token", mode="live"
        )
        self.assertFalse(result.ok)
        self.assertIn("status is not valid", " ".join(result.failures))

    def test_l2_an_invalid_embedded_status_in_a_later_proof_stops_the_monitoring(self):
        def bad(engine, method, path, code, text, headers):
            if code == 200 and path == f"{API}/{UID}" and engine.o["now"]() >= 60.0:
                channel = json.loads(text)
                channel["status"]["confirmed_at"] = "2026-02-30T27:01:00Z"
                return code, json.dumps(channel), headers

        _, result = self.poll_engine(duration=300.0, hook=bad)
        self.assertFalse(result.ok)
        self.assertLess(result.polls, 20)

    # ---- L-1: the real transport accepts exactly the agreed endpoint ----

    def test_l1_the_real_transport_accepts_only_the_agreed_endpoint(self):
        probe.http_call("http://127.0.0.1:18181")
        probe.http_call("http://127.0.0.1:18181/")
        for base in (
            "http://127.0.0.1:18282", "http://127.0.0.2:18181", "http://localhost:18181", "http://[::1]:18181",
            "http://127.0.0.1", "http://127.0.0.1:80", "https://127.0.0.1:18181", "http://10.0.0.5:18181",
            "http://127.0.0.1:18181/x", "http://u:p@127.0.0.1:18181", "http://127.0.0.1:18181?a=1", "",
        ):  # fmt: skip
            with self.subTest(base=base), self.assertRaises(probe.TransportRefused):
                probe.http_call(base)

    def test_l1_a_fixture_transport_needs_the_declared_isolated_environment(self):
        with (
            unittest_env(**{probe.FIXTURE_ENV: "production"}),
            self.assertRaises(probe.TransportRefused),
        ):
            probe.fixture_call("http://127.0.0.1:18282")
        os.environ.pop(probe.FIXTURE_ENV)
        try:
            with self.assertRaises(probe.TransportRefused):
                probe.fixture_call("http://127.0.0.1:18282")
        finally:
            os.environ[probe.FIXTURE_ENV] = probe.FIXTURE_ENV_VALUE
        probe.fixture_call("http://127.0.0.1:18282")
        with self.assertRaises(probe.TransportRefused):
            probe.fixture_call("http://example.com")

    def test_l1_the_command_line_cannot_reach_the_fixture_transport_or_another_endpoint(
        self,
    ):
        import contextlib
        import io
        import sys
        import tempfile

        for base in ("http://127.0.0.1:18282", "http://localhost:18181"):
            with tempfile.TemporaryDirectory() as temp:
                token = Path(temp, "t")
                token.write_text("t\n")
                out = io.StringIO()
                old = sys.argv
                sys.argv = [
                    "p",
                    "--base",
                    base,
                    "--monitor-token-file",
                    str(token),
                    "--out",
                    temp,
                ]
                try:
                    with (
                        contextlib.redirect_stdout(out),
                        self.assertRaises(SystemExit) as stop,
                    ):
                        probe.main()
                finally:
                    sys.argv = old
                self.assertEqual(stop.exception.code, 2)
                self.assertIn("REFUSED", out.getvalue())
        self.assertFalse(
            hasattr(probe, "main")
            and "fixture_call" in open(probe.__file__).read().split("def main")[1]
        )

    # ---- monitoring: execution is one result, the proposed criteria another ----

    def campaign(self, bad=None, ok_fixed=None):
        """The independent review's virtual 20 minutes: 241 readings, 22 proofs, with chosen unreliable readings."""
        clock = [0.0]

        def hook(engine, method, path, code, text, headers):
            if (
                path.endswith("/status")
                and bad is not None
                and int(clock[0] // 5) in bad
            ):
                value = json.loads(text)
                value.update(
                    reliable=False,
                    applied_revision=None,
                    exit_confirmed=False,
                    observed_state="unknown",
                    process_health="unknown",
                )
                return code, json.dumps(value), headers

        def force_reliable(
            status, now
        ):  # every reading is reliable unless the hook says otherwise
            return {**status, "reliable": True, "observed_state": "listening", "process_health": "healthy",
                    "exit_confirmed": False, "age_seconds": 3.0, "applied_revision": 1}  # fmt: skip

        engine = FakeEngine(
            hook=hook, now=lambda: clock[0], status_mutator=force_reliable
        )
        return probe.poll(
            engine.call, "monitor-token", 1200.0, 5.0, channel_id=UID, now=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )  # fmt: skip

    def test_the_four_independent_scenarios_separate_execution_from_the_proposal(self):
        scenarios = {
            "author (50 % OK, 12 in a row)": (None, False, 50.2075),
            "positive boundary (95.02 %)": (set(range(10, 121, 10)), True, 95.0207),
            "below 95 % (94.61 %)": (set(range(10, 131, 10)), False, 94.6058),
            "three in a row (98.76 %)": ({3, 4, 5}, False, 98.7552),
        }  # fmt: skip
        results = {}
        for name, (bad, meets, percent) in scenarios.items():
            with self.subTest(scenario=name):
                if name.startswith("author"):
                    result = self.author_campaign()
                else:
                    result = self.campaign(bad=bad)
                self.assertTrue(
                    result.ok, result.failures
                )  # technically executed in all four
                self.assertTrue(result.final_verified)
                self.assertEqual(result.polls, 241)
                self.assertEqual(result.verifications, 22)
                accepted = result.acceptance()
                self.assertTrue(accepted["evaluated"])
                self.assertEqual(accepted["meets_proposal"], meets)
                self.assertAlmostEqual(accepted["ok_percent"], percent, places=3)
                self.assertIn("PROPOSED", accepted["status"])
                self.assertEqual(result.summary()["execution"]["ok"], True)
                results[name] = (
                    result.verdicts,
                    result.longest_non_ok,
                    accepted["meets_proposal"],
                )
        out = os.environ.get("KLIPER_LAB0A_OUT")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, "campaign-scenarios.json").write_text(
                json.dumps(results, indent=2) + "\n"
            )

    def author_campaign(self):
        clock = [0.0]
        engine = FakeEngine(now=lambda: clock[0])
        return probe.poll(
            engine.call, "monitor-token", 1200.0, 5.0, channel_id=UID, now=lambda: clock[0],
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
        )  # fmt: skip

    def test_a_failed_execution_is_never_evaluated_against_the_proposal(self):
        _, result = self.poll_engine(down_at=300.0)
        accepted = result.acceptance()
        self.assertFalse(accepted["evaluated"])
        self.assertIsNone(accepted["meets_proposal"])

    def test_the_boundaries_of_the_proposed_criteria_are_exact(self):
        result = probe.Poll()
        result.ok, result.polls = True, 241
        result.verdicts = {"OK": 229, "STALE": 0, "UNKNOWN": 12}  # 95.02 %
        result.longest_non_ok = 2
        self.assertTrue(result.acceptance()["meets_proposal"])
        result.longest_non_ok = 3
        self.assertFalse(result.acceptance()["meets_proposal"])
        result.longest_non_ok = 2
        result.verdicts = {"OK": 228, "STALE": 0, "UNKNOWN": 13}  # 94.61 %
        self.assertFalse(result.acceptance()["meets_proposal"])
        result.polls, result.verdicts = (
            100,
            {"OK": 95, "STALE": 0, "UNKNOWN": 5},
        )  # exactly 95 %
        self.assertTrue(result.acceptance()["meets_ok_percent"])
        result.verdicts = {"OK": 94, "STALE": 1, "UNKNOWN": 5}
        self.assertFalse(result.acceptance()["meets_ok_percent"])

    def test_stale_counts_a_reliable_status_outside_the_fresh_window_but_never_an_invalid_one(
        self,
    ):
        reliable = {
            **FakeEngine().status(), "reliable": True, "observed_state": "listening", "process_health": "healthy",
            "exit_confirmed": False, "applied_revision": 1, "age_seconds": 15.0,
        }  # fmt: skip
        for age, verdict in (
            (0, "OK"),
            (15.0, "OK"),
            (15.001, "STALE"),
            (40.0, "STALE"),
            (None, "STALE"),
        ):
            with self.subTest(age=age):
                status = {**reliable, "age_seconds": age}
                self.assertEqual(probe.validate_status(status), [])
                self.assertEqual(probe.classify(status)[0], verdict)
        for age in (-1, float("nan"), float("inf"), "3", True):
            with self.subTest(invalid_age=age):
                self.assertNotEqual(
                    probe.validate_status({**reliable, "age_seconds": age}), []
                )
        self.assertEqual(
            probe.classify({**reliable, "quarantined": True})[0], "UNKNOWN"
        )
        self.assertEqual(probe.classify({**reliable, "reliable": False})[0], "UNKNOWN")

    def test_the_cli_reports_execution_and_the_unconfirmed_proposal_separately(self):
        import contextlib
        import io
        import sys
        import tempfile

        engine = FakeEngine(now=lambda: 0.0)
        with tempfile.TemporaryDirectory() as temp:
            token = Path(temp, "t")
            token.write_text("monitor-token\n")
            out = Path(temp, "out")
            original = probe.http_call
            probe.http_call = lambda base: engine.call
            try:
                buffer = io.StringIO()
                old = sys.argv
                sys.argv = [
                    "p",
                    "--monitor-token-file",
                    str(token),
                    "--out",
                    str(out),
                    "--poll-seconds",
                    "10",
                    "--interval",
                    "5",
                ]
                try:
                    with (
                        contextlib.redirect_stdout(buffer),
                        self.assertRaises(SystemExit) as stop,
                    ):
                        probe.main()
                finally:
                    sys.argv = old
            finally:
                probe.http_call = original
            self.assertEqual(stop.exception.code, 0)
            text = buffer.getvalue()
            self.assertIn("EXECUTION PASS", text)
            self.assertIn("unconfirmed", text)
            summary = json.loads(Path(out, "poll-summary.json").read_text())
            self.assertIn("execution", summary)
            self.assertIn("PROPOSED", summary["acceptance"]["status"])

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
