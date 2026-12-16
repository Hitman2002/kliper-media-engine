"""Bounded systemd startup check for the loopback API, without lifecycle calls."""

from http.client import HTTPConnection
import time


def wait_ready():
    """Require both process and database readiness within the unit deadline."""
    for _ in range(20):
        try:
            for path in ("live", "ready"):
                client = HTTPConnection("127.0.0.1", 18081, timeout=1)
                try:
                    client.request("GET", "/health/" + path)
                    if client.getresponse().status != 200:
                        raise OSError("health check failed")
                finally:
                    client.close()
            return
        except OSError:
            time.sleep(0.25)
    raise SystemExit("API not ready")


if __name__ == "__main__":
    wait_ready()
