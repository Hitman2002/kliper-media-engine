#!/usr/bin/env python3
"""LAB-0A guest operations, run on the guest console only. Default: print a plan and change nothing.

  guest_ops.py apply            install the LAB-0A socket and proxy units and load the nft table
  guest_ops.py identity-add     add the single monitor entry (digest only) to tokens.json, restart kliper-api only
  guest_ops.py identity-remove  remove that entry, restart kliper-api only
  guest_ops.py rollback         remove everything this package owns (emergency closure: no approval is needed)
  guest_ops.py status           read-only: what of the package exists

Changes need --apply. apply and identity-add also need the approval of the attempt, all of it bound before anything is
opened: LAB0A_ATTEMPT_ID (the attempt), LAB0A_APPROVAL_REF (the written approval), LAB0A_REVIEWED_COMMIT (the approved git
commit), LAB0A_INVENTORY_SHA (SHA-256 of PACKAGE-SHA256SUMS) and LAB0A_PACKAGE_SHA (SHA-256 of the SHA256SUMS next to this
script). rollback and identity-remove need only --apply and root: closing access is never gated by an approval.

Rules that make an interrupted, refused or repeated run safe:
  * Every step looks at the real state and is idempotent; running a command again continues or does nothing.
  * The baseline of an attempt (ruleset, listeners, tokens.json) is written once (O_EXCL) and never overwritten.
  * An attempt is bound to ONE approval (approval.json, written once, plus approvals/<ref> naming the attempt). The same
    values continue; any other value, or another attempt using the same reference, is refused before any change; an
    attempt that was rolled back is closed and cannot be applied again. The journal records the reference.
  * Ownership is proven, not guessed. Before creating a unit, the nft table or the identity entry, the attempt journals
    its intent (after seeing the object absent); rollback and identity-remove delete only what a journal proves that
    attempt created (a unit also only while its content still equals what was written). Everything else, including a
    foreign object of the same name that made apply refuse, is left untouched and reported (exit 6).
  * Without LAB0A_ATTEMPT_ID (emergency closure) the proof comes from every attempt that has not been rolled back.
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
import stat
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


def atomic_write(target, data, mode=0o644, keep=False):
    """Replace `target` atomically. With keep, an existing file keeps its owner, group and mode (F-1)."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    original = os.stat(target) if keep and target.exists() else None
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        if original is not None:
            # Private until ownership and mode match the original; a failure leaves the original untouched.
            os.fchown(descriptor, original.st_uid, original.st_gid)
            os.fchmod(descriptor, stat.S_IMODE(original.st_mode))
        else:
            os.fchmod(descriptor, mode)
    except OSError as error:
        os.close(descriptor)
        os.unlink(temporary)
        stop(7, f"cannot keep the owner and mode of {target}: {error.strerror}")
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
        approval_values()
        if os.environ.get("LAB0A_PACKAGE_SHA") != package_sha():
            stop(3, "LAB0A_PACKAGE_SHA is not the SHA-256 of this package's SHA256SUMS")
    return True


APPROVAL_FORMS = (
    ("LAB0A_APPROVAL_REF", "approval_ref", r"[A-Za-z0-9][A-Za-z0-9._:-]{2,63}"),
    ("LAB0A_REVIEWED_COMMIT", "reviewed_commit", r"[0-9a-f]{40}"),
    ("LAB0A_INVENTORY_SHA", "inventory_sha256", r"[0-9a-f]{64}"),
    ("LAB0A_PACKAGE_SHA", "rendered_sha256", r"[0-9a-f]{64}"),
)


def approval_values():
    values = {}
    for variable, key, form in APPROVAL_FORMS:
        value = os.environ.get(variable, "")
        if not re.fullmatch(form, value):
            stop(2, f"{variable} is required and must match {form}")
        values[key] = value
    return values


def lines(attempt):
    file = STATE_DIR / "attempts" / attempt / "journal"
    return file.read_text().splitlines() if file.exists() else []


def bind_approval(attempt):
    """One attempt, one approval. Same values continue; anything else is refused before any change."""
    if "rollback:complete" in lines(attempt):
        stop(
            5,
            "STOP, nothing changed: this attempt was rolled back and is closed; a new attempt needs a new approval",
        )
    values = {"attempt": attempt, **approval_values()}
    record = json.dumps(values, indent=2, sort_keys=True) + "\n"
    target = STATE_DIR / "attempts" / attempt / "approval.json"
    reference = STATE_DIR / "approvals" / values["approval_ref"]
    if reference.exists() and reference.read_text().strip() != attempt:
        stop(
            5,
            "STOP, nothing changed: this approval reference belongs to another attempt",
        )
    if target.exists():
        if json.loads(target.read_text()) != values:
            stop(
                5,
                "STOP, nothing changed: this attempt is bound to another approval; "
                "a different approval needs a new, separately approved attempt",
            )
    else:
        write_once(target, record)
    if not reference.exists():
        write_once(reference, attempt + "\n")
    if f"approval:{values['approval_ref']}" not in lines(attempt):
        journal(attempt, f"approval:{values['approval_ref']}")


