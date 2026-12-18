"""Static review checks. Never apply systemd, polkit or networking files."""

import csv
import json
from pathlib import Path
import unittest

LAB = Path(__file__).resolve().parents[2] / "lab" / "review"


class LabReviewTests(unittest.TestCase):
    def test_review_only_contract(self):
        artifact = json.loads((LAB / "artifact.json").read_text())
        self.assertEqual(artifact["decision"], "NO-GO")
        broker = json.loads((LAB / "broker.json").read_text())
        self.assertEqual(broker["modes"], {"start": "fail", "stop": "replace"})
        self.assertNotIn("job_mode", broker["fields"])
        unit = (LAB / "kliper-gw@.service").read_text()
        for required in (
            "Restart=no",
            "RootDirectory=/opt/kliper-lab/alpine",
            "NetworkNamespacePath=",
            "NoNewPrivileges=yes",
            "KillMode=mixed\n",
        ):
            self.assertIn(required, unit)
        self.assertNotIn("[Install]", unit)

    def test_slot_routing(self):
        rows = list(csv.DictReader((LAB / "inventory.csv").read_text().splitlines()))
        self.assertEqual(len(rows), 10)
        ingest = (LAB / "mtx.nft").read_text()
        media = (LAB / "mediamtx.yml.in").read_text()
        for field in rows[0]:
            self.assertEqual(len({row[field] for row in rows}), 10)
        for slot, row in enumerate(rows, 1):
            self.assertEqual(int(row["local_udp"]), 12019 + slot)
            ip = row["gateway_ip"].split("/")[0]
            self.assertIn(
                f'iifname "{row["mtx_link"]}" ip saddr {ip} ip daddr 10.63.1.1 udp dport 8890 accept',
                ingest,
            )
            self.assertIn(f"ips: [{ip}/32]", media)
            self.assertIn(f"path: {row['path']}\n", media)
        sample = json.loads((LAB / "gateway-01.json").read_text())
        self.assertFalse(sample["file_sink_enabled"])
        self.assertEqual(sample["media_sink"]["path"], rows[0]["path"])

    def test_offline_slot_one(self):
        import subprocess
        import sys
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(LAB / "render.py"), "scratch"],
                cwd=temp,
                check=True,
            )
            out = Path(temp) / "scratch"
            units = list(out.glob("*.service"))
            self.assertEqual(len(units), 10)
            self.assertEqual(len(list(out.glob("kliper-gw*"))), 1)
            self.assertIn(
                "ReadWritePaths=/run/kl-broker",
                (out / "kliper-broker.service").read_text(),
            )
            self.assertNotIn("ch02", (out / "mediamtx.yml.in").read_text())
            self.assertNotIn("m02", (out / "mtx.nft").read_text())
            self.assertNotIn("ch02", (out / "tmpfiles.conf").read_text())
            self.assertIn(
                'unit === "kliper-gw@01.service"',
                (out / "10-kliper-lab.rules").read_text(),
            )
            for unit in units:
                self.assertIn("ProtectSystem=strict", unit.read_text())
                self.assertNotIn("[Install]", unit.read_text())
                self.assertNotIn("Wants=", unit.read_text())

    def test_privilege_bits(self):
        from tempfile import TemporaryDirectory
        from lab.review.artifact_check import inventory, descriptor

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            group = root / "group"
            group.mkdir()
            group.chmod(0o2755)
            self.assertTrue(inventory(root))
            file = root / "binary"
            file.write_bytes(b"x")
            for mode in (0o4755, 0o2755, 0o777):
                file.chmod(mode)
                with self.assertRaises(ValueError):
                    inventory(root)
            with self.assertRaises(ValueError):
                descriptor(root, {"digest": "sha256:../bad"})
