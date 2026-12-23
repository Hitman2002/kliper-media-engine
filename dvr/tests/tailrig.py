"""A recorder rig for DVR-TAIL-1: real Channel/SessionWriter, real API, a Stop at a chosen byte."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import tempfile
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


def stop_and_inspect(data, cut, inspect, *, chunk=1316, **settings):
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
        clock, sequence = now_us(), 0
        view = data[:cut]
        for number in range(0, len(view), chunk):
            channel.record(
                Record(0, sequence, clock + number * 40, view[number : number + chunk])
            )
            sequence += 1
        response = api.post(
            f"/api/v1/channels/{CHANNEL}/recording/stop",
            json={"session_id": sid},
            headers={**AUTH, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 202, response.text
        channel.control()
        rows = [dict(row) for row in catalog.segments(sid)]
        session = dict(catalog.session(sid))
        return inspect(sid, rows, session, storage.session_directory(sid), catalog)