def verify_package():
    for line in (HERE / "SHA256SUMS").read_text().splitlines():
        digest, _, name = line.partition("  ")
        if sha256((HERE / name).read_bytes()) != digest:
            stop(3, f"package file differs from SHA256SUMS: {name}")


def ruleset():
    return run("nft", "list", "ruleset").stdout


def table_present():
    return f"table inet {TABLE}" in ruleset()


def normal_rules(text):
    """Comparable form: stripped lines, and the priority spelling that `nft list` prints for a plain number."""
    lines_ = (line.strip() for line in text.strip().splitlines() if line.strip())
    return "\n".join(re.sub(r"priority filter - (\d+)", r"priority -\1", line) for line in lines_)


def table_is_ours_by_content():
    """The live table is exactly the package rules. A table of the same name with other content is never ours."""
    listed = run("nft", "list", "table", "inet", TABLE, check=False)
    return listed.returncode == 0 and normal_rules(listed.stdout) == normal_rules(
        (HERE / "guest-rules.nftconf").read_text()
    )


def rules_owned(scope):
    """Some attempt journaled the intent to create the table and did not void it (it lost the creation race)."""
    return any(
        "rules:intent" in lines(a) and "rules:void" not in lines(a) for a in scope
    )


def unit_text(name):
    return (HERE / name).read_text()


def unit_intent(name):
    return f"unit:intent:{name}:{sha256(unit_text(name))}"


def foreign(attempt):
    """Anything of the reserved names that this attempt did not itself begin (proof: its own journal)."""
    found = []
    own = lines(attempt)
    for name in UNITS:
        unit = UNIT_DIR / name
        if unit.exists() and (
            MARKER not in unit.read_text() or unit_intent(name) not in own
        ):
            found.append(f"{unit} exists and was not created by this attempt")
    if table_present() and not rules_owned([attempt]):
        found.append(f"nft table {TABLE} exists and was not created by this attempt")
    return found


def scope_of(explicit):
    """The attempts whose journals may prove ownership: the named one, or (emergency) every attempt not rolled back."""
    if explicit:
        return [explicit]
    base = STATE_DIR / "attempts"
    if not base.exists():
        return []
    found = []
    for directory in sorted(base.iterdir()):
        text = directory / "journal"
        if text.exists() and "rollback:complete" not in lines(directory.name):
            found.append(directory.name)
    return found


def proven(scope, line):
    return any(line in lines(a) for a in scope)


def tokens_load(file):
    data = json.loads(Path(file).read_text())
    items = data if isinstance(data, list) else data["tokens"]
    return data, items


def tokens_store(file, data, items):
    document = items if isinstance(data, list) else {**data, "tokens": items}
    atomic_write(file, json.dumps(document, indent=2) + "\n", 0o600, keep=True)


def cmd_apply(attempt):
    verify_package()
    bind_approval(attempt)
    problems = foreign(attempt)
    if problems:
        stop(4, "STOP, nothing changed: " + "; ".join(problems))
    base = STATE_DIR / "attempts" / attempt / "baseline"
    write_once(base / "ruleset.before", ruleset())
    write_once(base / "ss.before", run("ss", "-ltn").stdout)
    journal(attempt, "apply:begin")
    for name in UNITS:
        text = unit_text(name)
        target = UNIT_DIR / name
        if not target.exists() and unit_intent(name) not in lines(attempt):
            journal(
                attempt, unit_intent(name)
            )  # intent first, written only after the name was seen free
        if not target.exists() or target.read_text() != text:
            atomic_write(target, text, 0o644)
    run("nft", "-c", "-f", str(HERE / "guest-rules.nftconf"))
    load_rules(attempt)
    point()
    run("systemctl", "daemon-reload")
    run("systemctl", "enable", "--now", UNITS[0])
    point()
    numbered(base.parent, "ss.after-apply", run("ss", "-ltn").stdout)
    journal(attempt, "apply:complete")
    print("applied; record the listeners and the rules as evidence")


