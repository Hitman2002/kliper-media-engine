"""Validate the default local Docker endpoint before any daemon request."""
import os
from pathlib import Path
import platform
import subprocess

SOCKET = Path("/var/run/docker.sock")
HOST = "unix://" + str(SOCKET)
DOCKER = ("docker", "--host", HOST)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=12).strip()


def require_local():
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY",
                "BUILDKIT_HOST", "BUILDX_BUILDER"):
        if os.environ.get(key):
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


if __name__ == "__main__":
    require_local()
