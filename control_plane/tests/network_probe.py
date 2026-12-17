"""Send real packets through the applied lab rules. Run only by network_probe.sh."""

import os
import socket
import subprocess
import sys

NETNS = "/run/netns/"


def inside(namespace, kind, address):
    """A socket that belongs to the named namespace."""
    home = os.open("/proc/self/ns/net", os.O_RDONLY)
    other = os.open(NETNS + namespace, os.O_RDONLY)
    try:
        os.setns(other, os.CLONE_NEWNET)
        sock = socket.socket(socket.AF_INET, kind)
        if address:
            sock.bind(address)
        return sock
    finally:
        os.setns(home, os.CLONE_NEWNET)
        os.close(home)
        os.close(other)


def udp(source, target, address, bind=None):
    with inside(target, socket.SOCK_DGRAM, address) as server:
        server.settimeout(0.5)
        with inside(source, socket.SOCK_DGRAM, bind) as client:
            try:
                client.sendto(b"probe", address)
                return server.recv(16) == b"probe"
            except (TimeoutError, PermissionError):
                return False


def tcp(source, target, address):
    with inside(target, socket.SOCK_STREAM, address) as server:
        server.listen(1)
        with inside(source, socket.SOCK_STREAM, None) as client:
            client.settimeout(0.5)
            try:
                client.connect(address)
                return True
            except (TimeoutError, PermissionError):
                return False


def main():
    checks = {
        "reader reaches HLS": (tcp("kl-reader", "kl-mtx", ("10.63.2.1", 8888)), True),
        "reader other port": (tcp("kl-reader", "kl-mtx", ("10.63.2.1", 8889)), False),
        "gateway publishes SRT": (
            udp("kl-gw01", "kl-mtx", ("10.63.1.1", 8890)),
            True,
        ),
        "gateway other port": (udp("kl-gw01", "kl-mtx", ("10.63.1.1", 8891)), False),
        "local source reaches listener": (
            udp("kl-gw01", "kl-gw01", ("127.0.0.1", 12020)),
            True,
        ),
        "local other port": (
            udp("kl-gw01", "kl-gw01", ("127.0.0.1", 12021)),
            False,
        ),
    }
    for namespace in ("kl-gw01", "kl-mtx", "kl-reader"):
        default = subprocess.run(
            ["ip", "-n", namespace, "route", "show", "default"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        checks[namespace + " has a default route"] = (bool(default), False)
    wrong = [name for name, (got, wanted) in checks.items() if got != wanted]
    for name, (got, wanted) in checks.items():
        print(f"probe: {name}: {got} (wanted {wanted})")
    sys.exit(f"network policy differs: {wrong}" if wrong else 0)


if __name__ == "__main__":
    main()
