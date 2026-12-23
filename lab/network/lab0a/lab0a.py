#!/usr/bin/env python3
"""LAB-0A network package: rendering and read-only checks. Nothing here changes a network, a VM or a guest.

render OUT_DIR        write the files the package consists of (units, rules, QEMU arguments, guest scripts)
check KIND FILE...    read-only validation of files the owner collected (see KINDS). Exit 0 only if everything holds.

Every check is a pure function over text or JSON, so the package is tested with synthetic fixtures. The
real run executes only the read-only commands listed in the runbook and feeds their output to these checks.
Tokens are never read: only SHA-256 digests, and only in the shape of a tokens.json entry.
"""

import argparse
import copy
import datetime
import json
from pathlib import Path
import re
import sys

HOST_ADDR, HOST_PORT = "127.0.0.1", 18181
GUEST_ADDR, GUEST_PORT = "10.0.2.15", 18082
SLIRP_HOST = "10.0.2.2"
API_ADDR, API_PORT = "127.0.0.1", 18081
ACTOR, ROLE = "clipper-lab0", "monitor"
UDP_FIRST, UDP_LAST = 11020, 11029
BASE_URL = f"http://{HOST_ADDR}:{HOST_PORT}"
ROUTES = (
    "/health/live",
    "/health/ready",
    "/api/v1/channels",
    "/api/v1/channels/{id}",
    "/api/v1/channels/{id}/status",
    "/api/v1/channels/{id}/telemetry",
)
HEX64 = re.compile(r"[0-9a-f]{64}")
UUID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
FORWARD = f"tcp:{HOST_ADDR}:{HOST_PORT}-:{GUEST_PORT}"
NETDEV = f"user,id=lab0a,restrict=on,hostfwd={FORWARD}"
QEMU_APPLY = ["-netdev", NETDEV, "-device", "virtio-net-pci,netdev=lab0a"]
QEMU_ROLLBACK = ["-nic", "none"]
TABLE = "kliper_lab0a"

SOCKET_UNIT = f"""# kliper-lab0a-package: owned by the LAB-0A network package
[Unit]
Description=Kliper LAB-0A read-only API socket (guest NIC only)
Documentation=docs/integration/clipper-lab0/network-package/README.md

[Socket]
ListenStream={GUEST_ADDR}:{GUEST_PORT}
FreeBind=true
Accept=no
NoDelay=true

[Install]
WantedBy=sockets.target
"""

PROXY_UNIT = f"""# kliper-lab0a-package: owned by the LAB-0A network package
[Unit]
Description=Kliper LAB-0A proxy to the unchanged API on loopback
Requires=kliper-api.service
After=kliper-api.service

[Service]
ExecStart=/usr/lib/systemd/systemd-socket-proxyd {API_ADDR}:{API_PORT}
DynamicUser=yes
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
IPAddressDeny=any
IPAddressAllow=localhost
IPAddressAllow={SLIRP_HOST}
"""

NFT_RULES = f"""table inet {TABLE} {{
\tchain input {{
\t\ttype filter hook input priority -10; policy drop;
\t\tiifname "lo" accept
\t\tct state established,related accept
\t\tip saddr {SLIRP_HOST} ip daddr {GUEST_ADDR} tcp dport {GUEST_PORT} accept
\t}}
\tchain output {{
\t\ttype filter hook output priority -10; policy drop;
\t\toifname "lo" accept
\t\tct state established,related ip daddr {SLIRP_HOST} accept
\t}}
}}
"""

TOKEN_ENTRY_TEMPLATE = {
    "actor": ACTOR,
    "role": ROLE,
    "digest": "<64 lowercase hex characters: SHA-256 of the token, sent by the Clipper side>",
}

ADAPTER_EXAMPLE = {
    "base_url": BASE_URL,
    "allowed_channel_ids": ["<the one approved slot 01 UUID read from the Engine>"],
    "methods": ["GET"],
    "routes": list(ROUTES),
    "poll_interval_seconds": 5,
    "freshness_seconds": 15,
    "token_file": "<path with mode 0600 on the Clipper host>",
    "enforced_by": "the Clipper adapter only; the Engine does not restrict a monitor token to one channel",
}

WRAPPER = """#!/bin/sh
# Guest console only. Prints a plan unless --apply is given; see guest_ops.py for the rules.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
exec python3 -I "$here/guest_ops.py" {command} "$@"
"""
GUEST_APPLY = WRAPPER.replace("{command}", "apply")
GUEST_ROLLBACK = WRAPPER.replace("{command}", "rollback")
GUEST_IDENTITY_ADD = WRAPPER.replace("{command}", "identity-add")
GUEST_IDENTITY_REMOVE = WRAPPER.replace("{command}", "identity-remove")
# `create` fails as a whole when the table exists, so the load can never delete or merge into a foreign table.
NFT_LOAD = f"create table inet {TABLE}\n" + NFT_RULES

