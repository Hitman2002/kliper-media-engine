"""PostgreSQL migrations and atomic channel configuration operations."""

import argparse
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from cryptography.fernet import InvalidToken
import psycopg
from pydantic import ValidationError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import (
    Channel,
    ChannelCreate,
    Config,
    ConfigPatch,
    ConfigWrite,
    Status,
)
from .policy import (
    InvalidConfiguration as InvalidConfiguration,
    ProfileViolation as ProfileViolation,
    enforce_profile,
)
from .settings import Settings

MIGRATIONS = Path(__file__).with_name("migrations")
FIELDS = "id, slot, configuration, revision, desired_state, has_passphrase, (SELECT to_jsonb(r) FROM lifecycle.runtime r WHERE r.channel=channels.id) AS runtime"


class LifecycleConflict(Exception):
    """A runtime reservation or pending operation blocks this change."""


class RevisionMismatch(Exception):
    """The supplied revision is stale."""


class InvalidStoredConfiguration(Exception):
    """Stored state or credentials failed a compatibility check."""


def connect(settings: Settings):
    """Open a bounded database connection without exposing its DSN."""
    # READ COMMITTED is requested twice, on purpose: as the session default and as the explicit BEGIN
    # level of every transaction. A writer that waits for lifecycle lock 2 must see what the previous
    # lock holder committed. Under REPEATABLE READ its snapshot would predate the wait (R-24).
    db = psycopg.connect(
        settings.dsn,
        row_factory=dict_row,
        connect_timeout=5,
        options=(
            "-c statement_timeout=5000 -c lock_timeout=4000 "
            "-c default_transaction_isolation=read\\ committed"
        ),
    )
    db.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
    return db


def migration_files() -> dict[str, tuple[str, str]]:
    """Read immutable migrations and their checksums."""
    return {
        path.name: (path.read_text(), sha256(path.read_bytes()).hexdigest())
        for path in sorted(MIGRATIONS.glob("*.sql"))
    }


def schema_versions(db) -> dict[str, str]:
    """Return installed versions and checksums."""
    return {
        row["version"]: row["checksum"]
        for row in db.execute("SELECT version, checksum FROM schema_migrations")
    }


def check_readiness(settings: Settings) -> None:
    """Require the exact schema and the pinned migration key."""
    with connect(settings) as db:
        expected = {name: checksum for name, (_, checksum) in migration_files().items()}
        if not expected or expected != schema_versions(db):
            raise InvalidStoredConfiguration
        db.execute("SELECT id FROM lifecycle.channels LIMIT 0")
        probe = db.execute("SELECT probe FROM lifecycle.key_probe").fetchone()
        try:
            if not probe or settings.cipher.decrypt(probe["probe"]) != b"kliper-key-v1":
                raise InvalidStoredConfiguration
        except InvalidToken:
            raise InvalidStoredConfiguration from None


def install_probe(db, settings: Settings) -> None:
    """Verify legacy ciphertext once under the migrator, then pin a non-secret canary."""
    for row in db.execute(
        "SELECT passphrase_ciphertext FROM public.channels WHERE passphrase_ciphertext IS NOT NULL"
    ):
        try:
            settings.cipher.decrypt(row["passphrase_ciphertext"])
        except InvalidToken:
            raise InvalidStoredConfiguration from None
    db.execute(
        "INSERT INTO lifecycle.key_probe VALUES(true,%s)",
        (settings.cipher.encrypt(b"kliper-key-v1"),),
    )


def migrate(settings: Settings) -> None:
    """Apply immutable SQL versions transactionally under a database lock."""
    versions = migration_files()
    if not versions:
        raise RuntimeError("no SQL migrations available")
    with connect(settings) as db:
        db.execute("SET LOCAL ROLE kl_owner")
        db.execute("SET LOCAL search_path=public,pg_temp")
        if (
            db.execute("SELECT current_setting('transaction_isolation') v").fetchone()[
                "v"
            ]
            != "read committed"
        ):
            raise RuntimeError("migrations require READ COMMITTED")
        db.execute("SELECT pg_advisory_xact_lock(1263292240, 1)")
        # Lifecycle writers hold lock 2. Migrations and the 007 rollback take 1 then 2, in that order
        # only, so a schema change never overlaps an in-flight lifecycle write (no cycle possible).
        db.execute("SELECT pg_advisory_xact_lock(1263292240, 2)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version text PRIMARY KEY, checksum text NOT NULL, "
            "applied_at timestamptz NOT NULL DEFAULT now())"
        )
        applied = schema_versions(db)
        if applied != {
            name: versions[name][1] for name in list(versions)[: len(applied)]
        }:
            raise RuntimeError("unknown, missing or changed database migration")
        for name, (sql, checksum) in versions.items():
            if name not in applied:
                db.execute(sql)
                if name == "003_operations.sql":
                    install_probe(db, settings)
                db.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                    (name, checksum),
                )


