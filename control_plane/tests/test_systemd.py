"""Real SQL roles and wire protocol, fake system manager only. Never use the host bus."""

from dataclasses import replace
from pathlib import Path
import os
import socket
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4, UUID

import psycopg
from psycopg.types.json import Jsonb
from test_api import DatabaseFixture, API, auth
from control_plane import systemd_slot
from control_plane.database import connect
from control_plane.manifest import Records
from control_plane.process_backend import Target, BackendError, Unavailable
from control_plane.simulation import SimulatedBackend
from control_plane.persistent_simulation import DiskSimulation
from control_plane.worker import Worker, kernel_boot
from control_plane.systemd_backend import SystemdBackend, publish, PERIOD
from control_plane.slot_authority import Authority, Ledger, Observation
from control_plane.unit_broker import Broker, START_WAIT
from control_plane.lab_service import answer, peer, receive, result_of

TEMPLATE = Path("lab/review/gateway-01.json")


class Manager:
    """Explicit twin for the single service, including the kernel bind check."""

    def __init__(self):
        self.obs = Observation(str(kernel_boot()))
        self.calls = []

    def artifact(self):
        return "a" * 64

    def inspect(self):
        return self.obs

    def submit(self, verb):
        self.calls.append(verb)
        if verb == "start":
            self.obs = Observation(
                self.obs.boot, str(uuid4()), True, False, pid=321, bound=True
            )
        else:
            self.obs = Observation(self.obs.boot, self.obs.invocation, exit_status=0)
        return len(self.calls)

    def settle(self, verb, job):
        return self.obs


