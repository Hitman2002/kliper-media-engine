#!/usr/bin/env python3
"""LAB-0A guest operations, run on the guest console only. Default: print a plan and change nothing.

  guest_ops.py apply            install the LAB-0A socket and proxy units and load the nft table
  guest_ops.py identity-add     add the single monitor entry (digest only) to tokens.json, restart kliper-api only
  guest_ops.py identity-remove  remove that entry, restart kliper-api only
  guest_ops.py rollback         remove everything this package owns (emergency closure: no approval is needed)
  guest_ops.py status           read-only: what of the package exists

Changes need --apply. apply and identity-add also need LAB0A_ATTEMPT_ID (the attempt), LAB0A_APPROVAL_REF (the written
approval) and LAB0A_PACKAGE_SHA (SHA-256 of the SHA256SUMS of the reviewed package). rollback and identity-remove need
only --apply and root: closing access is never gated by an approval.

Rules that make an interrupted or repeated run safe:
  * Every step looks at the real state and is idempotent; running a command again continues or does nothing.
  * The baseline of an attempt (ruleset, listeners, tokens.json) is written once (O_EXCL) and never overwritten.
  * Objects are ours only if they carry the marker (units) or the reserved name (nft table). A foreign object of the same
    name stops everything before any change, and rollback never deletes a unit without the marker.
  * Files are replaced atomically (temporary file in the same directory, fsync, rename, fsync of the directory).
  * An exit code of 0 is not proof of closure: rollback prints the comparison with the baseline and the owner records
    the evidence separately.
Tests use LAB0A_ROOT (a prefix for every path) together with LAB0A_SHIM_DIR (the only directory searched for commands).
"""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

MARKER = "# kliper-lab0a-package"
TABLE = "kliper_lab0a"
ACTOR = "clipper-lab0"
ROLE = "monitor"
UNITS = ("kliper-lab0a-proxy.socket", "kliper-lab0a-proxy.service")
HERE = Path(__file__).resolve().parent
TEST = "LAB0A_ROOT" in os.environ
ROOT = Path(os.environ.get("LAB0A_ROOT", "/"))
LIMIT = os.environ.get("LAB0A_INTERRUPT_AFTER")
state = {"points": 0}


def path(name):
    return ROOT / str(name).lstrip("/")


STATE_DIR = path("/var/lib/kliper-lab0a")
UNIT_DIR = path("/etc/systemd/system")


def stop(code, message):
    print(message, file=sys.stderr)
    sys.exit(code)


def point():
    """A mutation just completed. Tests stop here to prove the next run recovers."""
    state["points"] += 1
    if LIMIT is not None and state["points"] >= int(LIMIT):
        stop(75, f"interrupted after mutation {state['points']} (test)")


def sha256(data):
    return hashlib.sha256(
        data if isinstance(data, bytes) else data.encode()
    ).hexdigest()


def run(*command, check=True):
    result = subprocess.run(command, capture_output=True, text=True)
    if check and result.returncode != 0:
        stop(7, f"{' '.join(command)} failed: {result.stderr.strip()[:200]}")
    return result


def atomic_write(target, data, mode=0o644):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode())
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, target)
    directory = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    point()


def write_once(target, data):
    """The baseline: created exclusively, never overwritten. Returns False if it already exists."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode())
        handle.flush()
        os.fsync(handle.fileno())
    point()
    return True


def numbered(directory, name, data):
    """Evidence captured by a later run gets a new number; earlier captures are never replaced."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    number = 1
    while not write_once(directory / f"{name}.{number}", data):
        number += 1


def journal(attempt, line):
    directory = STATE_DIR / "attempts" / attempt
    directory.mkdir(parents=True, exist_ok=True)
    with open(directory / "journal", "a") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    point()


def journal_has(attempt, line):
    file = STATE_DIR / "attempts" / attempt / "journal"
    return file.exists() and line in file.read_text().splitlines()


def attempt_id():
    value = os.environ.get("LAB0A_ATTEMPT_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9._-]{8,64}", value):
        stop(
            2,
            "LAB0A_ATTEMPT_ID (8-64 characters of A-Z a-z 0-9 . _ -) names this attempt",
        )
    return value


def package_sha():
    return sha256((HERE / "SHA256SUMS").read_bytes())


