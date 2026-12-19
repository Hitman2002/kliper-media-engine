import test_systemd as ts
from dataclasses import replace
from uuid import uuid4


class Recorded(ts.SlotTests):
    def test_recorded(self):
        for name in ("same", "replaced"):
            if name == "replaced":
                self.fresh()
            self.torn_start(ts.Unavailable("unit changed while sampled"))
            if name == "replaced":
                self.system.obs = replace(self.system.obs, invocation=str(uuid4()), pid=678)
            self.worker.poll()
            s = self.status()
            print(name, "start_job recorded ->", s["observed_state"], "quarantined", s["quarantined"], flush=True)
