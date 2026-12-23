"""Reproduces the LAB321 findings N1-N5 against a given tree. Synthetic data only; nothing is sent or changed.

usage: python3 -I repro_n1_n5.py TREE_ROOT      (a checkout or an archive of the package at some commit)
"""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import sys

root = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location(
    "lab0a", root / "lab/network/lab0a/lab0a.py"
)
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
template = json.loads(
    (root / "docs/integration/clipper-lab0/manifest.template.json").read_text()
)
UID = (
    "5b0e1d1a-6c0e-4f6f-9a43-" + "6b7e0c2f1a01"
)  # synthetic; split so that no full UUID is published
new = hasattr(lab, "consent_digest")


def out(finding, case, accepted, expected_accepted):
    print(
        json.dumps(
            {
                "finding": finding,
                "case": case,
                "accepted": accepted,
                "should_be_accepted": expected_accepted,
                "defect": accepted != expected_accepted,
            }
        )
    )


def manifest():
    m = copy.deepcopy(template)
    e = m["engine"]
    e["package_sha256_installed"] = e["package_sha256_expected"]
    for entry in e["files_installed"].values():
        entry["installed"] = entry["expected"]
    e.update(disk_sha256_before="b" * 64, auto_recovery=False)
    m["clipper"] = {
        "version": "1",
        "commit": "0" * 40,
        "build_artifact_sha256": "c" * 64,
        "probe_sha256": "f" * 64,
        "client_config_sha256": "e" * 64,
    }
    m["probe"].update(sha256="f" * 64, repo_commit="1" * 40)
    m["slot01"].update(id8=UID[:8], uuid_sha256=lab.sha256(UID) if new else None)
    m["window"].update(start_utc="2026-12-30T10:00:00Z", end_utc="2026-12-30T11:00:00Z")
    m["rotation"] = {
        "sec_inc_lab_1_done_before_network": True,
        "done_at_utc": "2026-12-30T09:40:00Z",
        "network_enabled_at_utc": None,
    }
    m["package"] = {
        "git_commit": "2" * 40,
        "inventory_sha256": "3" * 64,
        "approval_ref": "A-1",
    }
    m["identity_confirmed_by"] = {"engine": "c-person", "clipper": "e-person"}
    return m


def check(m, stage=None):
    kwargs = {"now": "2026-12-30T12:00:00Z"} if new else {}
    if new and stage:
        kwargs["stage"] = stage
    try:
        return not lab.problems_manifest(m, **kwargs)
    except Exception as error:  # an exception is a defect of its own
        print(json.dumps({"exception": type(error).__name__}))
        return None


def sign(m, **times):
    if not new:
        m["signed_off_by"] = {"engine": "engine-side", "clipper": "clipper-side"}
        return m
    m["identity_confirmed_by"] = {"engine": "clipper-p", "clipper": "engine-p"}
    digest = lab.consent_digest(m)
    m["signed_off_by"] = {
        s: {
            "signer": s + "-p",
            "signed_at_utc": times.get(s, "2026-12-30T09:50:00Z"),
            "statement_sha256": digest,
        }
        for s in ("engine", "clipper")
    }
    return m