def authorize(arguments, approval):
    """--apply and root always; the approval, the package hash and the attempt only for changes that open access."""
    if "--apply" not in arguments:
        return False
    if not TEST:
        if os.geteuid() != 0:
            stop(2, "run as root on the guest console")
    else:
        shim = os.environ.get("LAB0A_SHIM_DIR")
        if not shim:
            stop(
                2,
                "LAB0A_ROOT needs LAB0A_SHIM_DIR: real commands are never reachable in a test",
            )
        os.environ["PATH"] = shim
    if approval:
        if not os.environ.get("LAB0A_APPROVAL_REF"):
            stop(2, "LAB0A_APPROVAL_REF (the written approval) is required")
        if os.environ.get("LAB0A_PACKAGE_SHA") != package_sha():
            stop(3, "LAB0A_PACKAGE_SHA is not the SHA-256 of this package's SHA256SUMS")
    return True


def verify_package():
    for line in (HERE / "SHA256SUMS").read_text().splitlines():
        digest, _, name = line.partition("  ")
        if sha256((HERE / name).read_bytes()) != digest:
            stop(3, f"package file differs from SHA256SUMS: {name}")


def ruleset():
    return run("nft", "list", "ruleset").stdout


def table_present():
    return f"table inet {TABLE}" in ruleset()


def foreign(attempt):
    """Anything of the reserved names that this attempt did not begin."""
    found = []
    for name in UNITS:
        unit = UNIT_DIR / name
        if unit.exists() and MARKER not in unit.read_text():
            found.append(f"{unit} exists and is not a LAB-0A package unit")
    if (
        table_present()
        and not journal_has(attempt, "rules:begin")
        and not owned_elsewhere()
    ):
        found.append(f"nft table {TABLE} exists and is not from this package")
    return found


def owned_elsewhere():
    """A table is ours if any attempt began loading it (an earlier attempt that was interrupted)."""
    base = STATE_DIR / "attempts"
    return base.exists() and any(
        "rules:begin" in (d / "journal").read_text()
        for d in base.iterdir()
        if (d / "journal").exists()
    )


def tokens_load(file):
    data = json.loads(Path(file).read_text())
    items = data if isinstance(data, list) else data["tokens"]
    return data, items


def tokens_store(file, data, items):
    document = items if isinstance(data, list) else {**data, "tokens": items}
    atomic_write(file, json.dumps(document, indent=2) + "\n", 0o600)


def cmd_apply(attempt):
    verify_package()
    problems = foreign(attempt)
    if problems:
        stop(4, "STOP, nothing changed: " + "; ".join(problems))
    base = STATE_DIR / "attempts" / attempt / "baseline"
    write_once(base / "ruleset.before", ruleset())
    write_once(base / "ss.before", run("ss", "-ltn").stdout)
    journal(attempt, "apply:begin")
    for name in UNITS:
        text = (HERE / name).read_text()
        target = UNIT_DIR / name
        if not target.exists() or target.read_text() != text:
            atomic_write(target, text, 0o644)
    run("nft", "-c", "-f", str(HERE / "guest-rules.nftconf"))
    if not journal_has(attempt, "rules:begin"):
        journal(attempt, "rules:begin")
    run("nft", "-f", str(HERE / "guest-rules.load.nftconf"))
    point()
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", UNITS[0])
    point()
    numbered(base.parent, "ss.after-apply", run("ss", "-ltn").stdout)
    journal(attempt, "apply:complete")
    print("applied; record the listeners and the rules as evidence")


def entry_digest():
    file = os.environ.get("LAB0A_DIGEST_FILE", "")
    value = Path(file).read_text().strip() if file else ""
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        stop(
            2,
            "LAB0A_DIGEST_FILE must hold only a 64-character lowercase SHA-256 digest",
        )
    return value


def tokens_path():
    value = os.environ.get("LAB0A_TOKENS_JSON", "")
    if not value or not Path(path(value)).is_file():
        stop(2, "LAB0A_TOKENS_JSON must name the existing tokens.json")
    return path(value)


def cmd_identity_add(attempt):
    digest = entry_digest()
    file = tokens_path()
    data, items = tokens_load(file)
    existing = [e for e in items if isinstance(e, dict) and e.get("actor") == ACTOR]
    if any(
        isinstance(e, dict) and e.get("digest") == digest and e.get("actor") != ACTOR
        for e in items
    ):
        stop(4, "STOP, nothing changed: the digest belongs to another actor")
    if existing and not (
        len(existing) == 1
        and existing[0].get("digest") == digest
        and existing[0].get("role") == ROLE
    ):
        stop(
            4,
            f"STOP, nothing changed: an entry for {ACTOR} exists and is not exactly this one",
        )
    write_once(
        STATE_DIR / "attempts" / attempt / "baseline" / "tokens.before",
        file.read_bytes(),
    )
    if not existing:
        tokens_store(
            file, data, items + [{"actor": ACTOR, "role": ROLE, "digest": digest}]
        )
        journal(attempt, "identity:written")
    if not journal_has(attempt, "identity:restarted") or not existing:
        run("systemctl", "restart", "kliper-api.service")
        point()
        journal(attempt, "identity:restarted")
    print("identity present; only kliper-api was restarted")


