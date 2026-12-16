"""Lab lifecycle adapter. Isolated PostgreSQL and the simulated backend only."""

from dataclasses import replace
from itertools import product
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_api import API, DatabaseFixture, MONITOR, auth
from control_plane.app import create_app
from control_plane.lab_gate import LabGate
from control_plane.simulation import SimulatedBackend
from control_plane.worker import Worker

OPERATIONS = "/api/v1/operations"
ALLOW = (lambda: True,) * 3


class LabApiTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.ch = UUID(
            self.create(enabled=True, allowed_cidrs=["127.0.0.1/32"]).json()["id"]
        )
        self.lab_settings = replace(self.settings, lab_lifecycle=True)

    def lab(self, probes=ALLOW, requested=True):
        settings = replace(self.settings, lab_lifecycle=requested)
        client = TestClient(create_app(settings, LabGate(requested, probes)))
        self.addCleanup(client.close)
        return client

    def headers(self, key=None, revision=1, token=None):
        result = auth(token) if token else auth()
        if key is not False:
            result["Idempotency-Key"] = str(key or uuid4())
        if revision is not None:
            result["If-Match"] = f'"{revision}"'
        return result

    def post(self, client, verb, channel=None, **kw):
        return client.post(
            f"{API}/{channel or self.ch}/{verb}", headers=self.headers(**kw)
        )

    def test_default_and_public_profiles_stay_501(self):
        for client in (self.client, self.lab(requested=False)):
            for verb in ("start", "stop", "restart"):
                self.assertEqual(self.post(client, verb).status_code, 501)
            self.assertEqual(
                client.get(f"{OPERATIONS}/{uuid4()}", headers=auth()).status_code, 501
            )
        self.assertEqual(self.status()["desired_state"], "stopped")

    def status(self):
        return self.client.get(f"{API}/{self.ch}/status", headers=auth()).json()

    def test_production_even_with_lab_probes_is_501(self):
        settings = replace(self.lab_settings, profile="production")
        with TestClient(create_app(settings, LabGate(True, ALLOW))) as client:
            for verb in ("start", "stop", "restart"):
                self.assertEqual(self.post(client, verb).status_code, 501)

    def test_environment_flag_alone_is_not_enough(self):
        # The real probes refuse here: this is neither a QEMU guest nor a marked lab machine.
        client = TestClient(create_app(self.lab_settings))
        self.addCleanup(client.close)
        for verb in ("start", "stop"):
            self.assertEqual(self.post(client, verb).status_code, 501)
        self.assertEqual(self.status()["desired_state"], "stopped")

    def test_every_independent_condition_is_required(self):
        names = ("identity", "virtual", "artifact")
        for combo in product((True, False), repeat=3):
            if all(combo):
                continue
            with self.subTest(**dict(zip(names, combo))):
                client = self.lab(tuple((lambda v=v: v) for v in combo))
                self.assertEqual(self.post(client, "start").status_code, 501)
        broken = self.lab(
            (lambda: True, lambda: (_ for _ in ()).throw(OSError()), lambda: True)
        )
        self.assertEqual(self.post(broken, "start").status_code, 501)
        # Probes alone do not enable it either, without the request flag.
        self.assertEqual(self.post(self.lab(requested=False), "start").status_code, 501)
        self.assertEqual(self.status()["desired_state"], "stopped")

    def test_authorisation_and_input_checks(self):
        client = self.lab()
        url = f"{API}/{self.ch}/start"
        self.assertEqual(client.post(url).status_code, 401)
        self.assertEqual(
            client.post(url, headers=self.headers(token=MONITOR)).status_code, 403
        )
        self.assertEqual(self.post(client, "start", key=False).status_code, 428)
        self.assertEqual(self.post(client, "start", revision=None).status_code, 428)
        self.assertEqual(self.post(client, "start", revision=9).status_code, 412)
        self.assertEqual(
            client.post(
                url, headers={**self.headers(), "Idempotency-Key": "x"}
            ).status_code,
            422,
        )
        self.assertEqual(self.post(client, "start", channel=uuid4()).status_code, 404)
        self.assertEqual(self.post(client, "restart").status_code, 501)
        self.assertEqual(self.status()["desired_state"], "stopped")

    def test_other_slots_are_refused(self):
        client = self.lab()
        other = self.create(
            slot=2, enabled=True, allowed_cidrs=["127.0.0.1/32"], bind_port=12021
        ).json()["id"]
        for verb in ("start", "stop"):
            self.assertEqual(self.post(client, verb, channel=other).status_code, 403)
        self.assertEqual(
            self.client.get(f"{API}/{other}/status", headers=auth()).json()[
                "desired_state"
            ],
            "stopped",
        )

    def test_start_stop_idempotency_and_status_with_the_simulated_backend(self):
        client = self.lab()
        worker = Worker(self.kl_supervisor, SimulatedBackend(), evidence=self)
        self.addCleanup(worker.close)
        key = uuid4()
        first = self.post(client, "start", key=key)
        self.assertEqual(first.status_code, 202)
        op = first.json()["operation_id"]
        self.assertEqual(first.headers["Location"], f"{OPERATIONS}/{op}")
        # A repeat with the same key returns the same operation. Another key is a conflict.
        self.assertEqual(self.post(client, "start", key=key).json()["operation_id"], op)
        self.assertEqual(self.post(client, "start").status_code, 409)
        queued = client.get(f"{OPERATIONS}/{op}", headers=auth(MONITOR)).json()
        self.assertEqual((queued["state"], queued["action"]), ("queued", "start"))
        self.assertNotIn("secret", str(queued).lower())
        worker.poll()
        self.assertEqual(
            client.get(f"{OPERATIONS}/{op}", headers=auth()).json()["state"],
            "succeeded",
        )
        self.assertEqual(self.status()["observed_state"], "listening")
        # Stop needs no revision, and its own key.
        stop = self.post(client, "stop", revision=None)
        self.assertEqual(stop.status_code, 202)
        worker.poll()
        stopped = self.status()
        self.assertEqual(stopped["desired_state"], "stopped")
        self.assertTrue(stopped["exit_confirmed"])
        self.assertEqual(
            client.get(f"{OPERATIONS}/{uuid4()}", headers=auth()).status_code, 404
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
