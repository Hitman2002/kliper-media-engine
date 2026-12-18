"""Slot 01 only. Synchronous, bounded requests. Never accepts an execution string."""

import time
from threading import Lock
from uuid import uuid4
from .process_backend import BackendError, IdentityMismatch, Unavailable
from .slot_authority import LIMIT, require, canonical_id, in_time

# A Start job bounds itself in systemd (90 s start timeout by default). Past this it is no
# longer waited for: the slot is quarantined and the lease stays.
START_WAIT = 120

# Mutating and proof stages stay under the strict bound. Read-only stages tolerate scheduling jitter.
SLOW = 0.5


def unfinished(obs):
    """The job is still there and there is no process to confirm yet."""
    ready = obs.active and obs.invocation and obs.pid and not obs.empty
    return bool(obs.pending) and not ready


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
        in_time(
            start, LIMIT if stage in ("start", "stop", "certify", "refresh") else SLOW
        )
        return result

    def _await(self, obs, boot, fence):
        """Report a running Start job as temporary: same job, same identity, bounded wait.

        Nothing is recorded, bound or released. The fence keeps the deadline and the first
        new invocation seen, so a restart of this service changes neither.
        """
        require(obs.boot == boot and obs.pending == fence.get("start_job"))
        if obs.invocation and obs.invocation != fence.get("prior"):
            require(fence.get("invocation", obs.invocation) == obs.invocation)
            if "invocation" not in fence:
                self.records.write("fence", fence | dict(invocation=obs.invocation))
        require(time.monotonic() < fence.get("until", 0))
        raise Unavailable("start job still pending")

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
                    obs.boot == t[2]
                    and obs.invocation
                    and obs.invocation != record["invocation"]
                ):
                    raise IdentityMismatch("invocation differs from record")
            if (
                fence
                and fence.get("phase") == "start"
                and fence.get("operation") == key
                and obs.boot == t[2]
                and obs.pending
                and obs.pending == fence.get("start_job")
            ):
                # One wait for the whole Start, also once a PID is there and it is bound.
                require(time.monotonic() < fence.get("until", 0))
            if verb == "inspect":
                record = self._reconcile(q, obs, fence, record)
                if record and record.get("bound") is False and obs.vacant():
                    return "vacant"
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
                    and (
                        not fence
                        or (
                            fence["channel"] == q["channel"]
                            and (
                                fence["generation"] < t[0]
                                or (
                                    fence["generation"] == t[0]
                                    and fence["phase"] in ("start", "stop", "abort")
                                    and fence["operation"] == key
                                )
                            )
                        )
                    )
                )
                return "vacant"
            if verb == "certify" and (not record or record.get("bound") is False):
                # A Start that never produced a recorded invocation. The authority alone proves
                # the empty slot, and a failed call is never evidence by itself.
                require(
                    obs.vacant()
                    and (
                        not fence
                        or (
                            fence["channel"] == q["channel"]
                            and fence["generation"] <= t[0]
                        )
                    )
                )
                require(
                    self.ask(
                        q,
                        "certify",
                        record["invocation"] if record else None,
                        artifact=record["artifact"] if record else None,
                    )
                    == "exited"
                )
                return "exited"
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
                                and fence["phase"] in ("stop", "abort")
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
                if verb == "start":
                    intent |= dict(
                        until=time.monotonic() + START_WAIT, prior=obs.invocation
                    )
                artifact = (
                    self.system.artifact() if verb == "start" else record["artifact"]
                )
                inv = record["invocation"] if record else None
                job = record["job"] if record else 0
                expected = artifact if verb == "start" else "allowed"
                require(self.ask(q, verb, inv, job, artifact) == expected)
                self.records.write("fence", intent)
                try:
                    if self.system.inspect() != obs:
                        raise Unavailable("slot changed during fence")
                    require(self.ask(q, verb, inv, job, artifact) == expected)
                except BackendError:
                    # Nothing was dispatched under this fence, so a later attempt may proceed.
                    self.records.write("fence", intent | dict(phase="abort"))
                    raise
                job_id = self.system.submit(verb)
                intent[f"{verb}_job"] = job_id
                self.records.write("fence", intent)
                current = self.system.settle(verb, job_id)
                if verb == "start":
                    require(current.pending in (0, job_id))
                    if unfinished(current):
                        # The outcome is not known yet. A later inspect may only adopt
                        # this invocation, never repeat the Start.
                        self._await(current, obs.boot, intent)
                    require(
                        current.boot == obs.boot
                        and current.active
                        and current.invocation
                        and current.invocation != obs.invocation
                    )
                    inv = canonical_id(current.invocation)
                    entry = dict(
                        channel=q["channel"],
                        target=t,
                        invocation=inv,
                        job=job_id,
                        artifact=artifact,
                        bound=False,
                    )
                    self.records.write(key, entry)
                    require(self.ask(q, "bind", inv, artifact=artifact) == "recorded")
                    self.records.write(key, dict(entry, bound=True))
                else:
                    require(current.invocation in (None, inv))
                return "submitted"
            require(record and record["invocation"])
            result = self.ask(
                q, verb, record["invocation"], record["job"], record["artifact"]
            )
            if result == "listening" and record.get("unproven"):
                return "unknown"
            return result

    def _reconcile(self, q, obs, fence, record):
        """Repair a live dispatch only. Empty slots require a separate authority proof."""
        t = q["target"]
        key = t[1]
        attempted = bool(
            fence
            and fence["channel"] == q["channel"]
            and fence["generation"] == t[0]
            and fence["operation"] == key
            and fence["phase"] == "start"
        )
        if not record and attempted and not obs.vacant():
            # Start was dispatched and its outcome was never recorded. Do not repeat it.
            # Only the independent authority may bind what is running to this operation.
            if unfinished(obs):
                self._await(obs, t[2], fence)
            require(obs.active and obs.invocation and obs.boot == t[2])
            # A job is ours only if its number was recorded when it was dispatched. An
            # interrupted write leaves nothing to compare with, so no running job is taken.
            require(obs.pending in (0, fence.get("start_job")))
            require(obs.invocation != fence.get("prior"))
            require(obs.invocation == fence.get("invocation", obs.invocation))
            # Without the job number nothing links what runs to the Start that was sent.
            # Observers agreeing on its present identity is not that link. Refuse once, so
            # the slot is quarantined. After that only a claimed Stop asks again, and the
            # record made for it can never confirm the Start.
            unproven = "start_job" not in fence
            if unproven and "refused" not in fence:
                self.records.write("fence", fence | dict(refused=True))
                raise BackendError("running unit is not proven to come from the Start")
            artifact = self.system.artifact()
            require(
                self.ask(q, "adopt", obs.invocation, obs.pending, artifact) == "adopted"
            )
            self.records.write(
                key,
                dict(
                    channel=q["channel"],
                    target=t,
                    invocation=obs.invocation,
                    job=obs.pending,
                    artifact=artifact,
                    unproven=unproven,
                ),
            )
            record = self.records.read(key)
        if record and record.get("bound") is False and not obs.vacant():
            # The authority confirmation was lost. Repeating it is idempotent.
            require(
                obs.boot == t[2]
                and obs.active
                and obs.invocation == record["invocation"]
            )
            require(
                self.ask(q, "bind", record["invocation"], artifact=record["artifact"])
                == "recorded"
            )
            record = dict(record, bound=True)
            self.records.write(key, record)
        return record
