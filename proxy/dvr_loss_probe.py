"""Run against an unmodified export of DVR 5df1335 on PYTHONPATH."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from dvr.catalog import Catalog
from dvr.proxy_store import ProxyStore, Rejected
from dvr.storage import Storage
from .coordinator import Generation
from .profile import Profile
from .delivery import canonical
from .timeline import RecorderEpoch


class EndContract(unittest.TestCase):
    def test_fragmented_losses(self):
        fixtures = Path(__file__).parent / "fixtures"
        wire = json.loads((fixtures / "wrap.json").read_bytes())
        with tempfile.TemporaryDirectory() as root:
            storage = Storage(root, 1 << 30, 0)
            catalog = Catalog(storage.catalog_path)
            self.addCleanup(catalog.close)
            store = ProxyStore(catalog, storage)
            sid = wire["opening"]["session"]
            catalog.db.execute(
                "INSERT INTO sessions (id,channel_id,state,created_us) VALUES (?,?,'recording',?)",
                (sid, "test-channel", 1767225600000000))
            catalog.db.execute("INSERT INTO timelines VALUES (?,0,?,?,'25/1')",
                               (sid, wire["start"]["utc_anchor_us"], wire["start"]["original_pts"]))
            opened = store.handle(wire["opening"])
            ep = RecorderEpoch.from_open(wire["start"], opened, Profile(backend="cpu"))
            clock = 0
            job = Generation(ep, attempts=1, timeout=1, clock=lambda: clock)
            store.handle(wire["running"])
            # One real pair survives but its ACK is lost. It must stay
            # readable even when its sequence is inside the mixed summary.
            ts = base64.b64decode((fixtures / "wrap.ts.b64").read_bytes())
            meta = json.loads((fixtures / "wrap.map.json").read_bytes())
            original = []
            for seq in range(1026):
                meta["sequence"] = seq
                raw = canonical(meta)
                job.outbox.publish(meta, raw, ts)
                header, raw, data = job.outbox.poll()
                reason = "rejected" if seq % 2 else "conflict"
                if seq == 1:
                    reason = "ack_timeout"
                    self.assertEqual(store.ingest_ack(raw, data)["status"], "stored")
                    clock += 1
                    self.assertIsNone(job.outbox.poll())
                else:
                    self.assertTrue(job.outbox.reject(header, reason))
                original.append([seq, seq + 1, reason])
            job.branch = Mock()
            job.branch.finish.return_value = dict(sequence=1025, failure=None, exit=0)
            end = json.loads(json.dumps(job.finish(0)))
            with self.assertRaisesRegex(Rejected, "invalid_status"):
                store.handle(dict(end, losses=original))
            self.assertEqual(store.generation(sid, 0)["state"], "RUNNING")
            self.assertEqual(store.handle(end)["state"], "COMPLETED")
            self.assertEqual(store.handle(end)["state"], "COMPLETED")
            self.assertEqual({n for a, b, _ in end["losses"] for n in range(a, b)},
                             set(range(1026)))
            self.assertLessEqual(len(end["losses"]), 128)
            self.assertEqual((end["dropped"], end["confirmed"]), (1026, 0))
            catalog.db.execute("UPDATE sessions SET state='completed', ended_us=? WHERE id=?",
                               (1767225610000000, sid))
            gaps = store.gaps(sid)
            self.assertEqual({n for g in gaps for n in range(g["from_sequence"], g["to_sequence"])},
                             set(range(1026)) - {1})
            self.assertEqual(store.status(store.row(sid, 0, 1)), "READY")
            self.assertTrue(any(a <= 1 < b and reason == "mixed" for a, b, reason in end["losses"]))
            self.assertEqual(store.proof(store.generation(sid, 0)), "LOSSES_REPORTED")
            self.assertFalse(store.complete(sid))