class SlotTests(DatabaseFixture):
    def setUp(self):
        super().setUp()
        self.ch = UUID(
            self.create(enabled=True, allowed_cidrs=["127.0.0.1/32"]).json()["id"]
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("a", "b", "m", "o"):
            (self.root / folder).mkdir(mode=0o700)
        db = psycopg.connect(self.kl_authority.dsn)
        self.addCleanup(db.close)
        self.ledger = Ledger(db)
        self.system = Manager()
        self.authority = Authority(self.ledger, self.system, Records(self.root / "a"))
        self.broker = Broker(
            self.system, self.authority.check, Records(self.root / "b")
        )
        self.backend = SystemdBackend(
            lambda packet: result_of(answer(self.broker.handle, packet, "d")),
            lambda config: None,
            TEMPLATE,
        )
        self.register()

    def register(self):
        self.worker = Worker(self.kl_supervisor, self.backend, evidence=self.backend)
        self.addCleanup(self.worker.close)

    def op(self, action):
        with connect(self.settings) as db:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,'test',gen_random_uuid(),%s) id",
                (self.ch, action, None if action == "stop" else 1),
            ).fetchone()["id"]

    def status(self):
        return self.client.get(f"{API}/{self.ch}/status", headers=auth()).json()

    def start(self):
        op = self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")
        self.assertEqual(self.status()["source"], "systemd")
        return Target(1, self.ch, 1, op, 1, self.worker.boot)

    def test_contract(self):
        op = self.op("start")
        token = self.worker._call("claim_operation", op)
        self.worker._call("prepare_launch", op, token, None)
        self.backend.command(dict(id=op, generation=1), token)
        self.backend.validate(
            self.worker.db.execute(
                "SELECT * FROM lifecycle.read_launch_config(%s,%s)", (op, token)
            ).fetchone()
        )
        t = Target(1, self.ch, 1, op, 1, self.worker.boot)
        for backend in (
            SimulatedBackend(),
            DiskSimulation(self.root / "m", self.root / "o"),
            self.backend,
        ):
            with self.subTest(backend=type(backend).__name__):
                self.assertEqual(backend.inspect(t), "vacant")
                backend.start(t, 12020, "listener")
                self.assertEqual(backend.inspect(t), "listening")
                with self.assertRaises(BackendError):
                    backend.start(t, 12020, "listener")
                other = replace(t, operation=uuid4())
                try:
                    self.assertEqual(backend.inspect(other), "orphaned")
                except BackendError:
                    pass
                self.assertEqual(backend.inspect(t), "listening")
                if backend is self.backend:
                    stop = self.op("stop")
                    self.backend.command(
                        dict(id=stop, generation=2),
                        self.worker._call("claim_operation", stop),
                    )
                backend.stop(t)
                self.assertEqual(backend.inspect(t), "exited")

    def test_adopt_restart_disable(self):
        self.start()
        self.close_worker(self.worker)
        self.register()
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.op("restart")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "stop", "start"])
        self.op("disable")
        self.worker.poll()
        self.assertEqual(self.status()["process_health"], "inactive")

    def test_boot_reconciliation(self):
        self.start()
        self.close_worker(self.worker)
        boot = uuid4()
        self.system.obs = Observation(str(boot), pending=8)
        with patch("control_plane.worker.kernel_boot", return_value=boot):
            self.register()
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.op("stop")
        self.worker.poll()
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.system.obs = Observation(str(boot))
        self.worker.poll()
        state = self.status()
        self.assertFalse(state["quarantined"])
        self.assertIsNone(state["runtime_generation"])
        self.assertEqual(state["desired_state"], "stopped")
        self.assertEqual(self.system.calls, ["start"])
        with connect(self.admin) as db:
            self.assertTrue(
                db.execute(
                    "SELECT FROM lifecycle.events WHERE event='previous_boot_reconciled'"
                ).fetchall()
            )

    def test_independent_exit_and_replay(self):
        self.start()
        self.worker._call("record_quarantine", self.ch, 1, "identity")
        stop = self.op("stop")
        token = self.worker._call("claim_operation", stop)
        with self.assertRaisesRegex(psycopg.Error, "independent exit"):
            self.worker._call("finish_operation", stop, token, True, True)
        self.assertTrue(self.status()["quarantined"])
        snapshot = self.ledger.state(self.ch)
        nonce = uuid4()
        inv = self.system.obs.invocation
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.worker.db.execute(
                "SELECT lifecycle.certify_exit(%s,%s,%s)", (Jsonb(snapshot), inv, nonce)
            )
        self.system.submit("stop")
        self.ledger.certify(snapshot, inv, nonce)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.ledger.certify(snapshot, inv, nonce)
        with connect(self.admin) as db:
            db.execute(
                "UPDATE lifecycle.exit_proofs SET observed=clock_timestamp()-interval '3 seconds'"
            )
        with self.assertRaises(psycopg.Error):
            self.worker._call("finish_operation", stop, token, True, True)
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.ledger.certify(snapshot, inv, uuid4())
        self.worker._call("finish_operation", stop, token, True, True)
        with self.assertRaises(psycopg.Error):
            self.ledger.certify(snapshot, inv, uuid4())

    def test_stopped_freshness(self):
        self.start()
        self.op("stop")
        self.worker.poll()
        self.close_worker(self.worker)
        self.register()
        self.assertFalse(self.status()["reliable"])
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "stopped")
        self.system.obs = replace(self.system.obs, pending=1)
        self.assertEqual(PERIOD, 5)
        time.sleep(15.1)
        self.worker.poll()
        self.assertFalse(self.status()["reliable"])
        self.system.obs = replace(self.system.obs, pending=0)
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "stopped")

    def test_fence(self):
        target = self.start()
        good = self.system.obs
        for change in (
            dict(invocation=None),
            dict(invocation=str(uuid4())),
            dict(empty=True),
            dict(pid=0),
        ):
            self.system.obs = replace(good, **change)
            with self.assertRaises(BackendError):
                self.backend.inspect(target)
        self.system.obs = replace(good, bound=False)
        self.assertEqual(self.backend.inspect(target), "unknown")
        self.system.obs = replace(good, pending=42)
        stop = self.op("stop")
        token = self.worker._call("claim_operation", stop)
        self.backend.command(dict(id=stop, generation=2), token)
        with self.assertRaises(BackendError):
            self.backend.stop(target)
        self.system.obs = good
        self.op("stop")
        with self.assertRaises(BackendError):
            self.backend.stop(target)
        self.close_worker(self.worker)
        self.assertIsNone(self.ledger.state(self.ch))
        self.assertEqual(self.system.calls, ["start"])

    def test_identity_and_nonempty_exit(self):
        target = self.start()
        good = self.system.obs
        self.op("stop")
        for change in (
            dict(empty=False),
            dict(pending=17),
            dict(pid=22),
            dict(bound=True),
        ):
            self.system.obs = replace(
                Observation(good.boot, good.invocation, exit_status=0), **change
            )
            with self.assertRaises(BackendError):
                self.backend.inspect(target)
        self.system.obs = good
        with self.assertRaises(BackendError):
            self.backend.inspect(replace(target, generation=2))
        self.assertEqual(self.status()["runtime_generation"], 1)

    def test_restart_cannot_release_without_proof(self):
        self.start()
        op = self.op("restart")
        token = self.worker._call("claim_operation", op)
        with self.assertRaisesRegex(psycopg.Error, "independent exit"):
            self.worker._call("prepare_launch", op, token, 1)
        self.assertEqual(self.status()["runtime_generation"], 1)

    def test_stop_after_patch_and_loss_of_session(self):
        self.start()
        self.assertEqual(self.replace(self.ch, name="changed").status_code, 200)
        self.op("stop")
        self.worker.poll()
        self.assertTrue(self.status()["exit_confirmed"])
        self.close_worker(self.worker)
        self.assertFalse(self.status()["reliable"])

    def test_job_change_at_fence(self):
        self.op("start")
        write = self.broker.records.write

        def change(name, value):
            write(name, value)
            self.system.obs = replace(self.system.obs, pending=17)

        with patch.object(self.broker.records, "write", side_effect=change):
            self.worker.poll()
        # Nothing is dispatched. A changed observation is unconfirmed, not a proven mismatch.
        self.assertEqual(self.system.calls, [])
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["runtime_generation"], 1)

    def test_drain_does_not_free_port(self):
        self.start()
        self.op("stop")

        def pending(verb, job):
            self.system.obs = replace(self.system.obs, pending=job, empty=False)
            return self.system.obs

        with patch.object(self.system, "settle", side_effect=pending):
            self.worker.poll()
            self.worker.poll()
            self.assertEqual(self.status()["runtime_generation"], 1)
            self.assertEqual(self.system.calls, ["start", "stop"])
        self.system.obs = replace(self.system.obs, pending=0, empty=True)
        self.worker.poll()
        self.assertTrue(self.status()["exit_confirmed"])

    def test_stop_during_start(self):
        self.start()
        self.system.obs = replace(self.system.obs, pending=1)
        self.op("stop")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertTrue(self.status()["exit_confirmed"])

    def test_stale_start_and_wire(self):
        op = self.op("start")
        token = self.worker._call("claim_operation", op)
        self.worker._call("prepare_launch", op, token, None)
        q = dict(
            slot=1,
            channel=str(self.ch),
            target=[1, str(op), str(self.worker.boot), 1],
            version=1,
            verb="start",
            command=[str(op), 1, token],
            request_id=str(uuid4()),
        )
        for change in (
            dict(slot=2),
            dict(unit="other"),
            dict(job_mode="replace"),
            dict(verb="reload"),
        ):
            with self.assertRaises(BackendError):
                self.broker.handle(q | change)
        self.op("stop")
        with self.assertRaises(BackendError):
            self.broker.handle(q)
        self.assertEqual(self.system.calls, [])

    # ---- Phase 1B.2.5: D-1, D-1b, D-3 reconciliation after an uncertain Start
    def events(self):
        with connect(self.admin) as db:
            return [
                r["event"]
                for r in db.execute(
                    "SELECT event FROM lifecycle.events ORDER BY recorded_at"
                ).fetchall()
            ]

    def fail_start(self, nil_invocation=False, exit_status=203):
        """StartUnit job that ends in failure after dispatch (or never ran)."""
        self.op("start")

        def failing(verb, job):
            invocation = None if nil_invocation else str(uuid4())
            self.system.obs = Observation(
                self.system.obs.boot,
                invocation,
                False,
                True,
                exit_status=None if nil_invocation else exit_status,
            )
            raise BackendError("job failed")

        with patch.object(self.system, "settle", side_effect=failing):
            self.worker.poll()

    def stop_and_settle(self, polls=3):
        self.op("stop")
        for _ in range(polls):
            self.worker.poll()

    def recover_failed_start(self, nil):
        self.fail_start(nil_invocation=nil)
        state = self.status()
        self.assertTrue(state["quarantined"])
        # A failed call alone never releases the lease or the port.
        self.assertEqual(state["runtime_generation"], 1)
        self.worker.poll()
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.stop_and_settle()
        state = self.status()
        self.assertFalse(state["quarantined"])
        self.assertIsNone(state["runtime_generation"])
        self.assertEqual(state["desired_state"], "stopped")
        self.assertIn("vacant_exit_certified", self.events())
        # The failed Start was never repeated automatically, and a new one is authorized.
        self.assertEqual(self.system.calls, ["start"])
        self.system.calls.clear()
        self.system.obs = Observation(self.system.obs.boot)
        self.start()
        self.assertEqual(self.system.calls, ["start"])
        # Generation 2 belonged to the Stop operation.
        self.assertEqual(self.status()["runtime_generation"], 3)

    def test_failed_start_job_recovers_through_stop(self):
        self.recover_failed_start(False)

    def test_start_that_never_ran_recovers_through_stop(self):
        self.recover_failed_start(True)

    def test_start_rejected_before_it_ran(self):
        self.op("start")

        def refused(verb):
            self.system.calls.append(verb)
            raise RuntimeError("polkit refused")

        with patch.object(self.system, "submit", side_effect=refused):
            self.worker.poll()
            self.worker.poll()
        # One dispatch attempt only. An unknown outcome is never retried by the worker.
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.stop_and_settle()
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])

    def test_vacant_proof_refused_with_process_job_or_bind(self):
        self.fail_start()
        failed = self.system.obs
        for change in (
            dict(pending=31),
            dict(pid=77),
            dict(empty=False),
            dict(bound=True),
        ):
            with self.subTest(change=change):
                self.system.obs = replace(failed, **change)
                self.stop_and_settle(polls=2)
                # The reservation and its protection stay in place.
                self.assertEqual(self.status()["runtime_generation"], 1)
                self.assertTrue(self.status()["quarantined"])
                self.assertEqual(self.proofs(), 0)
        self.system.obs = failed
        self.worker.poll()
        self.assertIsNone(self.status()["runtime_generation"])

    def proofs(self):
        with connect(self.admin) as db:
            return db.execute(
                "SELECT count(*) n FROM lifecycle.exit_proofs"
            ).fetchone()["n"]

    def crash_before_record(self):
        self.op("start")
        real = self.broker.records.write

        def lost(name, value):
            if name == "fence" or value.get("phase"):
                return real(name, value)
            raise Unavailable("broker lost before the invocation record")

        with patch.object(self.broker.records, "write", side_effect=lost):
            self.worker.poll()
        self.assertTrue(self.system.obs.active)

    def test_unrecorded_start_is_adopted_not_repeated(self):
        self.crash_before_record()
        self.assertEqual(self.system.calls, ["start"])
        self.worker.poll()
        # The running unit is bound by the independent authority, with no second StartUnit.
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")
        self.assertFalse(self.status()["quarantined"])

    def test_unrecorded_start_then_stop(self):
        self.crash_before_record()
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])
        self.assertIn("exit_certified", self.events())

    def test_unrecorded_process_with_wrong_identity_is_not_adopted(self):
        self.crash_before_record()
        self.system.obs = replace(self.system.obs, boot=str(uuid4()))
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.assertEqual(self.system.calls, ["start"])

    def test_pending_job_after_failed_start_keeps_reservation(self):
        self.fail_start()
        self.system.obs = replace(self.system.obs, pending=9)
        self.stop_and_settle(polls=3)
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assertEqual(self.proofs(), 0)

    def lose_bind(self, recorded):
        self.op("start")
        real = self.broker.authority

        def drop(packet):
            if packet["stage"] != "bind":
                return real(packet)
            if recorded:
                real(packet)
            raise Unavailable("lost confirmation")

        with patch.object(self.broker, "authority", side_effect=drop):
            self.worker.poll()
        self.assertTrue(self.system.obs.active)

    def assert_reusable(self):
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.stop_and_settle()
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.system.calls, ["start"])
        self.assertTrue(
            {"vacant_exit_certified", "exit_certified"} & set(self.events())
        )
        self.op("start")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "start"])
        self.assertEqual(self.status()["observed_state"], "listening")

    def test_lost_bind_then_exit(self):
        self.lose_bind(False)
        self.system.obs = Observation(
            self.system.obs.boot, self.system.obs.invocation, exit_status=1
        )
        self.assert_reusable()

    def test_lost_reply_then_exit(self):
        self.lose_bind(True)
        self.system.obs = Observation(self.system.obs.boot)
        self.assert_reusable()

    def test_lost_bind_then_reboot(self):
        self.lose_bind(False)
        self.close_worker(self.worker)
        boot = uuid4()
        with patch("control_plane.worker.kernel_boot", return_value=boot):
            self.system.obs = Observation(str(boot))
            self.register()
            self.assert_reusable()

    def authority_only(self):
        self.crash_before_record()
        with patch.object(
            self.broker.records, "write", side_effect=Unavailable("lost")
        ):
            self.worker.poll()
        self.assertTrue(list((self.root / "a").iterdir()))
        self.assertEqual([p.name for p in (self.root / "b").iterdir()], ["fence"])

    def test_authority_only_exit(self):
        self.authority_only()
        self.system.obs = Observation(self.system.obs.boot)
        self.assert_reusable()

    def test_authority_only_live(self):
        self.authority_only()
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])

    def test_authority_only_wrong_invocation_keeps_lease(self):
        self.authority_only()
        self.system.obs = Observation(self.system.obs.boot, str(uuid4()))
        self.stop_and_settle()
        self.assertEqual(self.status()["runtime_generation"], 1)

    def test_lost_bind_confirmation_is_repeated_not_restarted(self):
        self.op("start")
        real = self.broker.authority
        seen = []

        def drop_bind(packet):
            if packet["stage"] == "bind" and not seen:
                seen.append(real(packet))
                raise Unavailable("reply lost")
            return real(packet)

        self.broker.authority = drop_bind
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")

    def torn_start(self, error, observed=None):
        """Dispatch once, then fail the confirmation the way the first Live test did."""
        self.op("start")

        def settle(verb, job):
            if observed:
                self.system.obs = observed(self.system.obs)
            if error:
                raise error
            return self.system.obs

        with patch.object(self.system, "settle", side_effect=settle):
            self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        # Nothing was recorded after the fence, by either side.
        self.assertEqual([p.name for p in (self.root / "b").iterdir()], ["fence"])
        self.assertEqual(list((self.root / "a").iterdir()), [])

    def assert_adopted(self):
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["observed_state"], "listening")
        self.assertEqual(len(list((self.root / "a").iterdir())), 1)

    def test_refused_confirmation_quarantines_until_stop_as_first_live(self):
        self.torn_start(BackendError("torn sample"))
        self.worker.poll()
        state = self.status()
        self.assertEqual(state["quarantine_reason"], "backend")
        self.assertEqual(state["observed_state"], "orphaned")
        self.assertEqual(list((self.root / "a").iterdir()), [])
        self.stop_and_settle()
        self.assertFalse(self.status()["quarantined"])
        self.assertIsNone(self.status()["runtime_generation"])

    def test_unsettled_confirmation_is_adopted_not_quarantined(self):
        self.torn_start(Unavailable("unit changed while sampled"))
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assert_adopted()

    def test_delayed_start_job_is_adopted_when_it_finishes(self):
        def queued(live):
            self.live = live
            return Observation(live.boot, pending=1)

        self.torn_start(None, queued)
        # Still queued on the next pass. Nothing is bound, released or started again.
        self.worker.poll()
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(list((self.root / "a").iterdir()), [])
        self.system.obs = self.live
        self.assert_adopted()

    def test_control_service_restart_during_unsettled_start(self):
        self.torn_start(Unavailable("unit changed while sampled"))
        self.broker = Broker(
            self.system, self.authority.check, Records(self.root / "b")
        )
        self.authority.records = Records(self.root / "a")
        self.close_worker(self.worker)
        self.register()
        self.assert_adopted()

    def test_unsettled_start_with_other_identity_keeps_lease(self):
        for change in (dict(boot=str(uuid4())), dict(active=False, pid=0, empty=True)):
            with self.subTest(change=change):
                if not self.system.calls:
                    self.torn_start(Unavailable("unit changed while sampled"))
                    live = self.system.obs
                self.system.obs = replace(live, **change)
                self.worker.poll()
                self.assertEqual(self.system.calls, ["start"])
                self.assertEqual(self.status()["runtime_generation"], 1)
                self.assertEqual(list((self.root / "a").iterdir()), [])
                self.assertEqual(self.proofs(), 0)

    # ---- Phase 1B.2.7.2: a Start job that is still running is not yet a disagreement
    def activating(self, **change):
        """Dispatch once and leave the job running, as systemd shows it before the PID."""

        def queued(live):
            self.live = live
            state = dict(pending=1, pid=0, empty=False, bound=False) | change
            return replace(live, **state)

        self.torn_start(None, queued)
        self.assertFalse(self.status()["quarantined"])
        return self.system.obs

    def fresh(self):
        """A new database and new records for the next case of one test."""
        self.close_worker(self.worker)
        self.setUp()

    def assert_waiting(self, polls=2):
        for _ in range(polls):
            self.worker.poll()
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(list((self.root / "a").iterdir()), [])
        self.assertEqual(self.proofs(), 0)

    def assert_quarantined(self):
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(list((self.root / "a").iterdir()), [])
        self.assertEqual(self.proofs(), 0)

    def test_activating_start_is_adopted_when_it_settles(self):
        for empty in (False, True):
            with self.subTest(empty=empty):
                self.fresh()
                self.activating(empty=empty)
                self.assert_waiting()
                self.system.obs = self.live
                self.assert_adopted()

    def test_activating_without_invocation_waits(self):
        self.activating(invocation=None, empty=True)
        self.assert_waiting()
        self.system.obs = self.live
        self.assert_adopted()

    def test_activating_job_that_fails_is_not_repeated(self):
        obs = self.activating()
        self.system.obs = Observation(obs.boot, obs.invocation, exit_status=203)
        self.worker.poll()
        self.assert_quarantined()
        self.stop_and_settle()
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertEqual(self.system.calls, ["start"])

    def test_process_gone_without_a_job_is_quarantined(self):
        obs = self.activating()
        self.system.obs = replace(obs, pending=0)
        self.assert_quarantined()

    def test_activating_with_another_identity_is_quarantined(self):
        for change in (
            dict(pending=99),
            dict(invocation=str(uuid4())),
            dict(boot=str(uuid4())),
        ):
            with self.subTest(change=change):
                self.fresh()
                obs = self.activating()
                self.assert_waiting(polls=1)
                self.system.obs = replace(obs, **change)
                self.assert_quarantined()

    def test_activating_past_its_deadline_is_quarantined_and_keeps_the_lease(self):
        obs = self.activating()
        self.assert_waiting()
        late = time.monotonic() + START_WAIT + 1
        with patch("control_plane.unit_broker.time.monotonic", return_value=late):
            self.assert_quarantined()
        # The job ending later releases nothing by itself. Only a claimed Stop may prove it.
        self.system.obs = Observation(obs.boot, obs.invocation, exit_status=1)
        self.worker.poll()
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.stop_and_settle()
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertEqual(self.system.calls, ["start"])

    def test_control_restart_keeps_the_deadline_and_the_identity(self):
        obs = self.activating()
        self.broker = Broker(
            self.system, self.authority.check, Records(self.root / "b")
        )
        self.close_worker(self.worker)
        self.register()
        self.assert_waiting()
        fence = self.broker.records.read("fence")
        self.assertEqual((fence["start_job"], fence["invocation"]), (1, obs.invocation))
        self.assertLessEqual(fence["until"], time.monotonic() + START_WAIT)
        self.system.obs = self.live
        self.assert_adopted()

    def test_stop_waits_for_an_activating_start(self):
        self.activating()
        self.op("stop")
        for _ in range(3):
            self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.system.obs = self.live
        for _ in range(3):
            self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])

    def bound_with_running_job(self):
        """The PID appears while the same Start job is still running."""
        self.activating()
        self.system.obs = replace(self.live, pending=1)
        for _ in range(2):
            self.worker.poll()
        self.assertFalse(self.status()["quarantined"])
        self.assertNotEqual(self.status()["observed_state"], "listening")
        self.assertEqual(len(list((self.root / "a").iterdir())), 1)

    def expire(self):
        late = time.monotonic() + START_WAIT + 1
        return patch("control_plane.unit_broker.time.monotonic", return_value=late)

    def test_deadline_holds_after_the_pid_appears(self):
        self.bound_with_running_job()
        with self.expire():
            self.worker.poll()
        state = self.status()
        self.assertEqual(
            (state["quarantined"], state["quarantine_reason"]), (True, "backend")
        )
        self.assertEqual(state["runtime_generation"], 1)
        self.assertEqual(self.system.calls, ["start"])
        # The job ending later confirms nothing. Only a claimed Stop releases.
        self.system.obs = self.live
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        self.assertEqual(self.status()["runtime_generation"], 1)
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])

    def test_running_job_within_the_deadline_is_confirmed(self):
        self.bound_with_running_job()
        self.system.obs = self.live
        self.worker.poll()
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["observed_state"], "listening")
        self.assertEqual(self.system.calls, ["start"])

    def lose_job_identity(self, change):
        """Dispatch, then fail the write that records which job was dispatched."""
        self.op("start")
        real = self.broker.records.write

        def lost(name, value):
            if "start_job" in value:
                raise Unavailable("broker stopped before recording the job")
            return real(name, value)

        def settle(verb, job):
            raise AssertionError("not reached")

        with (
            patch.object(self.broker.records, "write", side_effect=lost),
            patch.object(self.system, "settle", side_effect=settle),
        ):
            self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertNotIn("start_job", self.broker.records.read("fence"))
        self.live = self.system.obs
        self.system.obs = replace(self.live, **change)
        # A new broker process reads the same fence.
        self.broker = Broker(
            self.system, self.authority.check, Records(self.root / "b")
        )

    def test_job_of_unrecorded_identity_is_not_accepted(self):
        for change in (
            dict(pending=1, pid=0),
            dict(pending=99, pid=0),
            dict(pending=99),
            dict(pending=1, pid=0, empty=True, invocation=None),
        ):
            with self.subTest(change=change):
                self.fresh()
                self.lose_job_identity(change)
                self.assert_quarantined()
                # Finished or not, this Start is never reported as confirmed.
                self.system.obs = self.live
                self.worker.poll()
                state = self.status()
                self.assertTrue(state["quarantined"])
                self.assertNotEqual(state["observed_state"], "listening")
                self.assertEqual(state["runtime_generation"], 1)
                self.stop_and_settle()
                self.assertEqual(self.system.calls, ["start", "stop"])
                self.assertIsNone(self.status()["runtime_generation"])

    def assert_stop_releases(self):
        """The only way out: a claimed Stop, without a confirmation or a second Start."""
        self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])
        self.assertEqual(self.status()["last_confirmed_state"], "stopped")
        self.assertIn("exit_certified", self.events())

    def test_finished_job_of_unrecorded_identity_is_never_confirmed(self):
        # The job ended before the first pass. The same invocation and a replaced one look
        # alike to a broker that never saw the original, so neither is taken over.
        for name, change in (
            ("same", {}),
            ("replaced", dict(invocation=str(uuid4()), pid=678)),
        ):
            with self.subTest(name):
                self.fresh()
                self.lose_job_identity(change)
                self.assert_quarantined()
                self.assertEqual(self.status()["observed_state"], "orphaned")
                for _ in range(3):
                    self.worker.poll()
                self.assert_quarantined()
                self.assert_stop_releases()

    def test_unproven_record_never_confirms(self):
        # Quarantine was not stored (supervisor lost), so inspect is asked again.
        self.lose_job_identity(dict(invocation=str(uuid4()), pid=678))
        with patch.object(self.worker, "_quarantine"):
            self.worker.poll()
        for _ in range(3):
            self.worker.poll()
        state = self.status()
        self.assertNotEqual(state["observed_state"], "listening")
        self.assertIsNone(state["last_confirmed_state"])
        self.assertEqual(state["runtime_generation"], 1)
        self.assertEqual(self.system.calls, ["start"])

    def test_invocation_from_before_the_start_is_not_adopted(self):
        self.lose_job_identity({})
        fence = self.broker.records.read("fence")
        self.broker.records.write("fence", fence | dict(prior=self.live.invocation))
        self.assert_quarantined()

    def test_clean_exit_of_unloaded_unit_releases_lease(self):
        self.start()
        # systemd collects a unit that ended with code 0: no invocation, status 0.
        boot = self.system.obs.boot

        def collected(verb):
            self.system.calls.append(verb)
            self.system.obs = Observation(boot, exit_status=0)
            return len(self.system.calls)

        with patch.object(self.system, "submit", side_effect=collected):
            self.stop_and_settle()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])
        self.assertFalse(self.status()["quarantined"])

    def test_transient_failures_do_not_quarantine(self):
        self.start()
        real = self.broker.authority

        def slow(packet):
            time.sleep(0.6)
            return real(packet)

        def down(packet):
            raise Unavailable("authority down")

        for replacement in (slow, down):
            self.broker.authority = replacement
            self.worker.poll()
            self.worker.poll()
            state = self.status()
            self.assertFalse(state["quarantined"])
            self.assertEqual(state["runtime_generation"], 1)
        self.broker.authority = real
        self.worker.poll()
        self.assertEqual(self.status()["observed_state"], "listening")
        self.assertTrue(self.status()["reliable"])
        self.assertEqual(self.system.calls, ["start"])

    def test_late_mutating_answer_is_not_trusted(self):
        self.start()
        real = self.broker.authority

        def late(packet):
            if packet["stage"] == "stop":
                time.sleep(0.15)
            return real(packet)

        self.broker.authority = late
        self.op("stop")
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertFalse(self.status()["quarantined"])
        self.broker.authority = real
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start", "stop"])
        self.assertIsNone(self.status()["runtime_generation"])

    def test_proven_identity_mismatch_still_quarantines(self):
        self.start()
        self.system.obs = replace(self.system.obs, invocation=str(uuid4()))
        self.worker.poll()
        self.assertTrue(self.status()["quarantined"])
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute("SELECT reason FROM lifecycle.quarantine").fetchone()[
                    "reason"
                ],
                "identity",
            )

    def test_stale_telemetry_is_unreliable_then_recovers(self):
        self.start()
        real = self.broker.authority
        self.broker.authority = lambda packet: (_ for _ in ()).throw(
            Unavailable("down")
        )
        time.sleep(15.2)
        self.worker.poll()
        self.assertFalse(self.status()["reliable"])
        self.broker.authority = real
        self.worker.poll()
        self.assertTrue(self.status()["reliable"])

    def test_vacant_proof_is_bound_and_consumed_once(self):
        self.fail_start()
        self.op("stop")
        op_id = self.worker.db.execute(
            "SELECT id FROM lifecycle.queue WHERE action='stop'"
        ).fetchone()["id"]
        token = self.worker._call("claim_operation", op_id)
        self.backend.command(dict(id=op_id, generation=2), token)
        snapshot = self.ledger.state(self.ch)
        nonce = uuid4()
        with self.assertRaises(psycopg.Error):
            with connect(self.kl_supervisor) as db:
                db.execute(
                    "SELECT lifecycle.certify_vacant(%s,NULL,%s)",
                    (Jsonb(snapshot), uuid4()),
                )
        self.ledger.certify_vacant(snapshot, None, nonce)
        with self.assertRaises(psycopg.errors.UniqueViolation):
            self.ledger.certify_vacant(snapshot, None, nonce)
        self.worker._call("finish_operation", op_id, token, True, True)
        with self.assertRaises(psycopg.Error):
            self.ledger.certify_vacant(
                self.ledger.state(self.ch) or snapshot, None, uuid4()
            )
        with connect(self.admin) as db:
            self.assertEqual(
                db.execute(
                    "SELECT basis, invocation, consumed IS NOT NULL AS used FROM lifecycle.exit_proofs"
                ).fetchall(),
                [dict(basis="vacant", invocation=None, used=True)],
            )

    def test_ledger_reconnects_after_session_loss(self):
        self.start()
        db = psycopg.connect(self.kl_authority.dsn)
        ledger = Ledger(db, lambda: psycopg.connect(self.kl_authority.dsn))
        self.addCleanup(lambda: ledger.db and ledger.db.close())
        self.assertIsNotNone(ledger.state(self.ch))
        ledger.db.close()
        self.assertIsNotNone(ledger.state(self.ch))
        with connect(self.admin) as admin:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE usename='kl_authority' AND pid<>pg_backend_pid()"
            )
        with self.assertRaises(Unavailable):
            ledger.state(self.ch)
        self.assertIsNotNone(ledger.state(self.ch))
        ledger.db.execute("SET statement_timeout='80ms'")
        with self.assertRaises(Unavailable):
            ledger._run("SELECT pg_sleep(0.3)", ())
        self.assertIsNotNone(ledger.state(self.ch))

    def test_fence_abort_allows_a_clean_retry(self):
        self.op("start")
        write = self.broker.records.write
        flip = []

        def change(name, value):
            write(name, value)
            if name == "fence" and not flip:
                flip.append(1)
                self.system.obs = replace(self.system.obs, pending=17)

        with patch.object(self.broker.records, "write", side_effect=change):
            self.worker.poll()
        self.assertEqual(self.system.calls, [])
        self.assertFalse(self.status()["quarantined"])
        self.system.obs = replace(self.system.obs, pending=0)
        self.worker.poll()
        self.assertEqual(self.system.calls, ["start"])
        self.assertEqual(self.status()["observed_state"], "listening")


