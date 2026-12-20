"""Run the real control plane against a disposable local database for frontend development.

Usage goes through scripts/dev-api.sh, which owns the PostgreSQL container. Nothing here starts
a media process. With --queue-lifecycle a stand-in lab gate lets Start/Stop of slot 01 return
202 and a queued operation; no supervisor runs, so the operation never progresses.
"""

import argparse
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_hex, token_urlsafe
import sys

from cryptography.fernet import Fernet
from psycopg import sql
from psycopg.conninfo import make_conninfo
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from control_plane.app import create_app  # noqa: E402
from control_plane.database import connect, migrate  # noqa: E402
from control_plane.settings import Credential, Settings  # noqa: E402


class QueueOnlyGate:
    """Development stand-in for LabGate. It only admits the request into the queue."""

    def active(self) -> bool:
        return True


def provision(admin: Settings) -> dict[str, Settings]:
    """Create roles, ACL and schema in the empty throwaway database."""
    roles = {}
    with connect(admin) as db:
        for name in ("bootstrap.sql", "database_acl.sql"):
            db.execute((ROOT / "control_plane" / name).read_text())
        for role in ("kl_migrator", "kl_api"):
            password = token_hex(24)
            db.execute(
                sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)
                )
            )
            roles[role] = replace(
                admin, dsn=make_conninfo(admin.dsn, user=role, password=password)
            )
    migrate(roles["kl_migrator"])
    return roles


def seed_host(admin: Settings) -> None:
    """Enqueue needs a host row that a supervisor would write. None runs here."""
    with connect(admin) as db:
        db.execute(
            "INSERT INTO lifecycle.host VALUES(true, gen_random_uuid(), gen_random_uuid(), 0)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18081)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--queue-lifecycle", action="store_true")
    args = parser.parse_args()

    token = token_urlsafe(32)
    credential = Credential("dev-manage", "manage", sha256(token.encode()).hexdigest())
    admin = Settings(
        os.environ["KLIPER_DEV_ADMIN_DSN"],
        Fernet(Fernet.generate_key()),
        (credential,),
        "local",
    )
    settings = provision(admin)["kl_api"]
    if args.queue_lifecycle:
        seed_host(admin)
    descriptor = os.open(args.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write(token)
    print(f"API on http://127.0.0.1:{args.port}, token in {args.token_file}", flush=True)
    gate = QueueOnlyGate() if args.queue_lifecycle else None
    uvicorn.run(
        create_app(settings, gate),
        host="127.0.0.1",
        port=args.port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
