"""Lab-only, fixed Unix endpoints. No import-time I/O, shell, CLI paths or Docker."""

from cryptography.fernet import Fernet
import hashlib
import json
import logging
import os
from pathlib import Path
import signal
import socket
import stat
import struct
from threading import Event

import psycopg
from .manifest import Records
from .process_backend import BackendError, IdentityMismatch, Unavailable
from .settings import Settings, private_file
from .slot_authority import Authority, Ledger, require, LIMIT
from .systemd_backend import SystemdBackend, poll_loop
from .systemd_slot import SystemdSlot
from .unit_broker import Broker, validate
from .worker import Worker

BROKER = ("/run/kl-broker/unit.sock", 24103, 24102, 24110, 2)
AUTHORITY = ("/run/kl-authority/check.sock", 24105, 24103, 24111, LIMIT)
log = logging.getLogger("kliper.lab_service")

# Isolated laboratory policy: a gateway exit never causes a second Start. This is code, not
# configuration, so no environment variable, database row or restart can turn it back on.
AUTO_RECOVERY = False

# Closed set of reply codes. The reply never carries a message, a path or a credential.
TEMPORARY = "unavailable"
REFUSED = "refused"
IDENTITY = "identity"


def peer(sock, uid):
    """Kernel peer credentials are mandatory in both directions."""
    require(
        struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[
            1
        ]
        == uid
    )


def unique(items):
    result = dict(items)
    require(len(items) == len(result))
    return result


def encode(obj):
    data = json.dumps(obj, sort_keys=True, allow_nan=False).encode()
    require(len(data) <= 4096)
    return data


def receive(sock):
    data = sock.recv(4097)
    require(0 < len(data) <= 4096)
    return json.loads(data, object_pairs_hook=unique)


def exchange(endpoint, request):
    """Bind a single reply to this connection, nonce and full request digest."""
    path, uid, _, _, timeout = endpoint
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
            sock.settimeout(timeout)
            sock.connect(path)
            peer(sock, uid)
            raw = encode(request)
            sock.sendall(raw)
            reply = receive(sock)
            require(reply["digest"] == hashlib.sha256(raw).hexdigest())
            return result_of(reply)
    except (OSError, ValueError, KeyError, TypeError):
        raise Unavailable("slot service unavailable") from None


def result_of(reply):
    """Turn a closed reply code back into the matching error class."""
    code = reply.get("error")
    if code is None:
        return reply["result"]
    if code == REFUSED:
        raise BackendError("slot request refused")
    if code == IDENTITY:
        raise IdentityMismatch("slot identity mismatch")
    raise Unavailable("slot service unavailable")


def serve(endpoint, handler):
    """Process exactly one bounded packet per connection under one service UID."""
    path, uid, client, gid, timeout = endpoint
    require(os.getuid() == uid)
    directory = Path(path).parent.stat()
    require(
        directory.st_uid == uid
        and directory.st_gid == gid
        and stat.S_IMODE(directory.st_mode) == 0o2750
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock:
        if os.path.lexists(path):
            old = os.lstat(path)
            require(stat.S_ISSOCK(old.st_mode) and old.st_uid == uid)
            os.unlink(path)
        sock.bind(path)
        os.chmod(path, 0o660)
        sock.listen(8)
        while True:
            conn, _ = sock.accept()
            with conn:
                try:
                    conn.settimeout(timeout)
                    peer(conn, client)
                    data = receive(conn)
                    digest = hashlib.sha256(encode(data)).hexdigest()
                except (
                    OSError,
                    ValueError,
                    BackendError,
                    TypeError,
                    KeyError,
                    RecursionError,
                ):
                    # Unauthenticated or unreadable packet. Closing it fails closed.
                    continue
                reply = answer(handler, data, digest)
                try:
                    conn.sendall(encode(reply))
                except (OSError, ValueError):
                    continue


def answer(handler, data, digest):
    """One request never ends the service. Replies carry a closed code, never a message."""
    try:
        return dict(digest=digest, result=handler(data))
    except (ValueError, TypeError, KeyError, RecursionError):
        code = REFUSED  # malformed request content
    except Unavailable:
        code = TEMPORARY
    except IdentityMismatch:
        code = IDENTITY
    except BackendError:
        code = REFUSED
    except Exception as error:  # noqa: BLE001 - database, bus and runtime failures
        # No evidence was produced, so the caller must treat it as temporary.
        log.warning("event=request_failed type=%s", type(error).__name__)
        code = TEMPORARY
    return dict(digest=digest, error=code)


def credential(name):
    return private_file(str(Path(os.environ["CREDENTIALS_DIRECTORY"]) / name))


def authority():
    """Only the authority can certify an exit. Reconnect requires service restart."""
    require(os.getuid() == 24105)
    dsn = credential("database")

    def connect():
        return psycopg.connect(dsn, connect_timeout=2)

    ledger = Ledger(connect(), connect)
    observer = Authority(
        ledger,
        SystemdSlot(observer=True),
        Records(Path("/var/lib/kl-authority")),
        auto_recovery=AUTO_RECOVERY,
    )

    def check(packet):
        require(
            set(packet)
            == {"request", "stage", "invocation", "nonce", "job", "artifact"}
        )
        validate(packet["request"])
        return observer.check(packet)

    serve(AUTHORITY, check)


def broker():
    """The sole D-Bus writer, with neither DB credentials nor API tokens."""
    require(os.getuid() == 24103)
    executor = Broker(
        SystemdSlot(),
        lambda packet: exchange(AUTHORITY, packet),
        Records(Path("/var/lib/kl-broker")),
    )
    serve(BROKER, executor.handle)


def supervisor():
    """Poll only slot 01. No public endpoint activation."""
    require(os.getuid() == 24102)
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    backend = SystemdBackend(lambda packet: exchange(BROKER, packet))
    settings = Settings(
        credential("database"), Fernet(credential("fernet").encode()), ()
    )

    def build():
        return Worker(settings, backend, evidence=backend, auto_recovery=AUTO_RECOVERY)

    worker = build()
    try:
        poll_loop(worker, stop, build)
    finally:
        worker.close()


if __name__ == "__main__":
    {24102: supervisor, 24103: broker, 24105: authority}[os.getuid()]()
