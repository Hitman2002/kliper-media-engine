"""Validate the isolated no-DVR INFRA-2 Compose model without starting it."""

import json
import re
import subprocess
from pathlib import Path

compose = Path(__file__).with_name("compose.smoke.yaml")
result = subprocess.run(
    ["docker", "compose", "-f", str(compose), "config", "--format", "json"],
    text=True,
    capture_output=True,
    check=True,
)
model = json.loads(result.stdout)
assert model["name"] == "kliper-engine-staging"
assert set(model["services"]) == {"mediamtx", "postgres"}
assert set(model["volumes"]) == {"db_data"}
assert model["networks"]["backend"]["internal"] is True
assert model["networks"]["media"].get("internal", False) is False
assert model["networks"]["media"]["ipam"]["config"][0]["subnet"] == "172.20.0.0/16"
assert sum(float(s["cpus"]) for s in model["services"].values()) == 2
assert sum(int(s["mem_limit"]) for s in model["services"].values()) == 3 * 1024**3
for name, service in model["services"].items():
    assert re.search(r"@sha256:[0-9a-f]{64}$", service["image"]), name
    assert service["healthcheck"] and service["restart"] == "no", name
    assert int(service["memswap_limit"]) == int(service["mem_limit"]), name
    assert "docker.sock" not in json.dumps(service), name
    assert "/dvr" not in json.dumps(service), name
    for port in service.get("ports", []):
        assert port["host_ip"] == "127.0.0.1", (name, port)
assert not model["services"]["postgres"].get("ports")
assert all(p["target"] != 8890 for p in model["services"]["mediamtx"].get("ports", []))
assert len(model["services"]["mediamtx"]["ports"]) == 1
print("INFRA-2.1 Compose valid: 2 CPU, 3 GiB RAM/swap, HLS loopback, no host SRT/DVR/GPU.")
