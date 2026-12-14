"""PostgreSQL migrations and atomic channel configuration operations."""

import argparse
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import Channel, ChannelCreate, Config, ConfigWrite, Status
from .settings import Settings

MIGRATIONS = Path(__file__).with_name("migrations")
FIELDS = "id, slot, configuration, revision, passphrase_ciphertext IS NOT NULL AS has_passphrase"


class RevisionMismatch(Exception):
    """The supplied revision is stale."""


class ProfileViolation(Exception):
    """The binding is outside the permitted local test range."""


def connect(settings: Settings):
    """Open a bounded database connection without exposing its DSN."""
    return psycopg.connect(
        settings.dsn,
        row_factory=dict_row,
        connect_timeout=5,
        options="-c statement_timeout=5000 -c lock_timeout=4000",
    )


def migrate(settings: Settings) -> None:
    """Apply immutable SQL versions transactionally under a database lock."""
    versions = {
        path.name: (path.read_text(), sha256(path.read_bytes()).hexdigest())
        for path in sorted(MIGRATIONS.glob("*.sql"))
    }
    if not versions:
        raise RuntimeError("no SQL migrations available")
    with connect(settings) as db:
        db.execute("SELECT pg_advisory_xact_lock(1263292240, 1)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version text PRIMARY KEY, checksum text NOT NULL, "
            "applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = {
            row["version"]: row["checksum"]
            for row in db.execute("SELECT version, checksum FROM schema_migrations")
        }
        if any(
            name not in versions or versions[name][1] != checksum
            for name, checksum in applied.items()
        ):
            raise RuntimeError("unknown or changed database migration")
        for name, (sql, checksum) in versions.items():
            if name not in applied:
                db.execute(sql)
                db.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                    (name, checksum),
                )


def channel_view(row: dict) -> Channel:
    """Construct a typed response using public database fields only."""
    config = Config.model_validate(row["configuration"])
    return Channel(
        id=row["id"],
        slot=row["slot"],
        configuration=config,
        revision=row["revision"],
        passphrase_configured=row["has_passphrase"],
        status=Status(desired_state=config.desired_state),
    )


def list_channels(settings: Settings) -> list[Channel]:
    """Read existing channel slots in ascending order."""
    with connect(settings) as db:
        return [
            channel_view(row)
            for row in db.execute(f"SELECT {FIELDS} FROM channels ORDER BY slot")
        ]


def get_channel(settings: Settings, channel_id: UUID) -> Channel | None:
    """Read one channel using its stable UUID."""
    with connect(settings) as db:
        row = db.execute(
            f"SELECT {FIELDS} FROM channels WHERE id = %s", (channel_id,)
        ).fetchone()
        return channel_view(row) if row else None


def save_channel(
    settings: Settings,
    payload: ConfigWrite,
    actor: str,
    *,
    channel_id: UUID | None = None,
    revision: int | None = None,
) -> Channel | None:
    """Commit port reservation, configuration, encryption and audit together."""
    with connect(settings) as db:
        if channel_id is None:
            if not isinstance(payload, ChannelCreate):
                raise TypeError("creation requires a channel slot")
            slot = payload.slot
            channel_id = uuid4()
        else:
            row = db.execute(
                "SELECT slot, revision FROM channels WHERE id = %s FOR UPDATE",
                (channel_id,),
            ).fetchone()
            if row is None:
                return None
            if row["revision"] != revision:
                raise RevisionMismatch
            slot = row["slot"]

        config = payload.model_dump(mode="json", exclude={"passphrase", "slot"})
        local = settings.profile == "local"
        port = payload.bind_port or (12020 if local else 10020) + slot - 1
        if local and (not payload.bind_host.is_loopback or not 12020 <= port <= 12029):
            raise ProfileViolation
        config["bind_port"] = port
        secret_changed = "passphrase" in payload.model_fields_set
        ciphertext = (
            settings.cipher.encrypt(payload.passphrase.get_secret_value().encode())
            if payload.passphrase is not None
            else None
        )
        action = ("set" if ciphertext else "cleared") if secret_changed else "unchanged"
        if revision is None:
            row = db.execute(
                "INSERT INTO channels (id, slot, configuration, bind_port, enabled, passphrase_ciphertext) "
                f"VALUES (%s,%s,%s,%s,%s,%s) RETURNING {FIELDS}",
                (channel_id, slot, Jsonb(config), port, payload.enabled, ciphertext),
            ).fetchone()
        else:
            row = db.execute(
                "UPDATE channels SET configuration=%s, bind_port=%s, enabled=%s, revision=revision+1, "
                "passphrase_ciphertext=CASE WHEN %s THEN %s ELSE passphrase_ciphertext END "
                f"WHERE id=%s RETURNING {FIELDS}",
                (
                    Jsonb(config),
                    port,
                    payload.enabled,
                    secret_changed,
                    ciphertext,
                    channel_id,
                ),
            ).fetchone()
        db.execute(
            "INSERT INTO channel_audit (channel_id, revision, actor, configuration, passphrase_action) "
            "VALUES (%s,%s,%s,%s,%s)",
            (channel_id, row["revision"], actor, Jsonb(config), action),
        )
        return channel_view(row)


def main() -> None:
    """Apply database migrations without printing sensitive diagnostics."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args()
    try:
        migrate(Settings.load())
    except (OSError, ValueError, KeyError, RuntimeError, psycopg.Error):
        parser.exit(
            1,
            "Migration failed. Check private settings, database availability and migration versions.\n",
        )


if __name__ == "__main__":
    main()
