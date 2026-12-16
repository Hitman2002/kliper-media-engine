"""Lab-only, fixed Unix endpoints. No import-time I/O, shell, CLI paths or Docker."""

from cryptography.fernet import Fernet
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import stat
import struct
from threading import Event

import psycopg
from .manifest import Records
from .process_backend import BackendError
from .settings import Settings, private_file
from .slot_authority import Authority, Ledger, require, LIMIT
from .systemd_backend import SystemdBackend, poll_loop
from .systemd_slot import SystemdSlot
from .unit_broker import Broker, validate
from .worker import Worker

BROKER = ("/run/kl-broker/unit.sock", 24103, 24102, 24110, 2)
AUTHORITY = ("/run/kl-authority/check.sock", 24105, 24103, 24111, LIMIT)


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
            return reply["result"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BackendError("slot service unavailable") from None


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
                    result = handler(data)
                    conn.sendall(encode(dict(digest=digest, result=result)))
                except (
                    OSError,
                    ValueError,
                    BackendError,
                    TypeError,
                    KeyError,
                    RecursionError,
                ):
                    # Closing the packet socket gives a fail-closed response.
                    continue


def credential(name):
    return private_file(str(Path(os.environ["CREDENTIALS_DIRECTORY"]) / name))


def authority():
    """Only the authority can certify an exit. Reconnect requires service restart."""
    require(os.getuid() == 24105)
    ledger = Ledger(psycopg.connect(credential("database"), connect_timeout=2))
    observer = Authority(
        ledger, SystemdSlot(observer=True), Records(Path("/var/lib/kl-authority"))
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
    worker = Worker(
        Settings(credential("database"), Fernet(credential("fernet").encode()), ()),
        backend,
        evidence=backend,
    )
    try:
        poll_loop(worker, stop)
    finally:
        worker.close()


if __name__ == "__main__":
    {24102: supervisor, 24103: broker, 24105: authority}[os.getuid()]()