class Bus:
    """Scripted replies for the real adapter. A list is consumed, the last item repeats."""

    INVOCATION = list(UUID("a8837534-a6eb-4316-a15d-a168171edd12").bytes)

    def __init__(self, jobs=([],), **script):
        self.script = dict(
            ActiveState=["active"], Job=[0], MainPID=[321], User=["kl-gw01"]
        ) | {k: list(v) for k, v in script.items()}
        self.jobs = list(jobs)
        self.reads = 0

    def value(self, key):
        values = self.script[key]
        return values.pop(0) if len(values) > 1 else values[0]

    def manager(self, method, params):
        if method == "LoadUnit":
            return ("/unit",)
        jobs = self.jobs.pop(0) if len(self.jobs) > 1 else self.jobs[0]
        return ([(j, systemd_slot.UNIT, "start", "running", "/j") for j in jobs],)

    def call(self, path, interface, method, params):
        if params[0].endswith(".Unit"):
            self.reads += 1
            job = self.value("Job")
            return (
                dict(
                    Id=systemd_slot.UNIT,
                    LoadState="loaded",
                    NeedDaemonReload=False,
                    FragmentPath=str(systemd_slot.FRAGMENT),
                    DropInPaths=[],
                    ActiveState=self.value("ActiveState"),
                    Job=(job, "/j"),
                    InvocationID=self.INVOCATION,
                ),
            )
        return (
            dict(
                User=self.value("User"),
                ControlGroup=systemd_slot.CGROUP,
                MainPID=self.value("MainPID"),
                ExecMainStatus=0,
            ),
        )