def runtime_status(row: dict) -> Status:
    """Never present stale, unowned or quarantined observations as live evidence."""
    r = row["runtime"]
    quarantined = bool(r["quarantine_reason"])
    reliable = bool(
        r["fresh"] and not quarantined and r["process_health"] not in (None, "unknown")
    )
    return Status(
        desired_state=row["desired_state"],
        reliable=reliable,
        quarantined=quarantined,
        source=("systemd" if r["systemd_observer"] else "simulation")
        if r["observed_at"]
        else "none",
        observed_state="orphaned"
        if quarantined
        else r["observed_state"]
        if reliable
        else "unknown",
        process_health=r["process_health"] if reliable else "unknown",
        exit_confirmed=reliable and r["process_health"] in ("inactive", "exited"),
        applied_revision=r["applied_revision"] if reliable else None,
        **{
            k: r[k]
            for k in (
                "age_seconds",
                "runtime_generation",
                "last_confirmed_state",
                "last_confirmed_health",
                "confirmed_at",
                "confirmed_generation",
                "quarantine_reason",
                "quarantine_since",
                "quarantine_generation",
            )
        },
    )


def channel_view(row: dict) -> Channel:
    """Construct a typed response using public database fields only."""
    try:
        return Channel(
            id=row["id"],
            slot=row["slot"],
            configuration=Config.model_validate(row["configuration"]),
            revision=row["revision"],
            passphrase_configured=row["has_passphrase"],
            status=runtime_status(row),
        )
    except ValidationError:
        raise InvalidStoredConfiguration from None


def list_channels(settings: Settings) -> list[Channel]:
    """Read existing channel slots in ascending order."""
    with connect(settings) as db:
        return [
            channel_view(row)
            for row in db.execute(
                f"SELECT {FIELDS} FROM lifecycle.channels ORDER BY slot"
            )
        ]


def get_channel(settings: Settings, channel_id: UUID) -> Channel | None:
    """Read one channel using its stable UUID."""
    with connect(settings) as db:
        row = db.execute(
            f"SELECT {FIELDS} FROM lifecycle.channels WHERE id = %s", (channel_id,)
        ).fetchone()
        return channel_view(row) if row else None


def save_channel(
    settings: Settings,
    payload: ConfigWrite | ConfigPatch,
    actor: str,
    *,
    channel_id: UUID | None = None,
    revision: int | None = None,
) -> Channel | None:
    """Commit port reservation, configuration, encryption and audit together."""
    with connect(settings) as db:
        # save_config rechecks the revision under its transaction lock.
        if channel_id is None:
            if not isinstance(payload, ChannelCreate):
                raise TypeError("creation requires a channel slot")
            slot = payload.slot
            channel_id = uuid4()
        else:
            row = db.execute(
                "SELECT slot, revision, configuration FROM lifecycle.channels WHERE id = %s",
                (channel_id,),
            ).fetchone()
            if row is None:
                return None
            if row["revision"] != revision:
                raise RevisionMismatch
            slot = row["slot"]
            if isinstance(payload, dict):
                try:
                    payload = ConfigWrite.model_validate(row["configuration"] | payload)
                except ValidationError:
                    raise InvalidConfiguration from None

        config = payload.model_dump(mode="json", exclude={"passphrase", "slot"})
        local = settings.profile == "local"
        port = payload.bind_port or (12020 if local else 10020) + slot - 1
        enforce_profile(settings, payload, port)
        config["bind_port"] = port
        secret_changed = "passphrase" in payload.model_fields_set
        ciphertext = (
            settings.cipher.encrypt(payload.passphrase.get_secret_value().encode())
            if payload.passphrase is not None
            else None
        )
        try:
            db.execute(
                "SELECT lifecycle.save_config(%s,%s,%s,%s,%s,%s,%s)",
                (
                    channel_id,
                    slot,
                    revision,
                    Jsonb(config),
                    secret_changed,
                    ciphertext,
                    actor,
                ),
            )
        except psycopg.Error as exc:
            if exc.sqlstate == "K0002":
                raise RevisionMismatch from None
            if exc.sqlstate == "K0001":
                raise LifecycleConflict from None
            raise
        row = db.execute(
            f"SELECT {FIELDS} FROM lifecycle.channels WHERE id=%s", (channel_id,)
        ).fetchone()
        return channel_view(row)


def enqueue_operation(settings, channel_id, action, actor, key, revision):
    """Queue one lifecycle operation. None means the channel does not exist."""
    with connect(settings) as db:
        try:
            return db.execute(
                "SELECT lifecycle.enqueue_operation(%s,%s,%s,%s,%s) AS id",
                (channel_id, action, actor, key, revision),
            ).fetchone()["id"]
        except psycopg.errors.NoDataFound:
            return None
        except psycopg.errors.RaiseException as exc:
            if exc.diag.message_primary in (
                "invalid transition",
                "key conflict",
                "quarantined",
            ):
                raise LifecycleConflict from None
            raise


def operation_status(settings, operation_id):
    """One operation with its event names, or None."""
    with connect(settings) as db:
        return db.execute(
            "SELECT * FROM lifecycle.operation_status(%s)", (operation_id,)
        ).fetchone()


def main() -> None:
    """Apply database migrations without printing sensitive diagnostics."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args()
    try:
        migrate(Settings.load())
    except (
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
        InvalidStoredConfiguration,
        psycopg.Error,
    ):
        parser.exit(
            1,
            "Migration failed. Check private settings, database availability and migration versions.\n",
        )


if __name__ == "__main__":
    main()