FILES = {
    "kliper-lab0a-proxy.socket": SOCKET_UNIT,
    "kliper-lab0a-proxy.service": PROXY_UNIT,
    "guest-rules.nftconf": NFT_RULES,
    "qemu-net-apply.args": " ".join(QEMU_APPLY) + "\n",
    "qemu-net-rollback.args": " ".join(QEMU_ROLLBACK) + "\n",
    "tokens-entry.template.json": json.dumps(TOKEN_ENTRY_TEMPLATE, indent=2) + "\n",
    "adapter-config.example.json": json.dumps(ADAPTER_EXAMPLE, indent=2) + "\n",
    "guest-rules.load.nftconf": NFT_LOAD,
    "guest-apply.sh": GUEST_APPLY,
    "guest-rollback.sh": GUEST_ROLLBACK,
    "guest-identity-add.sh": GUEST_IDENTITY_ADD,
    "guest-identity-remove.sh": GUEST_IDENTITY_REMOVE,
    "guest_ops.py": (Path(__file__).resolve().parent / "guest_ops.py").read_text(),
}


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key in a JSON object")
    return dict(pairs)


def _no_constant(name):
    raise ValueError(f"{name} is not valid JSON data")


def load_json(text):
    """JSON as the checks read it: no duplicate keys (the last one would silently win), no NaN or Infinity."""
    return json.loads(
        text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant
    )


def sha256(data):
    import hashlib

    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def render(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name, text in FILES.items():
        (out / name).write_text(text)
        if name.endswith(".sh"):
            (out / name).chmod(0o755)
    sums = "".join(f"{sha256(text)}  {name}\n" for name, text in sorted(FILES.items()))
    (out / "SHA256SUMS").write_text(sums)
    return sums


# ----------------------------------------------------------------------------------------- read-only checks


def problems_qemu(argv, rollback=False):
    """The QEMU network arguments. apply: exactly one restricted user netdev with one loopback forward."""
    text = " ".join(argv)
    if rollback:
        return (
            []
            if argv == QEMU_ROLLBACK
            else ["rollback arguments must be exactly: -nic none"]
        )
    found = []
    nets = [
        a
        for a in argv
        if a.startswith(
            ("user", "tap", "bridge", "socket", "vde", "l2tpv3", "hubport", "netmap")
        )
    ]
    if "-nic" in argv:
        found.append(
            "-nic must not be used with the package (only the explicit -netdev)"
        )
    if argv.count("-netdev") != 1 or not nets or not nets[0].startswith("user,"):
        found.append("exactly one -netdev of type user is allowed")
    for bad in (
        "tap",
        "bridge",
        "vde",
        "socket",
        "l2tpv3",
        "guestfwd",
        "smb=",
        "tftp",
        "bootfile",
        "net=",
        "host=",
        "dns=",
        "dnssearch",
    ):
        if bad in text.replace("tcp:", ""):
            found.append(f"forbidden QEMU network option: {bad}")
    if "restrict=on" not in text:
        found.append("restrict=on is required")
    forwards = re.findall(r"hostfwd=([^,\s]+)", text)
    if forwards != [FORWARD]:
        found.append(f"exactly one hostfwd {FORWARD} is allowed")
    if "0.0.0.0" in text or re.search(r"hostfwd=(tcp|udp)::", text):
        found.append("the forward must be bound to 127.0.0.1, never to all addresses")
    if "udp:" in text:
        found.append("only a TCP forward is allowed")
    return found


def _listeners(ss_text):
    """Local addresses of the LISTEN lines of `ss -ltn` (or -lun): list of (host, port)."""
    result = []
    for line in ss_text.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0] in ("State", "Netid"):
            continue
        local = next((p for p in parts[1:5] if re.search(r":\d+$", p)), None)
        if local:
            host, port = local.rsplit(":", 1)
            result.append((host.strip("[]"), int(port)))
    return result


def problems_host_ports(tcp_text, udp_text, phase):
    """phase: before (18181 free), during (18181 only on 127.0.0.1), after (18181 free). UDP 11020-11029 free always."""
    found = []
    mine = [h for h, p in _listeners(tcp_text) if p == HOST_PORT]
    if phase == "during":
        if mine != [HOST_ADDR]:
            found.append(
                f"during the window TCP {HOST_PORT} must listen on {HOST_ADDR} only, got {mine}"
            )
    elif mine:
        found.append(f"TCP {HOST_PORT} must be free {phase} the window, got {mine}")
    busy = sorted({p for _, p in _listeners(udp_text) if UDP_FIRST <= p <= UDP_LAST})
    if busy:
        found.append(f"UDP {UDP_FIRST}-{UDP_LAST} must be free, in use: {busy}")
    return found


def problems_guest_listeners(ss_text, phase):
    """before/after: no listener on the NIC. during: the NIC listener is exactly 10.0.2.15:18082; the rest loopback."""
    found = []
    for host, port in _listeners(ss_text):
        loop = host in ("127.0.0.1", "::1") or host.startswith("127.")
        if phase == "during" and (host, port) == (GUEST_ADDR, GUEST_PORT):
            continue
        if not loop:
            found.append(f"listener on {host}:{port} is not loopback")
    if phase == "during" and (GUEST_ADDR, GUEST_PORT) not in _listeners(ss_text):
        found.append(f"no listener on {GUEST_ADDR}:{GUEST_PORT}")
    return found


