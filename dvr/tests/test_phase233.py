"""Phase 2B.3.3: a final report is accepted once (B3 end idempotency)."""

import threading
import unittest

from dvr.catalog import Catalog, Conflict
from dvr.proxy_store import (
    LOSS_RANGES,
    MAX_END_LOSSES,
    ProxyStore,
    end_digest,
    reported_losses,
)
from dvr.tests import test_phase232


class EndIdempotencyTest(test_phase232.EndMessageTest):
    """Reuses the setup helpers of EndMessageTest (its own tests are not rerun
    here: they are removed below)."""

    def snapshot(self):
        return (
            dict(self.store.generation(self.sid, self.g)),
            [dict(r) for r in self.store.losses(self.sid)],
        )

    def finish(self, status, message):
        self.store.handle(message)
        self.assertEqual(self.state(), status)

    def message(self, status, reason="branch_limit", count=3):
        if not hasattr(self, "base"):
            self.start_generation()
        m = self.end(count)
        m["status"] = status
        if status == "FAILED":
            m.update(confirmed_end=False, failure="encoder_died")
        m["losses"] = [[a, b, reason] for a, b, _ in m["losses"]]
        return m

    def check_repeat(self, status):
        original = self.message(status)
        self.finish(status, original)
        before = self.snapshot()
        # Identical: accepted again, nothing rewritten.
        self.assertEqual(self.store.handle(dict(original))["state"], status)
        self.assertEqual(self.snapshot(), before)
        # Another reason, another coverage, a missing or an extra range.
        other_reason = self.message(status, reason="stopped")
        other_cover = dict(
            original, losses=[[0, 1, "branch_limit"], [2, 5, "branch_limit"]]
        )
        fewer = dict(original, losses=original["losses"][:-1])
        more = dict(original, losses=original["losses"] + [[90, 91, "branch_limit"]])
        empty = dict(original, losses=[])
        for name, bad in (
            ("reason", other_reason),
            ("coverage", other_cover),
            ("fewer", fewer),
            ("more", more),
            ("empty", empty),
        ):
            with self.subTest(status=status, change=name):
                with self.assertRaisesRegex(Conflict, "generation_already_finished"):
                    self.store.handle(bad)
                self.assertEqual(self.snapshot(), before)  # state, lease, losses
        return original, before

    def test_completed_repeat_is_idempotent_and_contradiction_conflicts(self):
        self.check_repeat("COMPLETED")

    def test_failed_repeat_is_idempotent_and_contradiction_conflicts(self):
        self.check_repeat("FAILED")

    def test_message_order_does_not_matter(self):
        original = self.message("COMPLETED", count=5)
        self.finish("COMPLETED", original)
        before = self.snapshot()
        shuffled = dict(original, losses=list(reversed(original["losses"])))
        self.store.handle(shuffled)
        self.assertEqual(self.snapshot(), before)

    def test_identity_survives_reopening_the_database(self):
        original, before = self.check_repeat("COMPLETED")
        reopened = Catalog(self.storage.catalog_path)
        self.addCleanup(reopened.close)
        store = ProxyStore(reopened, self.storage)
        self.assertEqual(store.handle(dict(original))["state"], "COMPLETED")
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            store.handle(self.message("COMPLETED", reason="stopped"))
        self.assertEqual([dict(r) for r in store.losses(self.sid)], before[1])

    def test_identity_is_independent_of_the_128_range_summary(self):
        """Two 1024-range reports can compact to the same 128 stored ranges;
        they are still different reports."""
        self.start_generation()
        first = self.end(MAX_END_LOSSES, spacing=2)
        self.store.handle(first)
        stored = self.snapshot()
        self.assertLessEqual(len(stored[1]), LOSS_RANGES)
        # Same sequences but one reason differs deep inside the list.
        changed = dict(first, losses=[list(x) for x in first["losses"]])
        changed["losses"][500][2] = "stopped"
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            self.store.handle(changed)
        self.assertEqual(self.snapshot(), stored)
        # A range moved by one sequence: the same summary, another report.
        shifted = dict(first, losses=[list(x) for x in first["losses"]])
        shifted["losses"][10] = [21, 22, "branch_limit"]  # was [20, 21]
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            self.store.handle(shifted)
        self.assertEqual(self.snapshot(), stored)
        self.assertEqual(self.store.handle(dict(first))["state"], "COMPLETED")
        self.assertEqual(self.snapshot(), stored)

    def test_a_finished_generation_without_digest_accepts_only_a_report_without_losses(
        self,
    ):
        self.start_generation()
        plain = self.end(0)
        self.store.handle(plain)
        self.catalog.db.execute("UPDATE proxy_generations SET end_digest=NULL")
        self.assertEqual(self.store.handle(dict(plain))["state"], "COMPLETED")
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            self.store.handle(self.end(2))
        self.assertEqual(self.store.losses(self.sid), [])

    def overlap(self, status, second):
        m = self.message(status)
        m["losses"] = [[0, 2, "rejected"], [1, 3, second]]
        return m

    def check_overlap(self):
        """The reviewer's case: both used to become [0, 3, mixed]."""
        status = self.STATUS
        if True:
            if True:
                original = self.overlap(status, "conflict")
                self.finish(status, original)
                before = self.snapshot()
                self.assertEqual(before[1][0]["reason"], "mixed")
                self.store.handle(dict(original))  # identical: idempotent
                self.assertEqual(self.snapshot(), before)
                reopened = Catalog(self.storage.catalog_path)
                self.addCleanup(reopened.close)
                store = ProxyStore(reopened, self.storage)
                for stores in (self.store, store):  # also after reopening
                    with self.assertRaisesRegex(
                        Conflict, "generation_already_finished"
                    ):
                        stores.handle(self.overlap(status, "ack_timeout"))
                    stores.handle(dict(original))
                self.assertEqual(self.snapshot(), before)

    STATUS = "COMPLETED"

    def test_overlap_identity_completed(self):
        self.STATUS = "COMPLETED"
        self.check_overlap()

    def test_overlap_identity_failed(self):
        self.STATUS = "FAILED"
        self.check_overlap()

    def test_a_digest_written_by_the_previous_version_is_still_honoured(self):
        original = self.overlap("COMPLETED", "conflict")
        self.finish("COMPLETED", original)
        row = self.store.generation(self.sid, self.g)
        values = (
            row["state"], row["last_sequence"], row["dropped"], row["last_range"],
            row["exit_code"], row["failure"], row["confirmed_end"],
        )  # fmt: skip
        reported = reported_losses(
            [(a, b, why, None, None) for a, b, why in original["losses"]]
        )
        old = end_digest(values, reported, version=1)
        self.catalog.db.execute("UPDATE proxy_generations SET end_digest=?", (old,))
        before = self.snapshot()
        self.store.handle(dict(original))  # the same report: idempotent
        # Not invented: a report that differs outside the lost detail conflicts.
        with self.assertRaisesRegex(Conflict, "generation_already_finished"):
            self.store.handle(dict(original, losses=[[0, 2, "rejected"]]))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(
            self.store.generation(self.sid, self.g)["end_digest"], old
        )  # nothing rewritten

    def test_the_digest_does_not_depend_on_order_or_duplicates(self):
        a = reported_losses([(5, 6, "x", None, None), (0, 2, "y", None, None)])
        b = reported_losses(
            [(0, 2, "y", None, None), (5, 6, "x", None, None), (5, 6, "x", None, None)]
        )
        self.assertEqual(a, b)

    def test_an_unknown_generation_may_still_become_definite(self):
        self.start_generation()
        self.store.finish_generation(self.sid, self.g, status="UNKNOWN")
        self.store.handle(self.message("COMPLETED"))
        self.assertEqual(self.state(), "COMPLETED")

    def test_concurrent_contradicting_end_messages_accept_exactly_one(self):
        self.start_generation()
        stores = []
        for _ in range(6):
            c = Catalog(self.storage.catalog_path)
            self.addCleanup(c.close)
            stores.append(ProxyStore(c, self.storage))
        messages = [
            self.message("COMPLETED", reason=r)
            for r in ("branch_limit", "stopped", "coalesced")
        ] * 2
        results, barrier = [], threading.Barrier(len(stores))

        def run(store, message):
            barrier.wait()
            try:
                store.handle(dict(message))
                results.append(("ok", message["losses"][0][2]))
            except Conflict as e:
                results.append(("conflict", e.code))

        threads = [threading.Thread(target=run, args=a) for a in zip(stores, messages)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        accepted = {r[1] for r in results if r[0] == "ok"}
        self.assertEqual(len(accepted), 1, results)  # one report, repeated or not
        winner = accepted.pop()
        self.assertEqual({r["reason"] for r in self.store.losses(self.sid)}, {winner})
        self.assertEqual(self.state(), "COMPLETED")


# The inherited tests belong to 2B.3.2 (a non-callable is not collected).
for _name in [n for n in dir(test_phase232.EndMessageTest) if n.startswith("test_")]:
    setattr(EndIdempotencyTest, _name, None)

if __name__ == "__main__":
    unittest.main()
