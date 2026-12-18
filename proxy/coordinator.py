"""Control-plane lifecycle for one generation. Only offer() is an ingest callback."""
from multiprocessing.connection import wait
import time

from .branch import Branch
from .contract import identity
from .delivery import Outbox, add_loss


def terminal(key, state, reason, sequence=None, code=None, confirmed=0, losses=None, last_range=None, *, dropped=None):
    """An unknown tail is distinct from a clean generation with zero pairs."""
    coverage = []
    for a, b, reason_code in losses or ():
        add_loss(coverage, a, b, reason_code)
    if dropped is None:
        # Direct callers can supply disjoint raw ranges. Outbox supplies
        # its independent count because its ranges may already be mixed.
        dropped = sum(b-a for a, b, _ in losses or ())
    return dict(**key, type="end", status=state, state=state, failure=reason,
                last_sequence=sequence, exit_code=code, confirmed=confirmed,
                losses=coverage, dropped=dropped,
                last_confirmed_range=last_range, confirmed_end=state == "COMPLETED")


def watch_worker(process, receiver, epoch, timeout):
    """Parent-side wait for a final message or OS exit, with a finite deadline.

    Use a dedicated one-way multiprocessing Pipe. Close the parent's copy of
    the sending end after spawning. Run on an external supervisor thread.
    """
    key = identity(epoch)
    ready = wait([receiver, process.sentinel], timeout)
    if receiver in ready or receiver.poll():
        try:
            event = receiver.recv()
        except (EOFError, OSError):
            event = None
        if (isinstance(event, dict) and all(event.get(k) == v for k, v in key.items())
                and event.get("state") in ("COMPLETED", "FAILED", "UNKNOWN")):
            return event
    return terminal(key, "UNKNOWN", "worker_lost" if ready else "worker_timeout",
                    code=process.exitcode)


class Generation:
    """Create before opening FFmpeg, so failed starts have an addressable outcome."""

    def __init__(self, epoch, **limits):
        self.epoch = epoch
        self.key = identity(epoch)
        self.outbox = Outbox(epoch, **limits)
        self.branch = self.final = None

    def start(self, root, profile):
        """Call on a control worker after the coordinator reserves this key."""
        if self.final or self.branch:
            return self.status()
        try:
            self.branch = Branch(root, self.epoch, profile, True, outbox=self.outbox)
        except Exception as exc:
            self.outbox.close()
            self.final = terminal(self.key, "FAILED", "start_" + type(exc).__name__)
        return self.status()

    def offer(self, chunk):
        return self.branch is not None and self.branch.offer(chunk)

    def status(self):
        """Poll from the control thread, including during an asynchronous FFmpeg exit."""
        if self.final:
            return self.final
        if not self.branch:
            return dict(**self.key, state="STARTING")
        observed = self.branch.status()
        return dict(**self.key, state="DRAINING" if observed["done"] else "RUNNING",
                    **observed)

    def finish(self, drain_seconds=6):
        """Signal EOF on the control worker. A separate consumer keeps polling."""
        if self.final:
            return self.final
        if not self.branch:
            self.outbox.close()
            self.final = terminal(self.key, "FAILED", "not_started")
            return self.final
        status = self.branch.finish()
        deadline = time.monotonic() + drain_seconds
        while self.outbox.summary()["pending"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.outbox.close()
        result = self.outbox.summary()
        reason = status["failure"]
        self.final = terminal(self.key, "FAILED" if reason else "COMPLETED", reason,
                              status["sequence"], status["exit"],
                              result["confirmed"], result["losses"], result["last_confirmed_range"],
                              dropped=result["dvr_missed"])
        return self.final


def run_worker(sender, root, epoch, profile, pump, **limits):
    """Child entry point. pump(job) feeds TS and runs an independent ACK consumer.

    The consumer must keep running through drain. The parent owns the worker
    deadline and persists the final event, even if no segment was ever emitted.
    """
    job = None
    try:
        job = Generation(epoch, **limits)
        state = job.start(root, profile)
        if state["state"] != "FAILED":
            pump(job)
        event = job.finish()
    except Exception as exc:
        if job is not None and job.branch is not None:
            job.branch.failure = "worker_" + type(exc).__name__
            event = job.finish(0)
        else:
            event = terminal(identity(epoch), "FAILED", "worker_" + type(exc).__name__)
    try:
        sender.send(event)
    finally:
        sender.close()
