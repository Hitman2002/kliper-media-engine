"""Read local secret files. Standard library only, so it can be probed inside any unit."""

import errno
import os
from pathlib import Path
from stat import S_IMODE, S_ISREG
import struct

CREDENTIALS_ROOT = Path("/run/credentials")
# Linux posix_acl_xattr: a version word, then (tag, permission, id) entries.
_OWNER, _USER, _GROUP, _MASK, _OTHER = 0x01, 0x02, 0x04, 0x10, 0x20
_NO_ID = 0xFFFFFFFF


def _granted_only_to(descriptor, uid):
    """True when the ACL lets this user read, and no other non-root identity."""
    try:
        raw = os.getxattr(descriptor, "system.posix_acl_access")
    except OSError as error:
        if error.errno in (errno.ENODATA, errno.ENOTSUP):
            return False
        raise
    if len(raw) < 4 or (len(raw) - 4) % 8 or struct.unpack_from("<I", raw)[0] != 2:
        return False
    return sorted(struct.iter_unpack("<HHI", raw[4:])) == [
        (_OWNER, 4, _NO_ID),
        (_USER, 4, uid),
        (_GROUP, 0, _NO_ID),
        (_MASK, 4, _NO_ID),
        (_OTHER, 0, _NO_ID),
    ]


def _service_credential(path, descriptor, info):
    """A systemd LoadCredential file: root owns it, only this service may read it.

    systemd 255 keeps root as the owner and grants the service user through an ACL, on a
    read-only mount. Nothing else with a root owner or a group bit is accepted.
    """
    directory = os.environ.get("CREDENTIALS_DIRECTORY")
    if not directory:
        return False
    directory = Path(directory)
    return (
        directory.parent == CREDENTIALS_ROOT
        and Path(path).parent == directory
        and info.st_uid == 0
        and info.st_nlink == 1
        and S_IMODE(info.st_mode) == 0o440
        and bool(os.fstatvfs(descriptor).f_flag & os.ST_RDONLY)
        and _granted_only_to(descriptor, os.getuid())
    )


def private_file(path: str) -> str:
    """Read an owner-only file, or this service's systemd credential, without symlinks."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor) as stream:
        info = os.fstat(stream.fileno())
        owner_only = info.st_uid == os.getuid() and not S_IMODE(info.st_mode) & 0o077
        if not S_ISREG(info.st_mode) or not (
            owner_only or _service_credential(path, stream.fileno(), info)
        ):
            raise ValueError("control-plane secret file must be owner-only")
        return stream.read(65537).strip()