# N1: a manifest signed BEFORE the network exists must be acceptable; the network time must be a real event
signed_before_network = sign(manifest())
out(
    "N1",
    "signed before the network, network time still empty",
    check(signed_before_network, "consent"),
    True,
)
future = sign(manifest())
future["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
out(
    "N1",
    "a planned network time written as an event that has not happened (now is 09:30)",
    (
        not lab.problems_manifest(
            future, now="2026-12-30T09:30:00Z", **({"stage": "record"} if new else {})
        )
    )
    if new
    else (not lab.problems_manifest(future)),
    False,
)
unsigned = manifest()
unsigned["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
out(
    "N1",
    "a complete document without signatures",
    check(unsigned, "draft" if new else None),
    False if new else False,
)
# N2
for name, mutate in (
    (
        "phases 15/20/15/10",
        lambda m: m["window"]["phases_minutes"].update(communication=20, monitoring=15),
    ),
    (
        "two different probe digests",
        lambda m: m["clipper"].update(probe_sha256="1" * 64),
    ),
    ("signature is only a name", None),
):
    m = sign(manifest())
    m["rotation"]["network_enabled_at_utc"] = "2026-12-30T10:05:00Z"
    m["record"] = {"closed_at_utc": "2026-12-30T10:55:00Z"}
    if mutate:
        mutate(m)
    else:
        m["signed_off_by"] = {"engine": "x", "clipper": "y"}
    out("N2", name, check(m, "record"), False)
# N4: the acceptance gate used by the command line (`check closure FILE`)
with tempfile.TemporaryDirectory() as tmp:
    bare = Path(tmp) / "closure.json"
    bare.write_text(
        json.dumps(
            {
                k: True
                for k in (
                    "a_entry_removed_and_old_token_401",
                    "b_nic_none_and_18181_free",
                    "c_units_and_rules_removed_ruleset_equal",
                    "d_clipper_destroyed_token_file",
                    "e_disk_hash_after_recorded",
                    "f_closure_time_recorded",
                )
            }
        )
    )
    rc = subprocess.run(
        [
            sys.executable,
            "-I",
            str(root / "lab/network/lab0a/lab0a.py"),
            "check",
            "closure",
            str(bare),
        ],
        capture_output=True,
    ).returncode
    out(
        "N4",
        "closure.json with six booleans set to true: no order, no times, no evidence hashes, no revocation report",
        rc == 0,
        False,
    )
    if new:
        record = {
            "steps": {
                n: {
                    "at_utc": f"2026-12-30T10:5{i % 10}:00Z",
                    "evidence_sha256": "a" * 64,
                }
                for i, n in enumerate(lab.CLOSURE_ORDER)
            },
            "revocation": None,
            "closed_at_utc": "2026-12-30T10:59:59Z",
        }
        out(
            "N4",
            "ordered steps with evidence but the revocation is unproven (must be an incident)",
            not lab.problems_closure_record(record, now="2026-12-30T12:00:00Z"),
            False,
        )

# N3 (static facts about the scripts) and N5 (what the inventory covers)
rendered = root / "docs/integration/clipper-lab0/network-package/rendered"
apply_text = (rendered / "guest-apply.sh").read_text()
ops = rendered / "guest_ops.py"
print(
    json.dumps(
        {
            "finding": "N3",
            "fixed_baseline_names_overwritten_on_rerun": "/root/lab0a-ruleset.before"
            in apply_text,
            "baseline_written_exclusively": ops.exists()
            and "O_EXCL" in ops.read_text(),
            "ownership_marker": ops.exists()
            and "kliper-lab0a-package" in ops.read_text(),
            "errors_ignored_with_or_true": "|| true"
            in (rendered / "guest-rollback.sh").read_text(),
        }
    )
)
listed = (
    (root / "docs/integration/clipper-lab0/network-package/PACKAGE-SHA256SUMS")
    .read_text()
    .split("\n")
)
delivered = [
    p
    for p in (root / "docs/integration/clipper-lab0/network-package").rglob("*")
    if p.is_file() and p.name != "PACKAGE-SHA256SUMS"
]
print(
    json.dumps(
        {
            "finding": "N5",
            "files_covered_by_PACKAGE-SHA256SUMS": len(
                [line for line in listed if line]
            ),
            "package_files_delivered": len(delivered),
            "operational_documents_covered": all(
                any(
                    ("network-package/" + n) in line or line.endswith(n)
                    for line in listed
                )
                for n in ("07-zajednicki-runbook.md", "08-b2-b6-preduslovi.md")
            ),
            "has_export_check": hasattr(lab, "problems_export"),
            "has_uuid_binding": hasattr(lab, "problems_identity_binding"),
        }
    )
)