def _normal(text):
    return "\n".join(line.strip() for line in text.strip().splitlines() if line.strip())


def problems_nft(saved_before, current, phase):
    """before/after: the ruleset equals the saved one and has no LAB-0A table. during: our table is present and exact;
    other input chains with a drop policy are reported, because they could still drop the forwarded port."""
    found = []
    has_table = f"table inet {TABLE}" in current
    if phase in ("before", "after"):
        if has_table:
            found.append(f"table {TABLE} must not exist {phase} the window")
        if _normal(saved_before) != _normal(current):
            found.append("the ruleset differs from the one saved before the change")
        return found
    if not has_table:
        return [f"table {TABLE} is missing"]
    for line in _normal(NFT_RULES).splitlines():
        if line not in _normal(current):
            found.append(f"missing or changed rule: {line}")
    others = re.sub(r"table inet %s \{.*?\n\}" % TABLE, "", current, flags=re.S)
    if re.search(r"hook input.*policy drop", others):
        found.append(
            "REVIEW: another input chain has policy drop; it may still drop the forwarded port"
        )
    return found


def problems_token_entry(entry, existing=()):
    """One tokens.json entry: the digest of a token, never the token."""
    found = []
    if not isinstance(entry, dict) or set(entry) != {"actor", "role", "digest"}:
        return ["the entry must have exactly actor, role and digest"]
    if entry["actor"] != ACTOR:
        found.append(f"actor must be {ACTOR}")
    if entry["role"] != ROLE:
        found.append(f"role must be {ROLE}, never manage")
    if not isinstance(entry["digest"], str) or not HEX64.fullmatch(entry["digest"]):
        found.append("digest must be 64 lowercase hex characters (SHA-256)")
    elif any(
        isinstance(e, dict) and e.get("digest") == entry["digest"] for e in existing
    ):
        found.append("the digest already belongs to another entry")
    if (
        sum(1 for e in existing if isinstance(e, dict) and e.get("actor") == ACTOR)
        and entry["actor"] == ACTOR
    ):
        found.append(f"an entry for {ACTOR} already exists: exactly one is allowed")
    return found


def problems_adapter(config, discovered_slot01=None):
    """The Clipper adapter scope. This is client behaviour, not a server permission."""
    found = []
    if not isinstance(config, dict):
        return ["the configuration is not an object"]
    if not _same(config.get("base_url"), BASE_URL):
        found.append(f"base_url must be exactly {BASE_URL}")
    ids = config.get("allowed_channel_ids")
    if not (
        isinstance(ids, list)
        and len(ids) == 1
        and isinstance(ids[0], str)
        and UUID.fullmatch(ids[0])
    ):
        found.append("allowed_channel_ids must hold exactly one UUID")
    elif discovered_slot01 is not None and ids[0] != discovered_slot01:
        found.append(
            "the allowed UUID differs from the slot 01 UUID read from the Engine"
        )
    if not _same(config.get("methods"), ["GET"]):
        found.append("methods must be exactly [GET]")
    if not _same(config.get("routes"), list(ROUTES)):
        found.append("routes must be exactly the six documented GET routes")
    if not _same(config.get("poll_interval_seconds"), 5):
        found.append("poll_interval_seconds must be 5")
    if not _same(config.get("freshness_seconds"), 15):
        found.append("freshness_seconds must be 15")
    if not isinstance(config.get("token_file"), str) or not config.get("token_file"):
        found.append("the token must come from token_file")
    for key in config:
        if re.search(r"(?i)token$|password|secret|bearer", key) and key != "token_file":
            found.append(f"forbidden key in the configuration: {key}")
    return found


FORBIDDEN_KEY = re.compile(
    r"(?i)(^|_)(token|password|passwd|secret|bearer|passphrase|credential|authorization)(_|$)"
)
HASH_FIELDS_ENGINE = (
    "worker.py",
    "slot_authority.py",
    "lab_service.py",
    "gateway_elf",
    "runtime_rootfs",
    "mediamtx",
)


def _walk(value, path=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _walk(item, f"{path}.{key}")
            yield f"{path}.{key}", key, item
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, f"{path}[{index}]")


PINNED_ENGINE = {
    "package_sha256_expected": "6f9b74ff9ea9e2cc1e7c9e1587e00bf125c6bbab35369298f2c0b95a833e7738",
    "source_commit": "aed40df84f1843a43cdf5f1ad66e026eb4e4eaf0",
    "base_commit": "3581146",
    "migrations": "001-006",
    "files": {
        "worker.py": "48ea206635dc975a137131fe940355804b92b02e3c2242ff6b14399558915112",
        "slot_authority.py": "ce109c5a9081ea18467ad5b97474f383b9c7eb0db7b5ba6d1297e51f4a944677",
        "lab_service.py": "add68ed583d491391e30231bdf4cc1eac430ef961e50be4ef796002e52b039b6",
        "gateway_elf": "fe7287f8e27ce9397f692afc011268b8f9e0aac22422b04767c9a9129e016d8b",
        "runtime_rootfs": "7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956",
        "mediamtx": "0ffb7f18210d08ee38cb16668c4f3a2c96622e69d401119c0026d078a2b89523",
    },
}
PHASES = {"preflight": 15, "communication": 15, "monitoring": 20, "closure": 10}
COMMIT = re.compile(r"[0-9a-f]{40}")
STAGES = ("draft", "consent", "record")
SIGNERS = ("engine", "clipper")