def cmd_identity_remove(attempt):
    file = tokens_path()
    data, items = tokens_load(file)
    kept = [e for e in items if not (isinstance(e, dict) and e.get("actor") == ACTOR)]
    changed = len(kept) != len(items)
    if changed:
        write_once(
            STATE_DIR / "attempts" / attempt / "baseline" / "tokens.before-removal",
            file.read_bytes(),
        )
        tokens_store(file, data, kept)
        journal(attempt, "identity-remove:written")
    if changed or (
        journal_has(attempt, "identity-remove:written")
        and not journal_has(attempt, "identity-remove:restarted")
    ):
        run("systemctl", "restart", "kliper-api.service")
        point()
        journal(attempt, "identity-remove:restarted")
    print("identity absent; only kliper-api was restarted when something changed")


def cmd_rollback(attempt):
    left = []
    run("systemctl", "disable", "--now", *UNITS, check=False)
    point()
    for name in UNITS:
        unit = UNIT_DIR / name
        if unit.exists():
            if MARKER in unit.read_text():
                unit.unlink()
                point()
            else:
                left.append(f"{unit} is not a package unit and was left alone")
    run("systemctl", "daemon-reload")
    if table_present():
        run("nft", "delete", "table", "inet", TABLE)
        point()
    if os.environ.get("LAB0A_TOKENS_JSON"):
        cmd_identity_remove(attempt)
    directory = STATE_DIR / "attempts" / attempt
    now = ruleset()
    numbered(directory, "ruleset.after-rollback", now)
    numbered(directory, "ss.after-rollback", run("ss", "-ltn").stdout)
    journal(attempt, "rollback:complete")
    before = directory / "baseline" / "ruleset.before"
    if before.exists():
        same = "\n".join(
            line.strip() for line in before.read_text().strip().splitlines()
        ) == "\n".join(line.strip() for line in now.strip().splitlines())
        print(
            "BASELINE-EQUAL"
            if same
            else "RESIDUAL: the ruleset differs from the baseline of this attempt"
        )
        if not same:
            left.append("ruleset differs from the baseline")
    else:
        print("NO-BASELINE: nothing to compare with; capture the evidence by hand")
    for line in left:
        print(line, file=sys.stderr)
    return 6 if left else 0


def cmd_status():
    print(json.dumps({
        "units": {n: (UNIT_DIR / n).exists() and MARKER in (UNIT_DIR / n).read_text() for n in UNITS},
        "table": table_present(),
    }))  # fmt: skip


PLANS = {
    "apply": "install kliper-lab0a-proxy.socket/.service, load nft table kliper_lab0a, start the socket",
    "identity-add": f"add the {ACTOR} ({ROLE}) entry with a digest to tokens.json, restart kliper-api only",
    "identity-remove": f"remove the {ACTOR} entry from tokens.json, restart kliper-api only",
    "rollback": "stop and remove the package units and the nft table, remove the identity if tokens.json is named",
    "status": "show what of the package exists",
}


def main(arguments):
    if not arguments or arguments[0] not in PLANS:
        stop(2, "usage: guest_ops.py " + "|".join(PLANS) + " [--apply]")
    command = arguments[0]
    if command == "status":
        if TEST:
            os.environ["PATH"] = os.environ.get("LAB0A_SHIM_DIR", "")
        return cmd_status() or 0
    approval = command in ("apply", "identity-add")
    if not authorize(arguments, approval):
        print(f"PLAN (nothing changed): {PLANS[command]}.")
        print(
            "Add --apply"
            + (
                " with LAB0A_APPROVAL_REF, LAB0A_PACKAGE_SHA and LAB0A_ATTEMPT_ID"
                if approval
                else ""
            )
            + " to execute."
        )
        return 0
    attempt = (
        attempt_id() if approval else os.environ.get("LAB0A_ATTEMPT_ID") or "emergency"
    )
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", attempt):
        stop(2, "invalid LAB0A_ATTEMPT_ID")
    handler = {
        "apply": cmd_apply,
        "identity-add": cmd_identity_add,
        "identity-remove": cmd_identity_remove,
        "rollback": cmd_rollback,
    }[command]
    code = handler(attempt) or 0
    if TEST:
        print(f"POINTS {state['points']}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
