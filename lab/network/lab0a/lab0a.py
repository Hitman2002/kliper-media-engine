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
NFT_LOAD = f"table inet {TABLE}\ndelete table inet {TABLE}\n" + NFT_RULES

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
    if config.get("base_url") != BASE_URL:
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
    if config.get("methods") != ["GET"]:
        found.append("methods must be exactly [GET]")
    if config.get("routes") != list(ROUTES):
        found.append("routes must be exactly the six documented GET routes")
    if config.get("poll_interval_seconds") != 5 or isinstance(
        config.get("poll_interval_seconds"), bool
    ):
        found.append("poll_interval_seconds must be 5")
    if config.get("freshness_seconds") != 15 or isinstance(
        config.get("freshness_seconds"), bool
    ):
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


def problems_manifest(manifest, final=True, stage="record", now=None):
    """The shared manifest, in three stages that are checked against what really exists at that moment.

    draft   everything the parties can know before signing is present and consistent; no signature, no execution.
    consent draft + both signatures, each bound to this exact content; no execution yet (network_enabled_at is null).
    record  consent + the execution record (network enabled, closure), in UTC order, none of it in the future.

    final=False only scans for credential-shaped content (the empty template). A manifest that is not shaped as
    documented is a controlled failure, never an exception.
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
    try:
        found += _manifest_contract(manifest, stage, now)
    except (AttributeError, TypeError, KeyError, ValueError) as error:
        found.append(
            f"the manifest is not shaped as documented ({type(error).__name__})"
        )
    return found


def _manifest_contract(manifest, stage, now):
    found = []
    now = _clock(now)

    def section(name):
        value = manifest.get(name)
        if not isinstance(value, dict):
            found.append(f"{name} is missing or not an object")
            return {}
        return value

    engine, clipper, probe = section("engine"), section("clipper"), section("probe")
    slot, rotation, window = section("slot01"), section("rotation"), section("window")
    package = section("package")
    # --- engine identity: equal to the pinned package 2 references, measured values equal to them
    for key in (
        "package_sha256_expected",
        "source_commit",
        "base_commit",
        "migrations",
    ):
        if engine.get(key) != PINNED_ENGINE[key]:
            found.append(f"engine.{key} is not the pinned package 2 value")
    if (
        engine.get("package_sha256_installed")
        != PINNED_ENGINE["package_sha256_expected"]
    ):
        found.append("engine.package_sha256_installed differs from the pinned package")
    installed = engine.get("files_installed")
    if not isinstance(installed, dict) or set(installed) != set(PINNED_ENGINE["files"]):
        found.append("engine.files_installed must list exactly the six pinned files")
        installed = {}
    for name, pinned in PINNED_ENGINE["files"].items():
        entry = installed.get(name) or {}
        if entry.get("expected") != pinned:
            found.append(
                f"engine.files_installed.{name}: expected is not the pinned hash"
            )
        if not _hex(entry.get("installed")) or entry.get("installed") != pinned:
            found.append(
                f"engine.files_installed.{name}: installed does not equal the pinned hash"
            )
    if engine.get("auto_recovery") is not False:
        found.append("engine.auto_recovery must be false")
    if not _hex(engine.get("disk_sha256_before")):
        found.append("engine.disk_sha256_before is not a SHA-256")
    # --- clipper and the shared probe: one identity, equal on both sides
    for field in ("version", "build_artifact_sha256", "client_config_sha256"):
        if not clipper.get(field) or (
            field.endswith("sha256") and not _hex(clipper.get(field))
        ):
            found.append(f"clipper.{field} is empty or malformed")
    if not _hex(clipper.get("commit"), 40):
        found.append("clipper.commit must be a full 40-character commit")
    if not _hex(probe.get("sha256")) or probe.get("sha256") != clipper.get(
        "probe_sha256"
    ):
        found.append("probe.sha256 and clipper.probe_sha256 must be the same SHA-256")
    if not _hex(probe.get("repo_commit"), 40):
        found.append("probe.repo_commit must be a full 40-character commit")
    if (
        probe.get("mode") != "live"
        or probe.get("file") != "probe/clipper_lab0a_probe.py"
    ):
        found.append("probe must be the live mode of probe/clipper_lab0a_probe.py")
    # --- the reviewed package version this manifest is tied to
    if not _hex(package.get("git_commit"), 40):
        found.append("package.git_commit must be the full reviewed commit")
    if not _hex(package.get("inventory_sha256")):
        found.append("package.inventory_sha256 is not a SHA-256")
    if not isinstance(package.get("approval_ref"), str) or not package.get(
        "approval_ref"
    ):
        found.append("package.approval_ref is empty")
    # --- slot 01 identity, read from the guest console before signing
    if not (
        isinstance(slot.get("id8"), str) and re.fullmatch(r"[0-9a-f]{8}", slot["id8"])
    ):
        found.append("slot01.id8 must be the first 8 characters of the UUID")
    if not _hex(slot.get("uuid_sha256")):
        found.append(
            "slot01.uuid_sha256 (SHA-256 of the full UUID read on the console) is missing"
        )
    for key, value in EXPECTED_SLOT.items():
        if slot.get(key if key.startswith("expected_") else "expected_" + key) != value:
            found.append(f"slot01.expected_{key} must be {value!r}")
    # --- window: exact phases, exact length, UTC
    phases = window.get("phases_minutes")
    if (
        not isinstance(phases, dict)
        or phases != PHASES
        or any(isinstance(v, bool) or not isinstance(v, int) for v in phases.values())
    ):
        found.append(f"window.phases_minutes must be exactly {PHASES}")
    start = _utc(window.get("start_utc"))
    end = _utc(window.get("end_utc"))
    if end - start != datetime.timedelta(minutes=sum(PHASES.values())):
        found.append("the window must be exactly 60 minutes")
    # --- rotation first, as an event that has already happened
    done = _utc(rotation.get("done_at_utc"))
    if rotation.get("sec_inc_lab_1_done_before_network") is not True:
        found.append("rotation.sec_inc_lab_1_done_before_network must be true")
    if done > now:
        found.append(
            "rotation.done_at_utc is in the future: an event that has not happened"
        )
    if done >= start:
        found.append("rotation must be finished before the window starts")
    # --- signatures: bound to this content, identities confirmed by the other side, before any change
    signed = manifest.get("signed_off_by") or {}
    confirmed = manifest.get("identity_confirmed_by") or {}
    signed_at = []
    if stage == "draft":
        if signed:
            found.append("a draft must not carry signatures")
    else:
        digest = consent_digest(manifest)
        for side in SIGNERS:
            entry = signed.get(side)
            if not isinstance(entry, dict) or set(entry) != {
                "signer",
                "signed_at_utc",
                "statement_sha256",
            }:
                found.append(
                    f"signed_off_by.{side} must hold signer, signed_at_utc and statement_sha256"
                )
                continue
            if not entry["signer"] or not isinstance(entry["signer"], str):
                found.append(f"signed_off_by.{side}.signer is empty")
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
            checker = confirmed.get(side)
            if (
                not isinstance(checker, str)
                or not checker
                or checker == entry["signer"]
            ):
                found.append(
                    f"identity_confirmed_by.{side}: the signer must be confirmed by someone else"
                )
    # --- execution record
    enabled = rotation.get("network_enabled_at_utc")
    record = manifest.get("record")
    if stage in ("draft", "consent"):
        if enabled is not None or record not in (None, {}):
            found.append(
                "no execution may be recorded before the change: network_enabled_at_utc and record must be empty"
            )
    else:
        if not isinstance(record, dict):
            found.append("record is missing")
            record = {}
        on = _utc(enabled)
        closed = _utc(record.get("closed_at_utc"))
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


# Closure as an ordered chain of facts that must each be proven, not asserted. The order is the agreed one:
# the identity is withdrawn first, the API is reloaded, the owner of the token proves the refusal while the path
# still exists (no token is shared), the token file is destroyed, then the path is closed, then the proofs.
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


def problems_closure_record(record, now=None):
    """record: {"steps": {name: {"at_utc", "evidence_sha256"}}, "revocation": {...}|None, "disk_restored_from_copy",
    "rotation_reconfirmed", "closed_at_utc"}. A step is proven by a time and by the hash of the captured output."""
    found = []
    if not isinstance(record, dict) or not isinstance(record.get("steps"), dict):
        return ["the closure record has no steps"]
    now = _clock(now)
    previous = None
    for name in CLOSURE_ORDER:
        entry = record["steps"].get(name)
        if not isinstance(entry, dict) or not _hex(entry.get("evidence_sha256")):
            found.append(
                f"{name}: no evidence (a SHA-256 of the captured output is required)"
            )
            continue
        try:
            at = _utc(entry.get("at_utc"))
        except ValueError:
            found.append(f"{name}: at_utc is not a UTC timestamp")
            continue
        if at > now:
            found.append(f"{name}: at_utc is in the future")
        if previous is not None and at < previous[1]:
            found.append(
                f"{name}: happened before {previous[0]}, the agreed order is broken"
            )
        previous = (name, at)
    extra = set(record["steps"]) - set(CLOSURE_ORDER)
    if extra:
        found.append(f"unknown closure steps: {sorted(extra)}")
    revocation = record.get("revocation")
    if revocation is None:
        found.append(
            "revocation is unconfirmed: the refusal of the old token was not proven; open an incident"
        )
    else:
        found += problems_revocation(
            revocation,
            record["steps"].get("api_reloaded"),
            record["steps"].get("units_and_rules_removed"),
        )
    if (
        record.get("disk_restored_from_copy") is True
        and record.get("rotation_reconfirmed") is not True
    ):
        found.append(
            "the disk was restored from a copy: the rotation (B2) must be confirmed again before any future network"
        )
    try:
        closed = _utc(record.get("closed_at_utc"))
        last = _utc(record["steps"]["disk_hash_after"]["at_utc"])
        if closed < last or closed > now:
            found.append(
                "closed_at_utc must be after the last step and not in the future"
            )
    except (ValueError, KeyError, TypeError):
        found.append("closed_at_utc is missing or not a UTC timestamp")
    return found


def problems_revocation(report, reloaded, removed):
    """The Clipper side's one-line report of a single GET with the old token, made after the API reload and before the
    path was closed. Only the outcome is reported; the token never leaves its owner."""
    found = []
    if not isinstance(report, dict) or set(report) != {
        "requested_at_utc",
        "route",
        "status",
        "body",
    }:
        return [
            "the revocation report must hold requested_at_utc, route, status and body"
        ]
    if report["route"] != "/api/v1/channels":
        found.append("the revocation proof must be the list route")
    if (
        report["status"] != 401
        or isinstance(report["status"], bool)
        or report["body"] != REVOKED_BODY
    ):
        found.append(
            "revocation: the old token must get 401 with the documented body (a refused connection is not a 401)"
        )
    try:
        at = _utc(report["requested_at_utc"])
        if not (reloaded and at > _utc(reloaded["at_utc"])):
            found.append("the revocation request must come after the API reload")
        if removed and at >= _utc(removed["at_utc"]):
            found.append("the revocation request must come before the path was closed")
    except (ValueError, KeyError, TypeError):
        found.append("the revocation report has an invalid time")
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


def problems_identity_binding(manifest, adapter, uuid):
    """The manifest, the adapter configuration and the UUID read on the guest console are one and the same identity."""
    found = []
    if not isinstance(uuid, str) or not UUID.fullmatch(uuid):
        return ["the discovered UUID is not a UUID"]
    slot = manifest.get("slot01", {})
    if slot.get("id8") != uuid[:8]:
        found.append("slot01.id8 is not the start of the discovered UUID")
    if slot.get("uuid_sha256") != sha256(uuid):
        found.append("slot01.uuid_sha256 is not the SHA-256 of the discovered UUID")
    found += problems_adapter(adapter, uuid)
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
    "token-file",
    "export",
)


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
            consent_digest(json.loads(Path(args.manifest).read_text())) + "\n"
        )
        return 0
    kind = args.kind
    now = _utc(args.now) if args.now else None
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
                json.loads(read[0]), json.loads(read[1]) if len(read) > 1 else ()
            )
        elif kind == "adapter":
            found = problems_adapter(
                json.loads(read[0]), read[1].strip() if len(read) > 1 else None
            )
        elif kind == "manifest":
            found = problems_manifest(json.loads(read[0]), stage=args.stage, now=now)
        elif kind == "identity":
            found = problems_identity_binding(
                json.loads(read[0]), json.loads(read[1]), read[2].strip()
            )
        elif kind == "inventory":
            found = problems_inventory(args.root, read[0])
        elif kind == "export":
            allowed = {w for w in read[-1].split() if _hex(w)}
            found = problems_export(dict(zip(args.files[:-1], read[:-1])), allowed)
        else:
            found = problems_closure_record(json.loads(read[0]), now=now)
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
