"""LAB-0A: the six read-only GET endpoints, the monitor identity and the negative probes, run against the
real application and a real PostgreSQL. No Gateway, no Start, no media source."""

import importlib.util
import json
import os
from pathlib import Path

from test_api import API, DatabaseFixture, MONITOR, auth

PROBE = (
    Path(__file__).resolve().parents[2]
    / "docs/integration/clipper-lab0/probe/clipper_lab0a_probe.py"
)
spec = importlib.util.spec_from_file_location("clipper_lab0a_probe", PROBE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class Lab0A(DatabaseFixture):
    def call(self, method, path, token, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self.client.request(method, path, headers=headers, json=body)
        return response.status_code, response.text

    def seed(self):
        for slot in (1, 2):
            self.assertEqual(self.create(slot, enabled=False).status_code, 201)

    def test_matrix_passes_and_nothing_changes(self):
        self.seed()
        rows, examples = probe.run(self.call, MONITOR)
        failed = [r for r in rows if not r["ok"]]
        self.assertEqual(failed, [])
        self.assertEqual(len(rows), 36)
        out = os.environ.get("KLIPER_LAB0A_OUT")
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, "matrix.json").write_text(json.dumps(rows, indent=2) + "\n")
            for name, text in examples.items():
                Path(out, f"{name}.json").write_text(probe.redact(text) + "\n")

    def test_stopped_slot_without_observation_is_unknown_never_ok(self):
        self.seed()
        channels = json.loads(self.call("GET", API, MONITOR)[1])
        slot1 = next(c for c in channels if c["slot"] == 1)
        status = json.loads(self.call("GET", f"{API}/{slot1['id']}/status", MONITOR)[1])
        self.assertFalse(status["reliable"])
        self.assertEqual(status["observed_state"], "unknown")
        self.assertEqual(probe.classify(status)[0], "UNKNOWN")

    def test_classification_rules(self):
        ok = {"reliable": True, "quarantined": False, "age_seconds": 3.0}
        self.assertEqual(probe.classify(ok)[0], "OK")
        self.assertEqual(probe.classify({**ok, "age_seconds": 15.5})[0], "STALE")
        self.assertEqual(probe.classify({**ok, "age_seconds": None})[0], "STALE")
        self.assertEqual(probe.classify({**ok, "quarantined": True})[0], "UNKNOWN")
        self.assertEqual(probe.classify({**ok, "reliable": False})[0], "UNKNOWN")

    def test_secrets_are_never_in_a_monitor_response(self):
        self.seed()
        rows, examples = probe.run(self.call, MONITOR)
        text = "\n".join(examples.values())
        for forbidden in ('passphrase":', "tokens.json", "postgresql://", "Bearer "):
            self.assertNotIn(forbidden, text)
        self.assertIn("passphrase_configured", text)

    def test_ready_is_503_when_the_database_is_unreachable(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from psycopg.conninfo import make_conninfo
        from control_plane.app import create_app

        broken = replace(self.settings, dsn=make_conninfo(self.settings.dsn, port=9))
        with TestClient(create_app(broken), raise_server_exceptions=False) as client:
            self.assertEqual(client.get("/health/live").status_code, 200)
            self.assertEqual(client.get("/health/ready").status_code, 503)
            self.assertEqual(client.get(API, headers=auth(MONITOR)).status_code, 503)
