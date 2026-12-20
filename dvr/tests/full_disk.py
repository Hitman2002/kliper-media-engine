"""Run inside ``unshare -Urm``: record on a really full filesystem, then free space.

Prints one JSON line with what happened. argv: mountpoint, source .ts file.
"""

import json
import subprocess
import sys

from dvr.catalog import Catalog, now_us
from dvr.recorder import Channel
from dvr.settings import Settings
from dvr.storage import Storage
from dvr.wire import Record

mount, source = sys.argv[1], sys.argv[2]
subprocess.run(["mount", "-t", "tmpfs", "-o", "size=1500k", "none", mount], check=True)
channel_id = "11111111-1111-4111-8111-111111111111"
settings = Settings(
    root=mount, channels={channel_id: {}}, quota_bytes=1 << 30, min_free_bytes=0
)
storage = Storage(mount, settings.quota_bytes, 0)
catalog = Catalog(storage.catalog_path)
channel = Channel(channel_id, catalog, storage, settings)
catalog.request("t", "1", "start", {"channel_id": channel_id})
channel.control()
session = channel.writer.id
data = open(source, "rb").read()
sequence, clock = 0, now_us()


def send():
    global sequence, clock
    for i in range(0, len(data), 1316):
        channel.record(Record(0, sequence, clock, data[i : i + 1316]))
        sequence += 1
    clock += 8_000_000
    channel.control()


with open(f"{mount}/ballast", "wb") as ballast:  # leave about 300 KiB
    ballast.write(b"x" * (storage.free_bytes() - 300_000))
send()
full = {
    "health": catalog.session(session)["health"],
    "segments": len(catalog.segments(session)),
}
subprocess.run(["rm", f"{mount}/ballast"], check=True)
channel.writer.retry_after_us = 0
send()
catalog.request("t", "2", "stop", {"session_id": session})
channel.control()
row = catalog.session(session)
print(
    json.dumps(
        {
            "full": full,
            "state": row["state"],
            "health": row["health"],
            "segments": len(catalog.segments(session)),
            "reasons": [e["reason"] for e in catalog.events(session)],
        }
    )
)
