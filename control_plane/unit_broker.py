"""Slot 01 only. Synchronous, bounded requests. Never accepts an execution string."""

import time
from threading import Lock
from uuid import uuid4
from .slot_authority import LIMIT, require, canonical_id


def validate(q):
    """Validate the closed wire grammar before any manager call."""
    require(
        type(q) is dict
        and set(q)
        == {"version", "slot", "request_id", "channel", "verb", "target", "command"}
    )
    require(
        type(q["slot"]) is int
        and q["slot"] == 1
        and type(q["version"]) is int
        and q["version"] == 1
    )
    canonical_id(q["channel"])
    canonical_id(q["request_id"])
    verb = q["verb"]
    require(verb in ("inspect", "start", "stop", "certify", "refresh"))
    t = q["target"]
    if verb == "refresh":
        require(t is None and q["command"] is None)
        return
    require(
        type(t) is list
        and len(t) == 4
        and all(type(t[i]) is int and t[i] > 0 for i in (0, 3))
    )
    canonical_id(t[1])
    canonical_id(t[2])
    if verb == "inspect":
        require(q["command"] is None)
        return
    c = q["command"]
    require(
        type(c) is list and len(c) == 3 and all(type(n) is int and n > 0 for n in c[1:])
    )
    canonical_id(c[0])


class Broker:
    """Persist the fence before dispatch. Never queue a second start on uncertain state."""

    def __init__(self, system, authority, records):
        self.system, self.authority, self.records = system, authority, records
        self.lock = Lock()

    def ask(self, q, stage, inv=None, job=0, artifact=None):
        nonce = str(uuid4())
        start = time.monotonic()
        result = self.authority(
            dict(
                request=q,
                stage=stage,
                invocation=inv,
                nonce=nonce,
                job=job,
                artifact=artifact,
            )
        )
        require(time.monotonic() - start < LIMIT)
        return result

    def handle(self, q):
        validate(q)
        with self.lock:
            verb = q["verb"]
            if verb == "refresh":
                return self.ask(q, "refresh")
            obs = self.system.inspect()
            t = q["target"]
            key = t[1]
            record = self.records.read(key)
            fence = self.records.read("fence")
            if record:
                require(record["target"] == t and record["channel"] == q["channel"])
            if (
                verb == "inspect"
                and record
                and obs.pending
                and fence
                and fence.get("phase") == "stop"
                and fence.get("origin") == key
                and fence.get("stop_job") == obs.pending
                and obs.boot == t[2]
                and obs.invocation in (None, record["invocation"])
            ):
                return "draining"
            if verb == "inspect" and not record:
                require(
                    obs.vacant()
                    and obs.boot == t[2]
                    and (
                        not fence
                        or (
                            fence["channel"] == q["channel"]
                            and (
                                fence["generation"] < t[0]
                                or (
                                    fence["generation"] == t[0]
                                    and fence["phase"] == "stop"
                                    and fence["operation"] == key
                                )
                            )
                        )
                    )
                )
                return "vacant"
            if verb in ("start", "stop"):
                op, gen, _ = q["command"]
                if fence:
                    require(
                        fence["channel"] == q["channel"]
                        and (
                            gen > fence["generation"]
                            or (
                                gen == fence["generation"]
                                and op == fence["operation"]
                                and fence["phase"] == "stop"
                                and verb == "start"
                            )
                        )
                    )
                if verb == "start":
                    require(
                        obs.vacant()
                        and not record
                        and obs.boot == t[2]
                        and gen == t[0]
                        and key == op
                    )
                else:
                    require(
                        record
                        and record["invocation"]
                        and obs.invocation == record["invocation"]
                        and obs.boot == t[2]
                        and obs.active
                        and (not obs.pending or obs.pending == record["job"])
                    )
                intent = dict(
                    channel=q["channel"],
                    generation=gen,
                    operation=op,
                    phase=verb,
                    request=q["request_id"],
                    origin=key,
                )
                artifact = (
                    self.system.artifact() if verb == "start" else record["artifact"]
                )
                inv = record["invocation"] if record else None
                job = record["job"] if record else 0
                expected = artifact if verb == "start" else "allowed"
                require(self.ask(q, verb, inv, job, artifact) == expected)
                self.records.write("fence", intent)
                require(self.system.inspect() == obs)
                allowed = self.ask(q, verb, inv, job, artifact)
                require(allowed == expected)
                job_id = self.system.submit(verb)
                if verb == "stop":
                    self.records.write("fence", intent | dict(stop_job=job_id))
                current = self.system.settle(verb, job_id)
                if verb == "start":
                    require(
                        current.boot == obs.boot
                        and current.active
                        and current.invocation
                        and current.invocation != obs.invocation
                    )
                    inv = canonical_id(current.invocation)
                    self.records.write(
                        key,
                        dict(
                            channel=q["channel"],
                            target=t,
                            invocation=inv,
                            job=job_id,
                            artifact=artifact,
                        ),
                    )
                    require(self.ask(q, "bind", inv, artifact=artifact) == "recorded")
                else:
                    require(current.invocation in (None, inv))
                return "submitted"
            require(record and record["invocation"])
            return self.ask(
                q, verb, record["invocation"], record["job"], record["artifact"]
            )
