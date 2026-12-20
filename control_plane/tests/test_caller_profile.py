"""Caller lab profile of slot 01: backend validation, Authority SQL and the one-attempt bound.

Real SQL roles and wire protocol, fake system manager only. Never use the host bus.
The Listener profile is covered unchanged by test_systemd. Here it is only checked that adding
the Caller profile did not widen or change it.
"""

import json
from pathlib import Path
import tempfile
import unittest
from uuid import UUID, uuid4

import psycopg
from test_api import DatabaseFixture
import test_systemd as ts
from control_plane.manifest import Records
from control_plane.slot_authority import Authority, Ledger
from control_plane.systemd_backend import SystemdBackend
from control_plane.unit_broker import Broker
from control_plane.lab_service import answer, result_of

LISTENER = Path("lab/review/gateway-01.json")
CALLER = Path("lab/review/caller/gateway-01-caller.json")
PROFILE = dict(
    enabled=True,
    mode="caller",
    bind_host="127.0.0.1",
    bind_port=12020,
    remote_host="127.0.0.1",
    remote_port=12021,
    allowed_cidrs=[],
)


class CallerTests(DatabaseFixture):
    # Reuse the harness of the Listener tests without inheriting their whole suite.
    register = ts.SlotTests.register
    op = ts.SlotTests.op
    status = ts.SlotTests.status

    def build(self, caller_template=CALLER, **changes):
        super().setUp()
        self.published = []
        self.ch = UUID(self.create(**(PROFILE | changes)).json()["id"])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("a", "b"):
            (self.root / folder).mkdir(mode=0o700)
        db = psycopg.connect(self.kl_authority.dsn)
        self.addCleanup(db.close)
        self.ledger = Ledger(db)
        self.system = ts.Manager()
        self.authority = Authority(self.ledger, self.system, Records(self.root / "a"))
        self.broker = Broker(
            self.system, self.authority.check, Records(self.root / "b")
        )
        self.backend = SystemdBackend(
            lambda packet: result_of(answer(self.broker.handle, packet, "d")),
            self.published.append,
            LISTENER,
            caller_template,
        )
        self.register()

    def row(self, **cfg):
        base = dict(
            PROFILE,
            name="C",
            stream_id_policy="disabled",
            expected_stream_id=None,
            outgoing_stream_id=None,
            latency_ms=120,
        )
        return dict(config=base | cfg, secret=None, revision=1)

    def test_caller_starts_once_with_the_reviewed_config(self):
        self.build()
        op = self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")
        (config,) = self.published
        template = json.loads(CALLER.read_text())
        self.assertEqual(config["mode"], "caller")
        self.assertEqual(config["reconnect_policy"]["max_attempts"], 1)
        self.assertEqual(
            (config["bind_host"], config["bind_port"]), ("127.0.0.1", 12020)
        )
        self.assertEqual(
            (config["remote_host"], config["remote_port"]), ("127.0.0.1", 12021)
        )
        self.assertEqual(config["allowed_cidrs"], [])
        self.assertEqual(
            {
                k: v
                for k, v in config.items()
                if k not in ("channel_id", "configuration_revision")
            },
            {
                k: v
                for k, v in template.items()
                if k not in ("channel_id", "configuration_revision")
            },
        )
        # A second poll must neither start nor republish: one Start, one config, one attempt.
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(len(self.published), 1)
        self.op("stop")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertEqual(self.status()["process_health"], "inactive")
        self.assertIsNotNone(op)

    def test_authority_state_is_eligible_for_the_reviewed_caller(self):
        self.build()
        self.op("start")
        self.worker.poll()
        self.assertTrue(self.ledger.state(self.ch)["eligible"])

    def refused_by_sql(self, **changes):
        """Bypass the backend check: SQL eligibility alone must refuse the Start."""
        self.build(**changes)
        self.backend._validate_caller = lambda row, cfg: setattr(
            self.backend,
            "config",
            json.loads(CALLER.read_text())
            | dict(configuration_revision=row["revision"], latency_ms=120),
        )
        self.op("start")
        self.worker.poll()
        # As for the Listener, the file is published before the Authority answers, but no unit starts.
        self.assertEqual(self.system.calls, [])
        self.assertNotEqual(self.status()["observed_state"], "listening")

    def test_sql_refuses_other_remote_port(self):
        self.refused_by_sql(remote_port=12022)

    def test_sql_refuses_remote_port_equal_to_local(self):
        self.refused_by_sql(remote_port=12020)

    def test_sql_refuses_other_bind_port(self):
        self.refused_by_sql(bind_port=12021)

    def test_sql_refuses_other_remote_host(self):
        self.refused_by_sql(remote_host="127.0.0.2")

    def test_backend_rejects_every_other_caller_snapshot(self):
        backend = SystemdBackend(None, None, LISTENER, CALLER)
        backend.validate(self.row())
        for changes in (
            dict(remote_port=12022),
            dict(remote_port=12020),
            dict(remote_host="127.0.0.2"),
            dict(remote_host="peer"),
            dict(bind_port=12021),
            dict(bind_host="0.0.0.0"),
            dict(allowed_cidrs=["127.0.0.1/32"]),
            dict(stream_id_policy="optional"),
            dict(outgoing_stream_id="x"),
            dict(expected_stream_id="x"),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                SystemdBackend(None, None, LISTENER, CALLER).validate(
                    self.row(**changes)
                )
        with self.assertRaises(ValueError):
            SystemdBackend(None, None, LISTENER, CALLER).validate(
                self.row() | dict(secret=b"x")
            )

    def test_repo_template_is_the_pinned_profile(self):
        from control_plane.systemd_backend import CALLER_PROFILE, CALLER_VARIABLE, same

        template = json.loads(CALLER.read_text())
        self.assertEqual(set(template), set(CALLER_PROFILE) | CALLER_VARIABLE)
        self.assertTrue(
            same(
                {k: v for k, v in template.items() if k not in CALLER_VARIABLE},
                CALLER_PROFILE,
            )
        )

    def test_template_refuses_every_single_unapproved_change(self):
        """B-1: one changed, added or removed field of the installed template is always refused."""
        template = json.loads(CALLER.read_text())

        def paths(node, prefix=()):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield prefix + (key,)
                    yield from paths(value, prefix + (key,))

        def change(value):
            if isinstance(value, bool):
                return not value
            if isinstance(value, int):
                return value + 1
            if isinstance(value, str):
                return value + "x"
            if value is None:
                return "TEST"
            return {"x": 1} if not isinstance(value, dict) else value | {"x": 1}

        cases = {}
        for path in paths(template):
            if path in {("channel_id",), ("configuration_revision",), ("latency_ms",)}:
                continue  # supplied by the snapshot and replaced at start
            cases["change " + ".".join(path)] = (path, "change")
            cases["remove " + ".".join(path)] = (path, "remove")
        cases["extra top-level key"] = (("surprise",), "add")
        cases["extra nested key"] = (("media_sink", "surprise"), "add")
        cases["outgoing_stream_id TEST"] = (("outgoing_stream_id",), "set:TEST")
        cases["expected_stream_id TEST"] = (("expected_stream_id",), "set:TEST")
        cases["secret file"] = (("passphrase_file",), "set:/config/secret")
        cases["max_attempts true"] = (("reconnect_policy", "max_attempts"), "set:True")
        cases["max_attempts float"] = (("reconnect_policy", "max_attempts"), "set:1.0")
        cases["file sink on"] = (("file_sink_enabled",), "set:True")
        cases["media sink off"] = (("media_sink", "enabled"), "set:False")
        with tempfile.TemporaryDirectory() as tmp:
            for label, (path, how) in cases.items():
                with self.subTest(label):
                    changed = json.loads(json.dumps(template))
                    node = changed
                    for key in path[:-1]:
                        node = node[key]
                    if how == "change":
                        node[path[-1]] = change(node[path[-1]])
                    elif how == "remove":
                        del node[path[-1]]
                    elif how == "add":
                        node[path[-1]] = 1
                    else:
                        raw = how.split(":", 1)[1]
                        node[path[-1]] = {"True": True, "False": False, "1.0": 1.0}.get(
                            raw, raw
                        )
                    file = Path(tmp) / "t.json"
                    file.write_text(json.dumps(changed))
                    with self.assertRaises(ValueError):
                        SystemdBackend(None, None, LISTENER, file).validate(self.row())

    def test_snapshot_stream_ids_and_secret_are_refused_with_a_valid_template(self):
        for changes in (
            dict(outgoing_stream_id="TEST"),
            dict(expected_stream_id="TEST"),
            dict(stream_id_policy="required"),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                SystemdBackend(None, None, LISTENER, CALLER).validate(
                    self.row(**changes)
                )

    def test_listener_profile_is_unchanged(self):
        row = self.row(
            mode="listener",
            remote_host=None,
            remote_port=None,
            allowed_cidrs=["127.0.0.1/32"],
        )
        backend = SystemdBackend(None, None, LISTENER, Path("/nonexistent/caller.json"))
        backend.validate(row)
        self.assertEqual(backend.config["mode"], "listener")
        self.assertNotIn("max_attempts", backend.config["reconnect_policy"])
        for changes in (
            dict(allowed_cidrs=[]),
            dict(allowed_cidrs=["127.0.0.0/8"]),
            dict(bind_port=12021),
        ):
            bad = row["config"] | changes
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                SystemdBackend(None, None, LISTENER, CALLER).validate(
                    dict(row, config=bad)
                )

    def test_missing_caller_template_fails_closed(self):
        with self.assertRaises(FileNotFoundError):
            SystemdBackend(
                None, None, LISTENER, Path("/nonexistent/caller.json")
            ).validate(self.row())

    def test_start_requires_matching_mode(self):
        backend = SystemdBackend(None, None, LISTENER, CALLER)
        backend.validate(self.row())
        from control_plane.process_backend import Target

        target = Target(1, uuid4(), 1, uuid4(), 1, "boot")
        with self.assertRaises(Exception):
            backend.start(target, 12020, "listener")
        with self.assertRaises(Exception):
            backend.start(target, 12021, "caller")


if __name__ == "__main__":
    unittest.main()
