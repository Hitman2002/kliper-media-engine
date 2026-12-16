"""Load local secrets and authenticate scoped bearer credentials."""

from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from ipaddress import IPv4Network
import json
import os

import re
from stat import S_IMODE, S_ISREG

from cryptography.fernet import Fernet


def private_file(path: str) -> str:
    """Read an owner-only regular file without following symlinks."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor) as stream:
        info = os.fstat(stream.fileno())
        if (
            info.st_uid != os.getuid()
            or S_IMODE(info.st_mode) & 0o077
            or not S_ISREG(info.st_mode)
        ):
            raise ValueError("control-plane secret file must be owner-only")
        return stream.read(65537).strip()


@dataclass(frozen=True)
class Credential:
    """Identity and role associated with a hashed high-entropy token."""

    actor: str
    role: str
    digest: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    """Server settings. Secret material stays out of repr and responses."""

    dsn: str = field(repr=False)
    cipher: Fernet = field(repr=False)
    credentials: tuple[Credential, ...] = field(repr=False)
    profile: str = "local"
    caller_egress: tuple[IPv4Network, ...] = ()
    lab_lifecycle: bool = False

    @classmethod
    def load(cls):
        """Load environment-selected files, failing closed on bad settings."""
        dsn = private_file(os.environ["KLIPER_DATABASE_FILE"])
        cipher = Fernet(private_file(os.environ["KLIPER_FERNET_FILE"]).encode())
        credentials = tuple(
            Credential(**item)
            for item in json.loads(private_file(os.environ["KLIPER_CREDENTIALS_FILE"]))
        )
        profile = os.getenv("KLIPER_PROFILE", "local")
        if (
            profile not in {"local", "production"}
            or not credentials
            or len({item.digest for item in credentials}) != len(credentials)
            or any(
                not re.fullmatch("[a-zA-Z0-9_.-]{1,64}", item.actor)
                or item.role not in {"monitor", "manage"}
                or not re.fullmatch("[a-f0-9]{64}", item.digest)
                for item in credentials
            )
        ):
            raise ValueError("invalid control-plane settings")
        caller_egress = tuple(
            IPv4Network(item)
            for item in os.getenv("KLIPER_CALLER_EGRESS_CIDRS", "").split(",")
            if item
        )
        if any(network.prefixlen == 0 for network in caller_egress):
            raise ValueError("caller egress requires scoped IPv4 CIDRs")
        # Only a request. LabGate still requires the guest, artifact and identity markers.
        lab = os.getenv("KLIPER_LAB_LIFECYCLE") == "1"
        return cls(dsn, cipher, credentials, profile, caller_egress, lab)

    def authenticate(self, token: str) -> Credential | None:
        """Compare token digests in constant time per configured credential."""
        digest = sha256(token.encode()).hexdigest()
        match = None
        for credential in self.credentials:
            if compare_digest(credential.digest, digest):
                match = credential
        return match

    def authenticate_header(self, header: bytes) -> Credential | None:
        """Check a bounded ASGI Bearer header before reading the request body."""
        if len(header) > 4096 or not header.isascii():
            return None
        scheme, _, token = header.decode().partition(" ")
        if scheme.lower() != "bearer" or not token or any(c.isspace() for c in token):
            return None
        return self.authenticate(token)