def load_rules(attempt):
    """Create the table exclusively (F-2). Nothing is ever deleted here: a table that appears in the gap
    between the check and the load makes the creation fail as a whole, so a foreign table is never touched."""
    if table_present():
        # foreign() let it pass only because this attempt journaled the intent: it is ours if it is exactly ours.
        if not table_is_ours_by_content():
            stop(
                4,
                f"STOP, nothing changed: nft table {TABLE} differs from the package rules and is left alone",
            )
        return
    if "rules:intent" not in lines(attempt):
        journal(attempt, "rules:intent")
    result = run("nft", "-f", str(HERE / "guest-rules.load.nftconf"), check=False)
    if result.returncode != 0:
        if table_present():
            journal(attempt, "rules:void")  # another table won the race: never ours, never deleted
            stop(
                4,
                f"STOP, nothing deleted: nft table {TABLE} appeared before the load and is not ours",
            )
        stop(7, f"nft load failed: {result.stderr.strip()[:200]}")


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
    bind_approval(attempt)
    data, items = tokens_load(file)
    existing = [e for e in items if isinstance(e, dict) and e.get("actor") == ACTOR]
    intent = f"identity:intent:{sha256(digest)}"
    if any(
        isinstance(e, dict) and e.get("digest") == digest and e.get("actor") != ACTOR
        for e in items
    ):
        stop(4, "STOP, nothing changed: the digest belongs to another actor")
    if existing and not (
        len(existing) == 1
        and existing[0].get("digest") == digest
        and existing[0].get("role") == ROLE
        and intent in lines(attempt)
    ):
        stop(
            4,
            f"STOP, nothing changed: an entry for {ACTOR} exists and was not created by this attempt",
        )
    write_once(
        STATE_DIR / "attempts" / attempt / "baseline" / "tokens.before",
        file.read_bytes(),
    )
    if not existing:
        if intent not in lines(attempt):
            journal(attempt, intent)  # intent first, after the entry was seen absent
        tokens_store(
            file, data, items + [{"actor": ACTOR, "role": ROLE, "digest": digest}]
        )
        journal(attempt, "identity:written")
    if "identity:restarted" not in lines(attempt) or not existing:
        run("systemctl", "restart", "kliper-api.service")
        point()
        journal(attempt, "identity:restarted")
    print("identity present; only kliper-api was restarted")


def remove_identity(scope, primary):
    """Remove the entry only if a journal proves this scope created exactly that entry. Returns what was left."""
    file = tokens_path()
    data, items = tokens_load(file)
    left, kept = [], []
    for entry in items:
        if isinstance(entry, dict) and entry.get("actor") == ACTOR:
            digest = entry.get("digest")
            if isinstance(digest, str) and proven(
                scope, f"identity:intent:{sha256(digest)}"
            ):
                continue
            left.append(
                f"the {ACTOR} entry in {file} is not recorded as created by this attempt and was left alone"
            )
        kept.append(entry)
    changed = len(kept) != len(items)
    if changed:
        write_once(
            STATE_DIR / "attempts" / primary / "baseline" / "tokens.before-removal",
            file.read_bytes(),
        )
        tokens_store(file, data, kept)
        journal(primary, "identity-remove:written")
    own = lines(primary)
    if changed or (
        "identity-remove:written" in own and "identity-remove:restarted" not in own
    ):
        run("systemctl", "restart", "kliper-api.service")
        point()
        journal(primary, "identity-remove:restarted")
    return left


def cmd_identity_remove(attempt, explicit=None):
    left = remove_identity(scope_of(explicit), attempt)
    print(
        "identity not present (or not ours); only kliper-api is restarted when something changed"
    )
    for line in left:
        print(line, file=sys.stderr)
    return 6 if left else 0


def cmd_rollback(attempt, explicit=None):
    scope = scope_of(explicit)
    left = []
    owned = []
    for name in UNITS:
        unit = UNIT_DIR / name
        if not unit.exists():
            continue
        text = unit.read_text()
        if MARKER in text and proven(scope, f"unit:intent:{name}:{sha256(text)}"):
            owned.append(name)
        else:
            left.append(
                f"{unit} is not recorded as created by this attempt (or was changed) and was left alone"
            )
    if owned:
        run("systemctl", "disable", "--now", *owned, check=False)
        point()
        for name in owned:
            (UNIT_DIR / name).unlink()
            point()
        run("systemctl", "daemon-reload")
    if table_present():
        if rules_owned(scope) and table_is_ours_by_content():
            run("nft", "delete", "table", "inet", TABLE)
            point()
        else:
            left.append(
                f"nft table {TABLE} is not recorded as created by this attempt, or was changed, and was left alone"
            )
    if os.environ.get("LAB0A_TOKENS_JSON"):
        left += remove_identity(scope, attempt)
    directory = STATE_DIR / "attempts" / attempt
    now = ruleset()
    numbered(directory, "ruleset.after-rollback", now)
    numbered(directory, "ss.after-rollback", run("ss", "-ltn").stdout)
    before = (
        STATE_DIR / "attempts" / scope[0] / "baseline" / "ruleset.before"
        if len(scope) == 1
        else directory / "none"
    )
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
    done = "rollback:partial" if left else "rollback:complete"
    for name in dict.fromkeys([attempt, *scope]):
        if done not in lines(name):
            journal(name, done)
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
                " with LAB0A_ATTEMPT_ID, LAB0A_APPROVAL_REF, LAB0A_REVIEWED_COMMIT, LAB0A_INVENTORY_SHA and LAB0A_PACKAGE_SHA"
                if approval
                else ""
            )
            + " to execute."
        )
        return 0
    explicit = os.environ.get("LAB0A_ATTEMPT_ID") or None
    attempt = attempt_id() if approval else explicit or "emergency"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", attempt):
        stop(2, "invalid LAB0A_ATTEMPT_ID")
    if command in ("rollback", "identity-remove"):
        code = {"rollback": cmd_rollback, "identity-remove": cmd_identity_remove}[
            command
        ](attempt, explicit) or 0
    else:
        code = {"apply": cmd_apply, "identity-add": cmd_identity_add}[command](
            attempt
        ) or 0
    if TEST:
        print(f"POINTS {state['points']}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