def _utc(value):
    """A UTC timestamp written with Z (planned or actual); anything else raises ValueError."""
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z", value
    ):
        raise ValueError("not a UTC timestamp written with Z")
    return datetime.datetime.fromisoformat(value[:-1] + "+00:00")


def _clock(now):
    """The time of the check: a datetime, a UTC string written with Z (tests), or the real clock."""
    if now is None:
        return datetime.datetime.now(datetime.timezone.utc)
    return _utc(now) if isinstance(now, str) else now


def consent_digest(manifest):
    """What a signature covers: the whole manifest except the signatures and the execution record."""
    body = copy.deepcopy(manifest)
    body.pop("signed_off_by", None)
    body.pop("record", None)
    body.get("rotation", {}).pop("network_enabled_at_utc", None)
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")))


def _hex(value, size=64):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{%d}" % size, value) is not None
    )


# ----- strict schemas: every field has an exact type and value shape, in every stage (N2) -----


def _same(a, b):
    """Equality that never confuses True with 1, 1 with 1.0 or a number with a string, at any depth."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return set(a) == set(b) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def T_text(
    pattern=r"[^\s\x00-\x1f\x7f](?:[^\x00-\x1f\x7f]*[^\s\x00-\x1f\x7f])?",
    maxlen=200,
    what="a non-blank text",
):
    def check(value):
        if (
            type(value) is not str
            or len(value) > maxlen
            or not re.fullmatch(pattern, value)
        ):
            return f"must be {what}"
        return None

    return check


def T_hex(size=64):
    return T_text(r"[0-9a-f]{%d}" % size, size, f"{size} lowercase hex characters")


def T_utc():
    def check(value):
        try:
            _utc(value)
        except ValueError:
            return "must be a UTC timestamp written with Z"
        return None

    return check


def T_const(expected):
    def check(value):
        return None if _same(value, expected) else f"must be exactly {expected!r}"

    return check


def T_null():
    return lambda value: None if value is None else "must be empty (null) at this stage"


def T_bool():
    return lambda value: None if type(value) is bool else "must be true or false"


class Obj:
    """An object with exactly these fields (no missing, no unknown); optional ones may be absent."""

    def __init__(self, fields, optional=()):
        self.fields, self.optional = fields, set(optional)


def schema_problems(value, schema, path="manifest"):
    if isinstance(schema, Obj):
        if type(value) is not dict:
            return [f"{path} must be an object"]
        found = []
        for key in sorted(set(schema.fields) - set(value) - schema.optional):
            found.append(f"{path}.{key} is missing")
        for key in sorted(set(value) - set(schema.fields)):
            found.append(f"{path}.{key} is not a documented field")
        for key in schema.fields:
            if key in value:
                found += schema_problems(
                    value[key], schema.fields[key], f"{path}.{key}"
                )
        return found
    message = schema(value)
    return [f"{path} {message}"] if message else []


APPROVAL_REF = T_text(
    r"[A-Za-z0-9][A-Za-z0-9._:-]{2,63}",
    64,
    "an approval reference (3-64 characters of A-Z a-z 0-9 . _ : -)",
)
VERSION = T_text(
    r"[0-9A-Za-z][0-9A-Za-z._+-]{0,63}", 64, "a version string such as 1.2.3"
)
COMMIT_T = T_hex(40)
SIGNATURE = Obj(
    {"signer": T_text(), "signed_at_utc": T_utc(), "statement_sha256": T_hex()}
)


def manifest_schema(stage):
    pinned = PINNED_ENGINE
    return Obj(
        {
            "window": Obj(
                {
                    "start_utc": T_utc(),
                    "end_utc": T_utc(),
                    "phases_minutes": Obj({k: T_const(v) for k, v in PHASES.items()}),
                }
            ),
            "engine": Obj(
                {
                    "installed_package": T_const("package 2"),
                    "package_sha256_expected": T_const(
                        pinned["package_sha256_expected"]
                    ),
                    "package_sha256_installed": T_const(
                        pinned["package_sha256_expected"]
                    ),
                    "base_commit": T_const(pinned["base_commit"]),
                    "source_commit": T_const(pinned["source_commit"]),
                    "migrations": T_const(pinned["migrations"]),
                    "files_installed": Obj(
                        {
                            name: Obj(
                                {
                                    "expected": T_const(digest),
                                    "installed": T_const(digest),
                                }
                            )
                            for name, digest in pinned["files"].items()
                        }
                    ),
                    "disk_sha256_before": T_hex(),
                    "auto_recovery": T_const(False),
                }
            ),
            "clipper": Obj(
                {
                    "version": VERSION,
                    "commit": COMMIT_T,
                    "build_artifact_sha256": T_hex(),
                    "probe_sha256": T_hex(),
                    "client_config_sha256": T_hex(),
                }
            ),
            "probe": Obj(
                {
                    "file": T_const("probe/clipper_lab0a_probe.py"),
                    "sha256": T_hex(),
                    "repo_commit": COMMIT_T,
                    "mode": T_const("live"),
                }
            ),
            "slot01": Obj(
                {
                    "id8": T_hex(8),
                    "uuid_sha256": T_hex(),
                    "expected_mode": T_const("listener"),
                    "expected_bind_host": T_const("127.0.0.1"),
                    "expected_bind_port": T_const(12020),
                }
            ),
            "rotation": Obj(
                {
                    "sec_inc_lab_1_done_before_network": T_const(True),
                    "done_at_utc": T_utc(),
                    "network_enabled_at_utc": T_utc()
                    if stage == "record"
                    else T_null(),
                }
            ),
            "package": Obj(
                {
                    "git_commit": COMMIT_T,
                    "inventory_sha256": T_hex(),
                    "rendered_sha256": T_hex(),
                    "approval_ref": APPROVAL_REF,
                }
            ),
            "identity_confirmed_by": Obj({"engine": T_text(), "clipper": T_text()}),
            "signed_off_by": Obj({})
            if stage == "draft"
            else Obj({"engine": SIGNATURE, "clipper": SIGNATURE}),
            "record": Obj({"closed_at_utc": T_utc()}) if stage == "record" else Obj({}),
            "_comment": T_text(maxlen=600),
            "_note": T_text(maxlen=600),
        },
        optional=("_comment", "_note"),
    )


def problems_manifest(manifest, final=True, stage="record", now=None):
    """The shared manifest, in three stages that are checked against what really exists at that moment.

    draft   everything the parties can know before signing is present and consistent; no signature, no execution.
    consent draft + both signatures, each bound to this exact content; no execution yet (network_enabled_at is null).
    record  consent + the execution record (network enabled, closure), in UTC order, none of it in the future.

    Every field has an exact type and value shape in every stage (a boolean is never a version, a number is never a
    text, no field is unknown). final=False only scans for credential-shaped content (the empty template). A manifest
    that is not shaped as documented is a controlled failure, never an exception.
    """
    found = []
    if not isinstance(manifest, dict):
        return ["the manifest is not an object"]
    for where, key, item in _walk(manifest):
        if (
            key != "_comment"
            and FORBIDDEN_KEY.search(key)
            and key != "sec_inc_lab_1_done_before_network"
        ):
            found.append(f"{where}: a field that could hold a credential")
        if isinstance(item, str) and re.search(
            r"(?i)bearer\s+\S|://[^/\s:@]+:[^/\s@]+@", item
        ):
            found.append(f"{where}: a credential-shaped value")
    if not final:
        return found
    if stage not in STAGES:
        return found + [f"stage must be one of {STAGES}"]
    shape = schema_problems(manifest, manifest_schema(stage))
    if shape:
        return found + shape
    try:
        found += _manifest_contract(manifest, stage, now)
    except (AttributeError, TypeError, KeyError, ValueError) as error:
        found.append(
            f"the manifest is not shaped as documented ({type(error).__name__})"
        )
    return found


def _manifest_contract(manifest, stage, now):
    """The relations between fields of a manifest whose every field already has the right type and shape."""
    found = []
    now = _clock(now)
    clipper, probe = manifest["clipper"], manifest["probe"]
    rotation, window = manifest["rotation"], manifest["window"]
    if probe["sha256"] != clipper["probe_sha256"]:
        found.append("probe.sha256 and clipper.probe_sha256 must be the same SHA-256")
    start, end = _utc(window["start_utc"]), _utc(window["end_utc"])
    if end - start != datetime.timedelta(minutes=sum(PHASES.values())):
        found.append("the window must be exactly 60 minutes")
    done = _utc(rotation["done_at_utc"])
    if done > now:
        found.append(
            "rotation.done_at_utc is in the future: an event that has not happened"
        )
    if done >= start:
        found.append("rotation must be finished before the window starts")
    signed, confirmed = manifest["signed_off_by"], manifest["identity_confirmed_by"]
    signed_at = []
    if stage != "draft":
        digest = consent_digest(manifest)
        for side in SIGNERS:
            entry = signed[side]
            if entry["statement_sha256"] != digest:
                found.append(
                    f"signed_off_by.{side} signs different content than this manifest"
                )
            at = _utc(entry["signed_at_utc"])
            signed_at.append(at)
            if at > now:
                found.append(f"signed_off_by.{side}.signed_at_utc is in the future")
            if at <= done:
                found.append(f"signed_off_by.{side} is not after the rotation")
            if at > start:
                found.append(
                    f"signed_off_by.{side} must be signed before the window starts"
                )
            if confirmed[side] == entry["signer"]:
                found.append(
                    f"identity_confirmed_by.{side}: the signer must be confirmed by someone else"
                )
    if stage == "record":
        on = _utc(rotation["network_enabled_at_utc"])
        closed = _utc(manifest["record"]["closed_at_utc"])
        if signed_at and on <= max(signed_at):
            found.append("the network was enabled before the manifest was signed")
        if not start <= on <= end or not on < closed <= end:
            found.append(
                "enabling and closure must fall inside the window, in this order"
            )
        if on > now or closed > now:
            found.append("a recorded event is in the future")
    return found


EXPECTED_SLOT = {"mode": "listener", "bind_host": "127.0.0.1", "bind_port": 12020}


def problems_closure(evidence):
    """Closure criteria (a)-(f) of 02-mreza-i-identiteti.md section 1.6, from the evidence the owner collected."""
    need = {
        "a_entry_removed_and_old_token_401": "the entry is removed and the old token gets 401",
        "b_nic_none_and_18181_free": "QEMU is back on -nic none and 18181 is free on the host",
        "c_units_and_rules_removed_ruleset_equal": "units and rules are removed and the ruleset equals the saved one",
        "d_clipper_destroyed_token_file": "the Clipper side confirmed destroying its token file",
        "e_disk_hash_after_recorded": "the disk hash after the window is recorded",
        "f_closure_time_recorded": "the closure time is recorded",
    }
    return [
        f"{key}: {text}" for key, text in need.items() if evidence.get(key) is not True
    ]


# Closure as an ordered chain of facts that must each be proven, not asserted, and a causal chain of times (N4).
# The agreed order: the identity is withdrawn, the API is reloaded, the owner of the token requests ONE refusal while
# the path still exists (no token is shared) and the proof of that outcome is recorded, only then the token file is
# destroyed, then the path is closed, then the remaining proofs. Every step is strictly later than the one before.
CLOSURE_ORDER = (
    "identity_removed",
    "api_reloaded",
    "revocation_proof",
    "token_file_destroyed",
    "units_and_rules_removed",
    "vm_stopped",
    "nic_none_restarted",
    "host_port_closed",
    "guest_listeners_loopback_only",
    "ruleset_equals_baseline",
    "disk_hash_after",
)
REVOKED_BODY = {"detail": "Authentication required"}
REVOCATION_SCHEMA = Obj(
    {
        "requested_at_utc": T_utc(),
        "route": T_const("/api/v1/channels"),
        "status": T_const(401),
        "body": T_const(REVOKED_BODY),
    }
)


def closure_schema():
    return Obj(
        {
            "steps": Obj(
                {
                    name: Obj({"at_utc": T_utc(), "evidence_sha256": T_hex()})
                    for name in CLOSURE_ORDER
                }
            ),
            "revocation": REVOCATION_SCHEMA,
            "disk_restored_from_copy": T_bool(),
            "rotation_reconfirmed_at_utc": T_utc(),
            "closed_at_utc": T_utc(),
        },
        optional=("rotation_reconfirmed_at_utc",),
    )


def problems_closure_record(record, now=None):
    """record: {"steps": {name: {"at_utc", "evidence_sha256"}}, "revocation": {...}|None, "disk_restored_from_copy": bool,
    ["rotation_reconfirmed_at_utc"], "closed_at_utc"}. A step is proven by a time and by the hash of the captured output.
    Strict types everywhere; an unproven revocation is an incident, never a pass."""
    if not isinstance(record, dict):
        return ["the closure record is not an object"]
    found = []
    shaped = dict(record)
    if shaped.get("revocation") is None and "revocation" in shaped:
        found.append(
            "revocation is unconfirmed: the refusal of the old token was not proven; open an incident"
        )
        shaped.pop("revocation")
        schema = closure_schema()
        schema.fields = {k: v for k, v in schema.fields.items() if k != "revocation"}
    else:
        schema = closure_schema()
    shape = schema_problems(shaped, schema, "closure")
    if shape:
        return found + shape
    now = _clock(now)
    steps = {name: _utc(entry["at_utc"]) for name, entry in record["steps"].items()}
    previous = None
    for name in CLOSURE_ORDER:
        at = steps[name]
        if at > now:
            found.append(f"{name}: at_utc is in the future")
        if previous is not None and at <= steps[previous]:
            found.append(
                f"{name}: not strictly after {previous}, the agreed order is broken"
            )
        previous = name
    revocation = record.get("revocation")
    if revocation is not None:
        found += problems_revocation(revocation, steps)
    restored = record["disk_restored_from_copy"]
    again = record.get("rotation_reconfirmed_at_utc")
    if restored and again is None:
        found.append(
            "the disk was restored from a copy: the rotation (B2) must be confirmed again before any future network"
        )
    elif not restored and again is not None:
        found.append("rotation_reconfirmed_at_utc without a restore from a copy")
    elif restored:
        later = _utc(again)
        if later <= steps["disk_hash_after"] or later > now:
            found.append(
                "the new B2 confirmation must come after the closure and not be in the future"
            )
    closed = _utc(record["closed_at_utc"])
    if closed < steps["disk_hash_after"] or closed > now:
        found.append("closed_at_utc must be after the last step and not in the future")
    return found


def problems_revocation(report, steps):
    """The Clipper side's report of ONE GET with the old token. Causal order: API reload < request <= proof recorded
    < token file destroyed < path closed. Only the outcome is reported; the token never leaves its owner."""
    found = []
    if not isinstance(report, dict):
        return ["the revocation report is not an object"]
    shape = schema_problems(report, REVOCATION_SCHEMA, "revocation")
    if shape:
        return [
            m + " (a refused connection or any other status is not the 401 proof)"
            if "status" in m
            else m
            for m in shape
        ]
    at = _utc(report["requested_at_utc"])
    if at <= steps["api_reloaded"]:
        found.append("the revocation request must come after the API reload")
    if at > steps["revocation_proof"]:
        found.append(
            "the proof of the revocation cannot be recorded before the request"
        )
    if at >= steps["token_file_destroyed"]:
        found.append(
            "the revocation request must come strictly before the token file was destroyed"
        )
    if at >= steps["units_and_rules_removed"]:
        found.append("the revocation request must come before the path was closed")
    return found


def inventory(root, skip=("PACKAGE-SHA256SUMS",)):
    """Every delivered file of the package with its SHA-256: the operational documents, rendered files, generator, test."""
    root = Path(root)
    files = sorted(
        p for p in (root / "docs/integration/clipper-lab0/network-package").rglob("*")
        if p.is_file()
        and p.name not in skip
        and "__pycache__" not in p.parts
        and not (
            "evidence" in p.relative_to(root).parts and p.suffix not in (".py", ".md")
        )  # captured outputs have their own evidence/SHA256SUMS
    ) + [root / "lab/network/lab0a/lab0a.py",
        root / "lab/network/lab0a/guest_ops.py", root / "control_plane/tests/test_lab0a_network.py"]  # fmt: skip
    return "".join(
        f"{sha256(f.read_bytes())}  {f.relative_to(root)}\n" for f in sorted(set(files))
    )


def problems_inventory(root, listed_text):
    """listed_text (a PACKAGE-SHA256SUMS) must cover exactly the delivered files, with their current hashes."""
    found = []
    expected = dict(
        reversed(line.split("  ", 1)) for line in inventory(root).splitlines()
    )
    listed = {}
    for line in listed_text.splitlines():
        digest, _, name = line.partition("  ")
        listed[name] = digest
    for name in sorted(set(expected) - set(listed)):
        found.append(f"not listed: {name}")
    for name in sorted(set(listed) - set(expected)):
        found.append(f"listed but not delivered: {name}")
    for name in sorted(set(expected) & set(listed)):
        if expected[name] != listed[name]:
            found.append(f"hash differs: {name}")
    return found


def config_digest(adapter):
    """The artifact that clipper.client_config_sha256 names: the adapter configuration as canonical JSON
    (sorted keys, no spaces), so the same configuration has the same digest on both sides."""
    return sha256(json.dumps(adapter, sort_keys=True, separators=(",", ":")))


def problems_identity_binding(manifest, adapter, uuid):
    """The manifest, the adapter configuration and the UUID read on the guest console are one and the same identity,
    and the configuration the manifest names (client_config_sha256) is exactly this adapter file."""
    if not isinstance(uuid, str) or not UUID.fullmatch(uuid):
        return ["the discovered UUID is not a UUID"]
    if not isinstance(manifest, dict) or not all(
        isinstance(manifest.get(k), dict) for k in ("slot01", "clipper")
    ):
        return ["the manifest has no slot01 and clipper sections"]
    found = []
    slot = manifest["slot01"]
    if slot.get("id8") != uuid[:8]:
        found.append("slot01.id8 is not the start of the discovered UUID")
    if slot.get("uuid_sha256") != sha256(uuid):
        found.append("slot01.uuid_sha256 is not the SHA-256 of the discovered UUID")
    found += problems_adapter(adapter, uuid)
    if isinstance(adapter, dict) and manifest["clipper"].get(
        "client_config_sha256"
    ) != config_digest(adapter):
        found.append(
            "clipper.client_config_sha256 is not the digest of this adapter configuration"
        )
    return found


APPROVAL_FIELDS = {
    "attempt": "attempt",
    "approval_ref": "package.approval_ref",
    "reviewed_commit": "package.git_commit",
    "inventory_sha256": "package.inventory_sha256",
    "rendered_sha256": "package.rendered_sha256",
}


def problems_approval(manifest, approval):
    """The attempt record the guest wrote (approval.json) names exactly the approval, the reviewed commit and both digests
    that the signed manifest names. A different value anywhere is a different, unapproved attempt."""
    schema = Obj(
        {
            "attempt": T_text(r"[A-Za-z0-9._-]{8,64}", 64, "an attempt id"),
            "approval_ref": APPROVAL_REF,
            "reviewed_commit": COMMIT_T,
            "inventory_sha256": T_hex(),
            "rendered_sha256": T_hex(),
        }
    )
    found = schema_problems(approval, schema, "approval")
    if found:
        return found
    package = manifest.get("package") if isinstance(manifest, dict) else None
    if not isinstance(package, dict):
        return ["the manifest has no package section"]
    for field, source in APPROVAL_FIELDS.items():
        if field == "attempt":
            continue
        if package.get(source.split(".")[1]) != approval[field]:
            found.append(
                f"approval.{field} differs from the signed manifest ({source})"
            )
    return found


def problems_token_file(path):
    """The owner's check of the Clipper token file: an ordinary file, not a link, mode 0600, owned by the caller."""
    import os
    import stat

    try:
        info = os.lstat(path)
    except OSError as error:
        return [f"cannot stat the token file ({type(error).__name__})"]
    found = []
    if not stat.S_ISREG(info.st_mode):
        found.append(
            "the token file must be an ordinary file, not a link or a directory"
        )
    if stat.S_IMODE(info.st_mode) != 0o600:
        found.append(
            f"the token file mode must be 0600, got {stat.S_IMODE(info.st_mode):04o}"
        )
    if info.st_uid != os.getuid():
        found.append("the token file must belong to the user who runs the check")
    return found