class SampleTests(unittest.TestCase):
    """L-1: one systemd sample spans several reads of a unit that may be changing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        group = Path(tmp.name + systemd_slot.CGROUP)
        group.mkdir(parents=True)
        (group / "cgroup.events").write_text("populated 1\nfrozen 0\n")
        (group / "cgroup.procs").write_text("321\n")
        fs = patch.object(systemd_slot, "CGROUPFS", tmp.name)
        fs.start()
        self.addCleanup(fs.stop)

    def adapter(self, bus):
        system = systemd_slot.SystemdSlot.__new__(systemd_slot.SystemdSlot)
        system.observer, system.removed, system.glib = False, {}, Mock()
        system.glib.Variant.side_effect = lambda fmt, args: args
        system.glib.MainContext.default.return_value.pending.return_value = False
        system._manager, system._call = bus.manager, bus.call
        return system

    def test_job_ending_between_reads_is_read_again(self):
        # The first Live test: the unit still names job 7, the job list no longer does.
        bus = Bus(Job=[7, 0], ActiveState=["activating", "active"])
        sample = self.adapter(bus).inspect()
        self.assertEqual((sample.pending, sample.active, sample.pid), (0, True, 321))
        self.assertEqual(sample.invocation, "a8837534-a6eb-4316-a15d-a168171edd12")

    def test_lasting_disagreement_is_still_refused(self):
        for bus in (
            Bus(Job=[7]),
            Bus(jobs=([7],)),
            Bus(MainPID=[999]),
            Bus(ActiveState=["deactivating"]),
        ):
            # A clock that only the adapter sees: the 50 ms sample budget must not depend on how
            # busy the CI runner is, only on the reads and pauses the adapter itself makes.
            system, _ = self.slow(bus, delay=0)
            with self.assertRaises(BackendError) as refused:
                system.inspect()
            self.assertNotIsInstance(refused.exception, Unavailable)
            self.assertEqual(bus.reads, 2 * systemd_slot.SAMPLES)

    def test_unit_that_never_holds_still_is_temporary(self):
        bus = Bus(MainPID=[321, 0] * systemd_slot.SAMPLES)
        with self.assertRaises(Unavailable):
            self.adapter(bus).inspect()

    def test_wrong_identity_is_refused_without_a_second_read(self):
        bus = Bus(User=["root"])
        with self.assertRaises(BackendError):
            self.adapter(bus).inspect()
        self.assertEqual(bus.reads, 1)

    def slow(self, bus, delay=0.007):
        """Every property pair takes `delay` on a clock that only the adapter sees."""
        system = self.adapter(bus)
        clock = [100.0]
        read = system._read_unit

        def slow_read(path):
            clock[0] += delay
            return read(path)

        def sleep(seconds):
            clock[0] += seconds

        system._read_unit = slow_read
        for name, value in (("monotonic", lambda: clock[0]), ("sleep", sleep)):
            patcher = patch.object(systemd_slot.time, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return system, clock

    def test_slow_reads_stop_at_the_sample_budget(self):
        # Each of these needs more samples than fit. None may run past the budget, and a
        # disagreement not seen for every sample is not reported as proven.
        limit = systemd_slot.SAMPLE_BUDGET + 2 * 0.007
        for bus in (
            Bus(MainPID=[321, 0] * systemd_slot.SAMPLES),
            Bus(MainPID=[321, 0] * 4 + [321]),
            Bus(MainPID=[999]),
        ):
            system, clock = self.slow(bus)
            with self.assertRaisesRegex(Unavailable, "sample budget spent"):
                system.inspect()
            self.assertLessEqual(clock[0] - 100.0, limit + 1e-9)
            self.assertLess(bus.reads, 2 * systemd_slot.SAMPLES)

    def test_slow_but_still_reads_are_accepted(self):
        system, clock = self.slow(Bus(), delay=0.02)
        self.assertEqual(system.inspect().pid, 321)
        self.assertAlmostEqual(clock[0] - 100.0, 0.04)

    def test_settle_outlives_an_unsettled_sample(self):
        system = self.adapter(Bus())
        live = system.inspect()
        with patch.object(system, "inspect", side_effect=[Unavailable("x"), live]):
            self.assertEqual(system.settle("start", 7), live)


class WireTests(unittest.TestCase):
    def test_peer_and_duplicate(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with a, b:
            with self.assertRaises(BackendError):
                peer(a, os.getuid() + 1)
            b.send(b'{"slot":1,"slot":1}')
            with self.assertRaises(BackendError):
                receive(a)
            b.send(b"x" * 4097)
            with self.assertRaises(BackendError):
                receive(a)

    def test_fixed_bus_methods(self):
        SystemdSlot = systemd_slot.SystemdSlot
        system = SystemdSlot.__new__(SystemdSlot)
        system.observer = False
        system.glib = Mock()
        system.glib.Variant.side_effect = lambda fmt, args: args
        system._manager = Mock(return_value=("/org/freedesktop/systemd1/job/8",))
        for verb, method, mode in (
            ("start", "StartUnit", "fail"),
            ("stop", "StopUnit", "replace"),
        ):
            self.assertEqual(system.submit(verb), 8)
            system._manager.assert_called_with(method, ("kliper-gw@01.service", mode))
        with self.assertRaises(KeyError):
            system.submit("reload")

    def test_timeout(self):
        broker = Broker(None, lambda packet: "allowed", None)
        with patch("control_plane.unit_broker.time.monotonic", side_effect=[1, 1.101]):
            with self.assertRaises(BackendError):
                broker.ask({}, "start")

    def test_publish(self):
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root, 0o750)
            publish({"revision": 1}, root, os.getgid())
            st = (Path(root) / "channel.json").stat()
            self.assertEqual(st.st_mode & 0o777, 0o640)
            self.assertEqual(st.st_gid, os.getgid())

    def test_service_survives_any_handler_failure(self):
        import threading
        from control_plane import lab_service
        from control_plane.process_backend import IdentityMismatch

        errors = {
            "psycopg_timeout": (psycopg.errors.QueryCanceled("80ms"), "unavailable"),
            "psycopg_lost": (psycopg.OperationalError("lost"), "unavailable"),
            "runtime": (RuntimeError("secret-token-xyz"), "unavailable"),
            "bus_like": (type("GLibError", (Exception,), {})("bus"), "unavailable"),
            "unavailable": (Unavailable("late"), "unavailable"),
            "refused": (BackendError("no"), "refused"),
            "identity": (IdentityMismatch("who"), "identity"),
            "malformed": (KeyError("x"), "refused"),
        }
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root, 0o2750)
            path = os.path.join(root, "s.sock")
            endpoint = (path, os.getuid(), os.getuid(), os.getgid(), 2)
            current = []

            def handler(data):
                if data.get("ok"):
                    return "fine"
                raise current[0]

            died = []

            def run():
                try:
                    lab_service.serve(endpoint, handler)
                except BaseException as error:
                    died.append(type(error).__name__)

            threading.Thread(target=run, daemon=True).start()
            for _ in range(100):
                if os.path.exists(path):
                    break
                time.sleep(0.05)
            for name, (error, code) in errors.items():
                with self.subTest(name):
                    current[:] = [error]
                    with self.assertRaises(BackendError) as seen:
                        lab_service.exchange(endpoint, dict(ok=False))
                    self.assertEqual(
                        isinstance(seen.exception, Unavailable), code == "unavailable"
                    )
                    self.assertEqual(
                        isinstance(seen.exception, IdentityMismatch), code == "identity"
                    )
                    self.assertNotIn("secret-token-xyz", str(seen.exception))
                    self.assertEqual(
                        lab_service.exchange(endpoint, dict(ok=True)), "fine"
                    )
            self.assertEqual(died, [])

    def test_poll_loop_survives_failures_and_rebuilds(self):
        import threading
        from control_plane import systemd_backend

        class Db:
            closed = False

        class Flaky:
            def __init__(self, plan):
                self.plan, self.db, self.polls = plan, Db(), 0

            def poll(self):
                self.polls += 1
                step = self.plan.pop(0) if self.plan else None
                if step == "lost":
                    self.db.closed = True
                if step:
                    raise step

        stop = threading.Event()
        first = Flaky([RuntimeError("x"), psycopg.OperationalError("gone")])
        built = []

        def rebuild():
            worker = Flaky([])
            built.append(worker)
            if len(built) == 1:
                stop.set()
            return worker

        with (
            patch.object(systemd_backend, "BACKOFF", 0),
            patch.object(systemd_backend, "PERIOD", 0),
        ):
            first.plan = [RuntimeError("x"), "lost"]
            first.plan[1] = psycopg.OperationalError("gone")
            original = first.poll

            def poll():
                try:
                    original()
                except psycopg.OperationalError:
                    first.db.closed = True
                    raise

            first.poll = poll
            systemd_backend.poll_loop(first, stop, rebuild)
        self.assertEqual(first.polls, 2)
        self.assertEqual(len(built), 1)
