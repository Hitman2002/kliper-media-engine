"""Guard for the local development stack; run before any daemon request.

A native Linux daemon alone does not identify a development machine, so each
machine needs an explicit opt-in:  python3 dev/local_docker.py authorize

Stopping what this checkout started needs no opt-in (`stop` keeps containers,
`down` removes them and the project network; neither touches volumes).
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import subprocess
import sys

SOCKET = Path("/var/run/docker.sock")
HOST = "unix://" + str(SOCKET)
DOCKER = ("docker", "--host", HOST)
# The passwd home, so that HOME cannot point the guard at another marker.
MARKER = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config/kliper-engine/dev-host.json"
MACHINE_ID = Path("/etc/machine-id")
SERVER_ROOTS = (Path("/srv/kliper-engine-staging"), Path("/srv/kliper-engine-gateway-pilot"))
SERVER_PROJECTS = ("kliper-engine-staging", "kliper-engine-gateway-pilot")
DEV_PROJECT = "kliper-engine-dev"
DEV_DIR = Path(__file__).resolve().parent
DEV_SERVICES = ("mediamtx", "gateway", "sender")


def output(*args):
    return subprocess.check_output(args, text=True, timeout=12).strip()


def require_local_engine():
    """Reject remote endpoints and builder overrides; return the socket target."""
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY",
                "BUILDKIT_HOST", "BUILDX_BUILDER"):
        value = os.environ.get(key)
        # Exactly our own endpoint is what require_test_host() pins.
        if value and not (key == "DOCKER_HOST" and value == HOST):
            raise SystemExit(f"local Docker required: unset {key}")
    if output("docker", "context", "show") != "default":
        raise SystemExit("local default Docker context required")
    endpoint = output("docker", "context", "inspect", "default",
                      "--format", "{{.Endpoints.docker.Host}}")
    if endpoint not in (HOST, "unix:///run/docker.sock") or not SOCKET.is_socket():
        raise SystemExit("local Docker Unix socket required")
    target = SOCKET.resolve(strict=True)
    desktop = ("microsoft" in platform.release().lower() and
               target.is_relative_to("/mnt/wsl/docker-desktop"))
    if target != Path("/run/docker.sock") and not desktop:
        raise SystemExit("unexpected Docker socket target")
    if SOCKET.stat().st_mode & 0o002:
        raise SystemExit("world-writable Docker socket rejected")
    server = output(*DOCKER, "info", "--format", "{{.OSType}}/{{.Name}}")
    if not server.startswith("linux/") or (desktop and server != "linux/docker-desktop"):
        raise SystemExit("local Linux Docker daemon required")
    return target


def reject_server_environment():
    """A machine that holds Kliper staging or pilot resources is not a dev host."""
    for root in SERVER_ROOTS:
        if os.path.lexists(root):
            raise SystemExit(f"Kliper server environment detected: {root}")
    for project in SERVER_PROJECTS:
        for listing in (("ps", "-aq"), ("network", "ls", "-q"), ("volume", "ls", "-q")):
            if output(*DOCKER, *listing, "--filter", f"label=com.docker.compose.project={project}"):
                raise SystemExit(f"Kliper server environment detected: Compose project {project}")


def identity(target):
    machine = MACHINE_ID.read_text().strip() if MACHINE_ID.is_file() else ""
    if not machine:
        raise SystemExit("machine identity unavailable")
    digest = hashlib.sha256(f"kliper-engine-dev:{machine}".encode()).hexdigest()
    return {"machine": digest, "socket": str(target)}


def require_opt_in(target):
    hint = "development host not authorized; run: python3 dev/local_docker.py authorize"
    try:
        if MARKER.is_symlink():
            raise SystemExit("symlink development opt-in rejected")
        info = MARKER.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SystemExit("unsafe development opt-in file")
        stored = json.loads(MARKER.read_text())
    except FileNotFoundError:
        raise SystemExit(hint) from None
    except (OSError, ValueError):
        raise SystemExit("unreadable development opt-in file") from None
    if stored != identity(target):
        raise SystemExit("development opt-in belongs to another machine or Docker socket")


def require_local():
    target = require_local_engine()
    require_opt_in(target)
    reject_server_environment()


def require_test_host():
    """Guard for test runs, then pin every later Docker call to the socket.

    Endpoint and server checks always apply. Only the per-machine opt-in is
    waived on an ephemeral CI runner, which cannot have one.
    """
    target = require_local_engine()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        require_opt_in(target)
    reject_server_environment()
    os.environ["DOCKER_HOST"] = HOST


def inspect(*args):
    return json.loads(output(*DOCKER, *args))


def owned_resources():
    """The containers and networks of this checkout's development stack.

    Refuses as a whole if anything carrying the project label cannot be proven
    to belong to it. Nothing is read from the Compose file.
    """
    label = f"label=com.docker.compose.project={DEV_PROJECT}"
    ids = output(*DOCKER, "ps", "-aq", "--no-trunc", "--filter", label).split()
    containers = inspect("inspect", *ids) if ids else []
    for item in containers:
        labels = item["Config"]["Labels"] or {}
        service = labels.get("com.docker.compose.service")
        proven = (labels.get("com.docker.compose.project") == DEV_PROJECT and
                  service in DEV_SERVICES and
                  labels.get("com.docker.compose.project.working_dir") == str(DEV_DIR) and
                  labels.get("com.docker.compose.project.config_files") ==
                  str(DEV_DIR / "compose.yaml") and
                  item["Name"].startswith(f"/{DEV_PROJECT}-{service}-"))
        if not proven:
            raise SystemExit(f"ownership not provable, nothing changed: container {item['Name']}")
    network_ids = output(*DOCKER, "network", "ls", "-q", "--no-trunc", "--filter", label).split()
    for item in inspect("network", "inspect", *network_ids) if network_ids else []:
        labels = item.get("Labels") or {}
        if (item["Name"] != f"{DEV_PROJECT}_dev" or
                labels.get("com.docker.compose.network") != "dev" or
                set(item.get("Containers") or {}) - set(ids)):
            raise SystemExit(f"ownership not provable, nothing changed: network {item['Name']}")
    return containers, network_ids


def safe_stop(remove):
    """Stop, and with `remove` delete, only proven own resources. Never starts,
    builds or pulls anything and never touches a volume."""
    require_local_engine()
    reject_server_environment()
    containers, network_ids = owned_resources()
    if not containers and not (remove and network_ids):
        print("Nothing of the development stack to stop.")
        return

    def change(*args):  # By ID, so only what was verified above is affected.
        subprocess.run([*DOCKER, *args], check=True, timeout=90, stdout=subprocess.DEVNULL)

    ids = [item["Id"] for item in containers]
    if ids:
        change("stop", "-t", "7", *ids)
        if remove:
            change("rm", *ids)
    if remove and network_ids:
        change("network", "rm", *network_ids)
    names = ", ".join(sorted(item["Name"].lstrip("/") for item in containers))
    print(f"{'Removed' if remove else 'Stopped'}: {names or 'project network'}")


def authorize():
    target = require_local_engine()
    reject_server_environment()
    MARKER.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if MARKER.is_symlink():
        raise SystemExit("symlink development opt-in rejected")
    descriptor = os.open(MARKER, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        os.fchmod(handle.fileno(), 0o600)
        json.dump(identity(target), handle)
    print(f"Authorized this machine for the Kliper development stack: {MARKER}")


if __name__ == "__main__":
    if sys.argv[1:] == ["authorize"]:
        authorize()
    elif sys.argv[1:] == ["revoke"]:
        MARKER.unlink(missing_ok=True)
    elif sys.argv[1:] in (["stop"], ["down"]):
        safe_stop(remove=sys.argv[1] == "down")
    elif not sys.argv[1:]:
        require_local()
    else:
        raise SystemExit("usage: local_docker.py [authorize|revoke|stop|down]")
