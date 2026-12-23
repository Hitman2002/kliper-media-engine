#!/usr/bin/env python3
"""LAB-0A network package: rendering and read-only checks. Nothing here changes a network, a VM or a guest.

render OUT_DIR        write the files the package consists of (units, rules, QEMU arguments, guest scripts)
check KIND FILE...    read-only validation of files the owner collected (see KINDS). Exit 0 only if everything holds.

Every check is a pure function over text or JSON, so the package is tested with synthetic fixtures. The
real run executes only the read-only commands listed in the runbook and feeds their output to these checks.
Tokens are never read: only SHA-256 digests, and only in the shape of a tokens.json entry.
"""

import argparse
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

SOCKET_UNIT = f"""[Unit]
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

PROXY_UNIT = f"""[Unit]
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

GUEST_APPLY = f"""#!/bin/sh
# Guest console only. Default: print the plan. Change the guest only with --apply AND a written approval reference.
set -eu
[ "$(id -u)" = 0 ] || {{ echo 'run as root on the guest console' >&2; exit 2; }}
here=$(cd "$(dirname "$0")" && pwd)
if [ "${{1:-}}" != "--apply" ] || [ -z "${{LAB0A_APPROVAL_REF:-}}" ]; then
  echo "PLAN (nothing changed): install kliper-lab0a-proxy.socket/.service, load nft table {TABLE}, start the socket."
  echo "Apply needs: --apply and LAB0A_APPROVAL_REF=<written approval>."
  exit 0
fi
( cd "$here" && sha256sum -c SHA256SUMS ) || {{ echo 'package hashes differ' >&2; exit 3; }}
nft list ruleset > /root/lab0a-ruleset.before
ss -ltn > /root/lab0a-ss.before
install -m 0644 "$here/kliper-lab0a-proxy.socket" /etc/systemd/system/kliper-lab0a-proxy.socket
install -m 0644 "$here/kliper-lab0a-proxy.service" /etc/systemd/system/kliper-lab0a-proxy.service
nft -c -f "$here/guest-rules.nftconf"
nft -f "$here/guest-rules.nftconf"
systemctl daemon-reload
systemctl enable --now kliper-lab0a-proxy.socket
ss -ltn
"""

GUEST_ROLLBACK = f"""#!/bin/sh
# Guest console only. Removes everything the package added. Default: print the plan.
set -eu
[ "$(id -u)" = 0 ] || {{ echo 'run as root on the guest console' >&2; exit 2; }}
if [ "${{1:-}}" != "--apply" ]; then
  echo "PLAN (nothing changed): stop and remove the LAB-0A socket and proxy, delete nft table {TABLE},"
  echo "remove the {ACTOR} entry from tokens.json, restart kliper-api only."
  exit 0
fi
systemctl disable --now kliper-lab0a-proxy.socket kliper-lab0a-proxy.service 2>/dev/null || true
rm -f /etc/systemd/system/kliper-lab0a-proxy.socket /etc/systemd/system/kliper-lab0a-proxy.service
systemctl daemon-reload
nft delete table inet {TABLE} 2>/dev/null || true
# tokens.json: drop only the entry of the actor {ACTOR}; the path is passed by the owner
if [ -n "${{LAB0A_TOKENS_JSON:-}}" ]; then
  python3 -I - "$LAB0A_TOKENS_JSON" <<'PY'
import json, sys
path = sys.argv[1]
data = json.load(open(path))
items = data if isinstance(data, list) else data["tokens"]
kept = [e for e in items if e.get("actor") != "{ACTOR}"]
json.dump(kept if isinstance(data, list) else {{**data, "tokens": kept}}, open(path, "w"), indent=2)
PY
  systemctl restart kliper-api.service
fi
ss -ltn
nft list ruleset
"""

