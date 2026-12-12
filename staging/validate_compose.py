"""Static checks for the staging Compose model; never starts containers."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def parse_bytes(value: int | str) -> int:
    if isinstance(value, int):
        return value
    match = re.fullmatch(r"(\d+)([kmg])?", str(value).lower())
    if not match:
        raise ValueError(f"Unrecognized memory size: {value}")
    return int(match.group(1)) * {None: 1, "k": 1024, "m": 1024**2, "g": 1024**3}[match.group(2)]


def main() -> None:
    result = subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "compose.yaml"), "--profile", "gpu", "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    config = json.loads(result.stdout)
    assert config["name"] == "kliper-engine-staging"
    services = config["services"]
    assert set(services) == {"mediamtx", "postgres", "gpu-probe"}
    cpu = sum(float(service.get("cpus", 0)) for service in services.values())
    ram = sum(parse_bytes(service.get("mem_limit", 0)) for service in services.values())
    assert cpu <= 8, f"CPU budget exceeded: {cpu}"
    assert ram <= 12 * 1024**3, f"RAM budget exceeded: {ram}"
    for name, service in services.items():
        assert re.search(r"@sha256:[0-9a-f]{64}$", service["image"]), name
        assert service["restart"] == "no", name
        assert service["logging"]["options"]["max-size"] == "10m", name
        assert service["healthcheck"], name
        assert parse_bytes(service["memswap_limit"]) == parse_bytes(service["mem_limit"]), name
        assert "/var/run/docker.sock" not in json.dumps(service), name
        for port in service.get("ports", []):
            assert port["host_ip"] == "127.0.0.1", f"Public port in {name}: {port}"
    assert "gpu" in services["gpu-probe"]["profiles"]
    assert services["gpu-probe"]["network_mode"] == "none"
    assert config["networks"]["backend"]["internal"] is True
    assert all(port["target"] != 8890 for port in services["mediamtx"].get("ports", []))
    assert config["volumes"]["dvr_data"]["driver_opts"]["device"].endswith("/dvr")
    print(f"Static Compose checks passed: {cpu:g} CPUs, {ram / 1024**3:g} GiB RAM, loopback ports only.")


if __name__ == "__main__":
    main()
