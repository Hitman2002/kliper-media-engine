"""Real SQL roles and wire protocol, fake system manager only. Never use the host bus."""

from dataclasses import replace
from pathlib import Path
import os
import socket
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4, UUID

import psycopg
from psycopg.types.json import Jsonb
from test_api import DatabaseFixture, API, auth
from control_plane.database import connect
from control_plane.manifest import Records
from control_plane.process_backend import Target, BackendError
from control_plane.simulation import SimulatedBackend
from control_plane.persistent_simulation import DiskSimulation
from control_plane.worker import Worker, kernel_boot
from control_plane.systemd_backend import SystemdBackend, publish, PERIOD
from control_plane.slot_authority import Authority, Ledger, Observation
from control_plane.unit_broker import Broker
from control_plane.lab_service import peer, receive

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
        self.backend = SystemdBackend(self.broker.handle, lambda config: None, TEMPLATE)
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
        self.worker.close()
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
        self.worker.close()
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
        self.worker.close()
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
        self.worker.close()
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
        self.worker.close()
        self.assertFalse(self.status()["reliable"])

    def test_job_change_at_fence(self):
        self.op("start")
        write = self.broker.records.write

        def change(name, value):
            write(name, value)
            self.system.obs = replace(self.system.obs, pending=17)

        with patch.object(self.broker.records, "write", side_effect=change):
            self.worker.poll()
        self.assertEqual(self.system.calls, [])
        self.assertTrue(self.status()["quarantined"])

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
        from control_plane.systemd_slot import SystemdSlot
        from unittest.mock import Mock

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
