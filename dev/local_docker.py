"""Guard for the local development stack; run before any daemon request.

A native Linux daemon alone does not identify a development machine, so each
machine needs an explicit opt-in:  python3 dev/local_docker.py authorize

Stopping what this checkout started needs no opt-in (`stop` keeps containers,
`down` removes them and this checkout's network; neither touches volumes).
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import subprocess
import sys
import time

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
# Set on the network by dev/compose.yaml. Compose itself records no checkout on a
# network, so without this an empty one could belong to any directory.
NETWORK_OWNER_LABEL = "io.kliper.dev.checkout"
GONE_TIMEOUT = 30  # Seconds for the daemon to finish removing a container.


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


def exists(kind, ident):
    listing = ("ps", "-aq") if kind == "container" else ("network", "ls", "-q")
    return bool(output(*DOCKER, *listing, "--no-trunc", "--filter", f"id={ident}"))


def inspect(kind, ident):
    """The object, or None if it no longer exists. Other failures are raised."""
    command = ("inspect",) if kind == "container" else ("network", "inspect")
    try:
        return json.loads(output(*DOCKER, *command, ident))[0]
    except subprocess.CalledProcessError:
        if exists(kind, ident):
            raise
        return None


def require_own_container(item):
    labels = item["Config"]["Labels"] or {}
    service = labels.get("com.docker.compose.service")
    if not (labels.get("com.docker.compose.project") == DEV_PROJECT and
            service in DEV_SERVICES and
            labels.get("com.docker.compose.project.working_dir") == str(DEV_DIR) and
            labels.get("com.docker.compose.project.config_files") ==
            str(DEV_DIR / "compose.yaml") and
            item["Name"].startswith(f"/{DEV_PROJECT}-{service}-")):
        raise SystemExit(f"ownership not provable, nothing changed: container {item['Name']}")


def network_of_this_checkout(item):
    """False if it does not carry this checkout's label: then it is left alone.
    Raises if it does but contradicts itself."""
    labels = item.get("Labels") or {}
    if labels.get(NETWORK_OWNER_LABEL) != str(DEV_DIR):
        return False
    if (item["Name"] != f"{DEV_PROJECT}_dev" or
            labels.get("com.docker.compose.project") != DEV_PROJECT or
            labels.get("com.docker.compose.network") != "dev"):
        raise SystemExit(f"ownership not provable, nothing changed: network {item['Name']}")
    return True


def project_networks():
    """Networks labelled with the project or holding the name Compose would use."""
    ids = []
    for selector in (f"label=com.docker.compose.project={DEV_PROJECT}", f"name={DEV_PROJECT}_dev"):
        ids += output(*DOCKER, "network", "ls", "-q", "--no-trunc", "--filter", selector).split()
    found = [inspect("network", ident) for ident in dict.fromkeys(ids)]
    # The name filter matches substrings.
    return [item for item in found if item and (
        item["Name"] == f"{DEV_PROJECT}_dev" or
        (item.get("Labels") or {}).get("com.docker.compose.project") == DEV_PROJECT)]


def require_own_network():
    """Before Compose may reuse or recreate a network: it must be ours already."""
    for item in project_networks():
        if not network_of_this_checkout(item):
            raise SystemExit(
                f"network {item['Name']} ({item['Id'][:12]}) has no ownership label of this "
                "checkout and will not be adopted.\n"
                "See docs/local-media-pipeline.md, \"Networks created before the ownership label\".")


def owned_resources():
    """What a stop may act on: proven containers, this checkout's networks, and
    the project networks that are not provably ours.

    Refuses as a whole if a container with the project label is not proven to
    come from this checkout. Nothing is read from the Compose file.
    """
    label = f"label=com.docker.compose.project={DEV_PROJECT}"
    listed = output(*DOCKER, "ps", "-aq", "--no-trunc", "--filter", label).split()
    # An auto-removed sender may vanish between the listing and the inspection.
    containers = [item for item in (inspect("container", ident) for ident in listed) if item]
    for item in containers:
        require_own_container(item)
    own, other = [], []
    for item in project_networks():
        if not network_of_this_checkout(item):
            other.append(item)
        elif set(item.get("Containers") or {}) - set(listed):
            raise SystemExit(f"ownership not provable, nothing changed: network {item['Name']}")
        else:
            own.append(item)
    return containers, own, other


def wait_gone(kind, ident):
    deadline = time.monotonic() + GONE_TIMEOUT
    while exists(kind, ident):
        if time.monotonic() > deadline:
            return False
        time.sleep(.2)
    return True


def change(kind, ident, *args, auto_remove=False):
    """One mutation of one verified ID. A failure counts as success only if the
    object is gone, which is what stopping or removing it was for."""
    result = subprocess.run([*DOCKER, *args, ident], capture_output=True, text=True, timeout=90)
    if not result.returncode:
        return
    error = result.stderr.strip()
    # The daemon removes a --rm container itself; give it time to finish.
    removing = kind == "container" and (auto_remove or "already in progress" in error)
    if (not wait_gone(kind, ident)) if removing else exists(kind, ident):
        raise SystemExit(f"docker {' '.join(args)} failed for {kind} {ident[:12]}: {error}")


def safe_stop(remove):
    """Stop, and with `remove` delete, only proven own resources. Never starts,
    builds or pulls anything and never touches a volume."""
    require_local_engine()
    reject_server_environment()
    containers, networks, other = owned_resources()
    for item in containers:
        ident, auto = item["Id"], bool((item.get("HostConfig") or {}).get("AutoRemove"))
        change("container", ident, "stop", "-t", "7", auto_remove=auto)
    if remove:
        for item in containers:
            ident, auto = item["Id"], bool((item.get("HostConfig") or {}).get("AutoRemove"))
            if auto and wait_gone("container", ident):
                continue
            current = inspect("container", ident)
            if current:
                require_own_container(current)
                change("container", ident, "rm", auto_remove=auto)
        for item in networks:
            current = inspect("network", item["Id"])
            if not current:
                continue
            if not network_of_this_checkout(current) or current.get("Containers"):
                raise SystemExit(f"network {current['Name']} changed or is in use; left in place")
            change("network", item["Id"], "network", "rm")
    names = sorted(item["Name"].lstrip("/") for item in containers)
    names += [item["Name"] for item in networks] if remove else []
    if names:
        print(f"{'Removed' if remove else 'Stopped'}: {', '.join(names)}")
    else:
        print("Nothing of the development stack to stop.")
    for item in other if remove else []:
        print(f"Left untouched: network {item['Name']} ({item['Id'][:12]}) has no ownership label "
              "of this checkout; see docs/local-media-pipeline.md.", file=sys.stderr)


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
    elif sys.argv[1:] == ["check-network"]:
        require_local()
        require_own_network()
    elif sys.argv[1:] in (["stop"], ["down"]):
        safe_stop(remove=sys.argv[1] == "down")
    elif not sys.argv[1:]:
        require_local()
    else:
        raise SystemExit("usage: local_docker.py [authorize|revoke|check-network|stop|down]")