def problems_export(texts, allowed_hashes=()):
    """A published export may only carry approved fields: no credential, no full UUID, no unknown 64-hex string."""
    found = []
    for name, text in texts.items():
        if re.search(
            r"(?i)bearer\s+\S|authorization:|password\s*[=:]|passphrase\s*[=:]|token\s*[=:]\s*\S{16,}",
            text,
        ):
            found.append(f"{name}: a credential-shaped value")
        if UUID.search(text):
            found.append(
                f"{name}: a full UUID (only the first 8 characters may be published)"
            )
        for match in set(re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", text)):
            if match not in allowed_hashes:
                found.append(
                    f"{name}: an unknown 64-hex value {match[:8]}... (not an approved artifact hash)"
                )
    return found


KINDS = (
    "qemu",
    "qemu-rollback",
    "host-ports",
    "guest-listeners",
    "nft",
    "token-entry",
    "adapter",
    "manifest",
    "closure",
    "inventory",
    "identity",
    "approval",
    "token-file",
    "export",
)


def _run_check(kind, args, now):
    if kind == "token-file":
        found = problems_token_file(args.files[0])
    else:
        read = [Path(f).read_text() for f in args.files]
        if kind in ("qemu", "qemu-rollback"):
            found = problems_qemu(read[0].split(), rollback=kind == "qemu-rollback")
        elif kind == "host-ports":
            found = problems_host_ports(read[0], read[1], args.phase)
        elif kind == "guest-listeners":
            found = problems_guest_listeners(read[0], args.phase)
        elif kind == "nft":
            found = problems_nft(read[0], read[1], args.phase)
        elif kind == "token-entry":
            found = problems_token_entry(
                load_json(read[0]), load_json(read[1]) if len(read) > 1 else ()
            )
        elif kind == "adapter":
            found = problems_adapter(
                load_json(read[0]), read[1].strip() if len(read) > 1 else None
            )
        elif kind == "manifest":
            found = problems_manifest(load_json(read[0]), stage=args.stage, now=now)
        elif kind == "identity":
            found = problems_identity_binding(
                load_json(read[0]), load_json(read[1]), read[2].strip()
            )
        elif kind == "approval":
            found = problems_approval(load_json(read[0]), load_json(read[1]))
        elif kind == "inventory":
            found = problems_inventory(args.root, read[0])
        elif kind == "export":
            allowed = {w for w in read[-1].split() if _hex(w)}
            found = problems_export(dict(zip(args.files[:-1], read[:-1])), allowed)
        else:
            found = problems_closure_record(load_json(read[0]), now=now)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("render")
    one.add_argument("out")
    inv = sub.add_parser("inventory")
    inv.add_argument("root")
    dig = sub.add_parser("digest", help="the consent digest a signature must carry")
    dig.add_argument("manifest")
    two = sub.add_parser("check")
    two.add_argument("kind", choices=KINDS)
    two.add_argument("files", nargs="+")
    two.add_argument("--phase", choices=("before", "during", "after"), default="before")
    two.add_argument("--stage", choices=STAGES, default="record")
    two.add_argument(
        "--now", help="UTC time of the check, for tests only (default: the real clock)"
    )
    two.add_argument("--root", help="repository root, for check inventory")
    args = parser.parse_args(argv)
    if args.cmd == "render":
        sys.stdout.write(render(args.out))
        return 0
    if args.cmd == "inventory":
        sys.stdout.write(inventory(args.root))
        return 0
    if args.cmd == "digest":
        sys.stdout.write(
            consent_digest(load_json(Path(args.manifest).read_text())) + "\n"
        )
        return 0
    kind = args.kind
    now = _utc(args.now) if args.now else None
    try:
        found = _run_check(kind, args, now)
    except (
        ValueError,
        OSError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as error:
        found = [f"the input is not usable ({type(error).__name__}: {str(error)[:80]})"]
    print(
        json.dumps(
            {
                "kind": kind,
                "phase": args.phase,
                "stage": args.stage,
                "ok": not found,
                "problems": found,
            },
            indent=2,
        )
    )
    return 0 if not found else 1


if __name__ == "__main__":
    sys.exit(main())
