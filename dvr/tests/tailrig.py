"""A recorder rig for DVR-TAIL-1: real Channel/SessionWriter, real API, a Stop at a chosen byte."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import tempfile
import time
import uuid

from fastapi.testclient import TestClient

from dvr.api import create_app
from dvr.catalog import Catalog, now_us
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.wire import Record

CHANNEL = "11111111-1111-4111-8111-111111111111"
TOKEN = "test-token-manage"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@contextmanager
def rig(**settings):
    with tempfile.TemporaryDirectory() as directory:
        config = Settings(
            root=str(Path(directory) / "dvr"),
            channels={CHANNEL: {}},
            quota_bytes=1 << 30,
            min_free_bytes=0,
            archive_root=str(Path(directory) / "archive"),
            public_base_url="http://testserver",
            credentials=(
                {
                    "actor": "t",
                    "role": "manage",
                    "digest": sha256(TOKEN.encode()).hexdigest(),
                },
            ),
            **settings,
        )
        api = TestClient(create_app(config))
        storage = Storage(config.root, 1 << 30, 0)
        catalog = Catalog(storage.catalog_path)
        try:
            yield (
                config,
                api,
                storage,
                catalog,
                Channel(CHANNEL, catalog, storage, config),
            )
        finally:
            catalog.close()


def stop_and_inspect(data, cut, inspect, *, chunk=1316, mode="continue", **settings):
    """Feed ``data[:cut]`` (rounded down to a TS packet), request a Stop, and let it finish.

    ``mode="continue"``: the source goes on after the Stop request (the rest of ``data`` keeps
    arriving, the control loop ticks); ``"gone"``: the signal is gone at the cut. ``inspect`` gets
    ``(session id, segment rows, session row, session directory, catalog)`` and its result is returned
    with the Stop latency (seconds from the request to the end of the session) in ``result_latency``."""
    cut -= cut % 188
    with rig(**settings) as (config, api, storage, catalog, channel):
        response = api.post(
            f"/api/v1/channels/{CHANNEL}/recording/start",
            json={},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 202, response.text
        sid = response.json()["session_id"]
        channel.control()
        channel.feed_wait()
        clock = [now_us(), 0]

        def send(view):
            for number in range(0, len(view), chunk):
                channel.record(
                    Record(
                        0,
                        clock[1],
                        clock[0] + clock[1] * 40,
                        view[number : number + chunk],
                    )
                )
                clock[1] += 1
                if not channel.writer:
                    return

        send(data[:cut])
        response = api.post(
            f"/api/v1/channels/{CHANNEL}/recording/stop",
            json={"session_id": sid},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 202, response.text
        started = time.monotonic()
        channel.control()
        rest = data[cut:] if mode == "continue" else b""
        position = 0
        while (
            catalog.session(sid)["state"] == "stopping"
            and time.monotonic() - started < 10
        ):
            if position < len(rest) and channel.writer:
                send(rest[position : position + chunk * 8])
                position += chunk * 8
            else:
                time.sleep(0.02)
            channel.control()
        latency = time.monotonic() - started
        rows = [dict(row) for row in catalog.segments(sid)]
        session = dict(catalog.session(sid))
        result = inspect(sid, rows, session, storage.session_directory(sid), catalog)
        if isinstance(result, dict):
            result["latency"] = latency
            result["fed_after_stop"] = position
        return result


def settle(channel, catalog, sid, limit=6.0):
    """Tick the control loop until the session ended (a Stop waits, boundedly)."""
    started = time.monotonic()
    while (
        catalog.session(sid)["state"] not in ("completed", "failed")
        and time.monotonic() - started < limit
    ):
        channel.control()
        time.sleep(0.02)


def break_and_inspect(data, cut, how, inspect, *, chunk=1316, **settings):
    """Feed ``data[:cut]``, then end the segment in one of the other ways: ``signal_lost`` (the
    source stops), ``data_loss`` (two records are missing), ``source_reconnect`` (a new generation),
    ``shutdown`` (the recorder is stopped; a new one takes the session over). Then the rest of the
    source arrives (except for ``signal_lost``) and a Stop ends the session."""
    cut -= cut % 188
    settings.setdefault("idle_close_seconds", 0.3)
    settings.setdefault("stop_wait_seconds", 0.3)
    with rig(**settings) as (config, api, storage, catalog, channel):
        response = api.post(
            f"/api/v1/channels/{CHANNEL}/recording/start",
            json={},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        sid = response.json()["session_id"]
        channel.control()
        channel.feed_wait()
        state = {"generation": 0, "sequence": 0}
        clock = now_us()

        def send(view):
            for number in range(0, len(view), chunk):
                channel.record(
                    Record(
                        state["generation"],
                        state["sequence"],
                        clock + state["sequence"] * 40,
                        view[number : number + chunk],
                    )
                )
                state["sequence"] += 1

        send(data[:cut])
        rest = data[cut:]
        if how == "signal_lost":
            time.sleep(config.idle_close_seconds + 0.15)
            channel.control()
            rest = b""
        elif how == "data_loss":
            state["sequence"] += 2
            rest = rest[chunk * 2 :]
        elif how == "source_reconnect":
            state["generation"] = 1
            state["sequence"] = 0
        elif how == "shutdown":
            channel.shutdown()
            channel = Channel(CHANNEL, catalog, storage, config)
            channel.control()
            channel.feed_wait()
            state["generation"] = 0
        send(rest)
        api.post(
            f"/api/v1/channels/{CHANNEL}/recording/stop",
            json={"session_id": sid},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        settle(channel, catalog, sid)
        rows = [dict(row) for row in catalog.segments(sid)]
        session = dict(catalog.session(sid))
        return inspect(sid, rows, session, storage.session_directory(sid), catalog)
