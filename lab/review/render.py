"""Offline slot 01 staging. Never executes or installs generated instructions."""

import hashlib
import json
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent


def render(out):
    """Create only a fresh unprivileged scratch directory with templates and inventory."""
    if out.is_absolute() or ".." in out.parts or len(out.parts) != 1:
        raise ValueError(
            "provide a new directory name in the current working directory"
        )
    out.mkdir(mode=0o700)
    for path in BASE.glob("*.service"):
        text = path.read_text().replace("%i", "01")
        if any(
            line.startswith(
                ("Requires=", "Wants=", "BindsTo=", "Upholds=", "[Install]")
            )
            for line in text.splitlines()
        ):
            raise ValueError("unexpected activation edge")
        (out / path.name.replace("@.", "@01.")).write_text(text)
    for name in (
        "10-kliper-lab.rules",
        "tmpfiles.conf",
        "gateway-01.json",
        "reader.nft",
    ):
        (out / name).write_bytes((BASE / name).read_bytes())
    (out / "gateway.nft").write_text(
        (BASE / "gateway.nft.in")
        .read_text()
        .replace("${SLOT_IP}", "10.63.0.1")
        .replace("${LOCAL_UDP}", "12020")
    )
    (out / "mtx.nft").write_text(
        "".join(
            line
            for line in (BASE / "mtx.nft").read_text().splitlines(True)
            if 'iifname "m' not in line or '"m01"' in line
        )
    )
    media = (BASE / "mediamtx.yml.in").read_text().split("  - user: publish02")[0]
    (out / "mediamtx.yml.in").write_text(
        media + "paths:\n  ch01: {source: publisher}\n"
    )
    users = {
        "api": 24101,
        "supervisor": 24102,
        "broker": 24103,
        "mtx": 24104,
        "authority": 24105,
        "reader": 24106,
        "source": 24107,
        "gw01": 24201,
    }
    (out / "kliper.conf").write_text(
        "g kl-db 24112\ng kl-ipc 24110\ng kl-proof 24111\n"
        + "".join(
            f"u kl-{role} {uid} - /nonexistent /usr/sbin/nologin\n"
            for role, uid in users.items()
        )
    )
    inventory = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.iterdir())
    }
    (out / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
    (out / "journal.jsonl").write_text("")


def render_caller(out):
    """Stage only the Caller profile additions. The Listener package is rendered by render()."""
    if out.is_absolute() or ".." in out.parts or len(out.parts) != 1:
        raise ValueError(
            "provide a new directory name in the current working directory"
        )
    caller = BASE / "caller"
    out.mkdir(mode=0o700)
    (out / "gateway-01-caller.json").write_bytes(
        (caller / "gateway-01-caller.json").read_bytes()
    )
    (out / "kliper-source-listener.service").write_bytes(
        (caller / "kliper-source-listener.service").read_bytes()
    )
    (out / "gateway-caller.nft").write_text(
        (caller / "gateway.nft.in")
        .read_text()
        .replace("${SLOT_IP}", "10.63.0.1")
        .replace("${LOCAL_UDP}", "12020")
        .replace("${PEER_UDP}", "12021")
    )
    inventory = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.iterdir())
    }
    (out / "inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")


if __name__ == "__main__":
    if sys.argv[2:] == ["caller"]:
        render_caller(Path(sys.argv[1]))
    else:
        render(Path(sys.argv[1]))