FILES = {
    "kliper-lab0a-proxy.socket": SOCKET_UNIT,
    "kliper-lab0a-proxy.service": PROXY_UNIT,
    "guest-rules.nftconf": NFT_RULES,
    "qemu-net-apply.args": " ".join(QEMU_APPLY) + "\n",
    "qemu-net-rollback.args": " ".join(QEMU_ROLLBACK) + "\n",
    "tokens-entry.template.json": json.dumps(TOKEN_ENTRY_TEMPLATE, indent=2) + "\n",
    "adapter-config.example.json": json.dumps(ADAPTER_EXAMPLE, indent=2) + "\n",
    "guest-apply.sh": GUEST_APPLY,
    "guest-rollback.sh": GUEST_ROLLBACK,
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


def problems_manifest(manifest, final=True):
    """The shared manifest. final=True: ready to sign (everything filled, hashes equal, rotation first)."""
    found = []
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
    engine = manifest.get("engine", {})
    if engine.get("package_sha256_installed") != engine.get("package_sha256_expected"):
        found.append("engine.package_sha256_installed differs from expected")
    for name in HASH_FIELDS_ENGINE:
        entry = engine.get("files_installed", {}).get(name, {})
        if not entry.get("installed") or entry.get("installed") != entry.get(
            "expected"
        ):
            found.append(
                f"engine.files_installed.{name}: installed does not equal expected"
            )
    if engine.get("auto_recovery") is not False:
        found.append("engine.auto_recovery must be false")
    for field in ("disk_sha256_before",):
        if not isinstance(engine.get(field), str) or not HEX64.fullmatch(
            engine.get(field) or ""
        ):
            found.append(f"engine.{field} is not a SHA-256")
    clipper = manifest.get("clipper", {})
    for field in (
        "version",
        "commit",
        "build_artifact_sha256",
        "probe_sha256",
        "client_config_sha256",
    ):
        if not clipper.get(field):
            found.append(f"clipper.{field} is empty")
    probe = manifest.get("probe", {})
    if not HEX64.fullmatch(probe.get("sha256") or ""):
        found.append("probe.sha256 is not a SHA-256")
    slot = manifest.get("slot01", {})
    if not re.fullmatch(r"[0-9a-f]{8}", slot.get("id8") or ""):
        found.append("slot01.id8 must be the first 8 characters of the UUID")
    rotation = manifest.get("rotation", {})
    try:
        done = datetime.datetime.fromisoformat(
            (rotation.get("done_at_utc") or "").replace("Z", "+00:00")
        )
        net = datetime.datetime.fromisoformat(
            (rotation.get("network_enabled_at_utc") or "").replace("Z", "+00:00")
        )
        if not done < net:
            found.append("rotation must be finished before the network is enabled")
    except ValueError:
        found.append("rotation times are missing or not UTC timestamps")
    if rotation.get("sec_inc_lab_1_done_before_network") is not True:
        found.append("rotation.sec_inc_lab_1_done_before_network must be true")
    window = manifest.get("window", {})
    phases = window.get("phases_minutes", {})
    try:
        start = datetime.datetime.fromisoformat(
            (window.get("start_utc") or "").replace("Z", "+00:00")
        )
        end = datetime.datetime.fromisoformat(
            (window.get("end_utc") or "").replace("Z", "+00:00")
        )
        if (end - start) != datetime.timedelta(minutes=sum(phases.values())) or sum(
            phases.values()
        ) != 60:
            found.append("the window must be exactly 60 minutes (15/15/20/10)")
    except ValueError:
        found.append("window times are missing or not UTC timestamps")
    signed = manifest.get("signed_off_by", {})
    if not signed.get("engine") or not signed.get("clipper"):
        found.append("both sides must sign off")
    return found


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
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    one = sub.add_parser("render")
    one.add_argument("out")
    two = sub.add_parser("check")
    two.add_argument("kind", choices=KINDS)
    two.add_argument("files", nargs="+")
    two.add_argument("--phase", choices=("before", "during", "after"), default="before")
    args = parser.parse_args(argv)
    if args.cmd == "render":
        sys.stdout.write(render(args.out))
        return 0
    read = [Path(f).read_text() for f in args.files]
    kind = args.kind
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
        found = problems_adapter(json.loads(read[0]))
    elif kind == "manifest":
        found = problems_manifest(json.loads(read[0]))
    else:
        found = problems_closure(json.loads(read[0]))
    print(
        json.dumps(
            {"kind": kind, "phase": args.phase, "ok": not found, "problems": found},
            indent=2,
        )
    )
    return 0 if not found else 1


if __name__ == "__main__":
    sys.exit(main())
