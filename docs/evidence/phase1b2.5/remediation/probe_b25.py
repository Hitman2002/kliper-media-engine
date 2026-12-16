"""Adversarial probes for 78debd5: unconfirmed bind and half-written adoption. Real PG roles, systemd twin."""
import json
from unittest.mock import patch
from uuid import uuid4
from test_systemd import SlotTests, Observation, Unavailable, kernel_boot


def R(name, **kw):
    print("PROBE", name, json.dumps(kw, default=str, sort_keys=True), flush=True)


class Probe(SlotTests):
    def snap(self):
        s = self.status()
        return {k: s.get(k) for k in ("observed_state", "quarantined", "runtime_generation", "desired_state", "reliable")}

    def stop_x6(self, tag):
        try:
            self.op("stop")
        except Exception as e:
            R(tag + ".stop_rejected", err=str(e).splitlines()[0])
        for _ in range(6):
            self.due() if hasattr(self, "due") else None
            self.worker.poll()
        with self.connect() as db:
            ops = [(r["action"], r["state"]) for r in db.execute("SELECT action,state FROM lifecycle.operations ORDER BY created_at")]
        R(tag + ".after_stop", **self.snap(), ops=ops, calls=self.system.calls, vacant=self.system.obs.vacant())

    def connect(self):
        from test_systemd import connect
        return connect(self.admin)

    def exit_process(self):
        o = self.system.obs
        self.system.obs = Observation(o.boot, o.invocation, exit_status=1)

    def lose_bind(self, reach_authority):
        self.op("start")
        real = self.broker.authority

        def drop(packet):
            if packet["stage"] == "bind":
                if reach_authority:
                    real(packet)
                raise Unavailable("lost")
            return real(packet)

        self.broker.authority = drop
        self.worker.poll()
        self.broker.authority = real

    def test_a_bind_never_reached_then_exit(self):
        self.lose_bind(False)
        self.exit_process()
        R("a.before_stop", **self.snap())
        self.stop_x6("a_bind_lost_before_authority_exit")

    def test_b_bind_recorded_reply_lost_then_exit(self):
        self.lose_bind(True)
        self.exit_process()
        self.stop_x6("b_bind_reply_lost_exit")

    def test_c_control_bind_lost_process_alive(self):
        self.lose_bind(False)
        self.stop_x6("c_control_alive")

    def test_d_adopt_recorded_broker_crashed_then_exit(self):
        self.op("start")
        real_w = self.broker.records.write

        def crash(name, value):
            if name == "fence":
                return real_w(name, value)
            raise Unavailable("broker died before record")

        with patch.object(self.broker.records, "write", side_effect=crash):
            self.worker.poll()  # dispatch, nothing recorded by broker
            self.worker.poll()  # adopt: authority records, broker dies again
        R("d.authority_records", n=len([p for p in (self.root / "a").iterdir()]), broker=sorted(p.name for p in (self.root / "b").iterdir()))
        self.exit_process()
        self.stop_x6("d_authority_only_record_exit")

    def test_e_control_no_record_then_exit(self):
        self.op("start")
        real_w = self.broker.records.write

        def crash(name, value):
            if name == "fence":
                return real_w(name, value)
            raise Unavailable("broker died before record")

        with patch.object(self.broker.records, "write", side_effect=crash):
            self.worker.poll()
        self.exit_process()
        self.stop_x6("e_control_no_record")


class Reboot(Probe):
    def test_f_bind_lost_then_guest_reboot(self):
        self.lose_bind(False)
        self.worker.close()
        boot = uuid4()
        self.system.obs = Observation(str(boot))
        p = patch("control_plane.worker.kernel_boot", return_value=boot)
        p.start()
        self.addCleanup(p.stop)
        self.register()
        self.stop_x6("f_bind_lost_reboot")
