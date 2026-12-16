"""Generate guest-only credentials. The installer never writes the approval marker."""

import base64
from cryptography.fernet import Fernet
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_hex


def create(directory, template):
    """Create each credential once, including a private curl config per role."""

    def write(name, value):
        with (directory / name).open("x") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(value)

    write("supervisor.key", Fernet.generate_key().decode())
    auth = []
    for role in ("monitor", "manage"):
        token = token_hex(32)
        write(role + ".curl", f'header = "Authorization: Bearer {token}"\n')
        auth.append(
            dict(
                actor="lab-" + role,
                role=role,
                digest=sha256(token.encode()).hexdigest(),
            )
        )
    write("tokens.json", json.dumps(auth))
    reader, publish = token_hex(24), token_hex(24)
    write("publish", publish)
    write("reader.netrc", f"machine 10.63.2.1 login preview password {reader}\n")
    basic = base64.b64encode(("preview:" + reader).encode()).decode()
    write("preview.conf", f'http-header-fields="Authorization: Basic {basic}"\n')
    for key, value in (("READER", reader), ("PUBLISH01", publish)):
        hashed = base64.b64encode(sha256(value.encode()).digest()).decode()
        template = template.replace("${" + key + "_HASH}", "sha256:" + hashed)
    if "${" in template:
        raise ValueError("unresolved placeholder")
    write("mediamtx.yml", template)


if __name__ == "__main__":
    from control_plane.lab_gate import virtualised

    if (
        os.getuid() != 0
        or not virtualised()
        or Path("/sys/class/dmi/id/product_uuid").read_text().strip()
        != "5b0e1d1a-6c0e-4f6f-9a43-6b7e0c2f1a01"
    ):
        raise SystemExit("wrong guest")
    create(Path("/etc/kliper-lab"), Path("slot/mediamtx.yml.in").read_text())
