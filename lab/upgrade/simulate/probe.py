"""Run inside the double with the installed venv: slot status over the API, or time budgets.

status          create the one channel if missing, print observed state and reliability
inspect N       time the installed SystemdSlot.inspect on the system bus (as root)
authority N CH  time one real authority exchange, refresh stage (as the broker user)
"""

import json
import sys
import time
import urllib.request
from uuid import uuid4

API = "http://127.0.0.1:18081/api/v1/channels"


def call(method="GET", path="", body=None):
    token = open("/etc/kliper-lab/manage.curl").read().split("Bearer ")[1].strip(' "\n')
    request = urllib.request.Request(
        API + path,
        json.dumps(body).encode() if body else None,
        {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=5) as reply:
        return json.load(reply)


def channel():
    listed = call()
    items = listed if isinstance(listed, list) else listed["items"]
    if items:
        return items[0]["id"]
    body = dict(slot=1, name="sim", enabled=True, allowed_cidrs=["127.0.0.1/32"])
    return call("POST", "", body)["id"]


def report(name, samples, failed=0):
    samples.sort()
    pick = lambda q: round(
        1000 * samples[min(len(samples) - 1, int(q * len(samples)))], 2
    )
    print(
        f"{name}: n={len(samples)} failed={failed} median={pick(0.5)} "
        f"p99={pick(0.99)} max={pick(1)} ms"
    )


if sys.argv[1] == "status":
    ident = channel()
    state = call(path=f"/{ident}/status")
    print(ident, state["observed_state"], state["reliable"], state["quarantined"])
elif sys.argv[1] == "inspect":
    from control_plane.systemd_slot import SystemdSlot

    system, samples = SystemdSlot(observer=True), []
    for _ in range(int(sys.argv[2])):
        start = time.monotonic()
        system.inspect()
        samples.append(time.monotonic() - start)
    report("inspect", samples)
else:
    from control_plane.lab_service import AUTHORITY, exchange

    samples, failed = [], 0
    for _ in range(int(sys.argv[2])):
        request = dict(
            version=1,
            slot=1,
            channel=sys.argv[3],
            request_id=str(uuid4()),
            verb="refresh",
            target=None,
            command=None,
        )
        packet = dict(
            request=request,
            stage="refresh",
            invocation=None,
            nonce=str(uuid4()),
            job=0,
            artifact=None,
        )
        start = time.monotonic()
        try:
            assert exchange(AUTHORITY, packet) == "vacant"
            samples.append(time.monotonic() - start)
        except Exception:
            failed += 1
    report("authority exchange", samples, failed)
