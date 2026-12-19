"""Run from a checkout root: the reviewer's overlapping-reasons case, COMPLETED and FAILED,
including a reopened database. Prints what the second (contradicting) end did."""
import sys, unittest
from dvr.catalog import Catalog, Conflict
from dvr.proxy_store import ProxyStore
from dvr.tests import test_phase232 as t


class R(t.EndMessageTest):
    def run_case(self, status):
        self.start_generation()
        def msg(second):
            m = self.end(0); m["status"] = status
            if status == "FAILED": m.update(confirmed_end=False, failure="encoder_died")
            m["losses"] = [[0, 2, "rejected"], [1, 3, second]]
            return m
        self.store.handle(msg("conflict"))
        for label, store in (("same db", self.store), ("reopened", ProxyStore(Catalog(self.storage.catalog_path), self.storage))):
            try:
                store.handle(msg("ack_timeout")); out = "ACCEPTED (bug)"
            except Conflict as e:
                out = "Conflict " + e.code
            print(status, label, out, [(r["seq_from"], r["seq_to"], r["reason"]) for r in store.losses(self.sid)])
    def test_completed(self): self.run_case("COMPLETED")
    def test_failed(self): self.run_case("FAILED")

for n in [n for n in dir(t.EndMessageTest) if n.startswith("test_") and n not in ("test_completed", "test_failed")]:
    setattr(R, n, None)
if __name__ == "__main__":
    s = unittest.TestSuite([R("test_completed"), R("test_failed")])
    unittest.TextTestRunner(stream=open("/dev/null", "w")).run(s)
