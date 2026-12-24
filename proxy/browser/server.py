"""Loopback route emulation for the browser check of proxy/renditions.py (no production code, test harness only).

GET /s/<relative>   `renditions.serve` of the session directory: 200, 404 (FileNotFoundError), 410 (Expired)
POST /ctl/setup     fresh muxed source (two tones) and first publication
POST /ctl/swap      new source with the tones swapped, then publish (query: grace)
POST /ctl/reap      reap(grace) (query: grace)
GET /ctl/log        every served request: [path, status, epoch]; POST /ctl/clear empties it
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from proxy import renditions  # noqa: E402
from proxy.test_renditions_integrity import muxed  # noqa: E402

HLS = os.environ["HLS_JS"]
PAGE = Path(__file__).with_name("page.html")
STATE = {"root": None, "log": [], "tones": (440, 880), "seconds": 40}
LOCK = threading.Lock()
TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t"}


def source(first, second):
    root = STATE["root"]
    for item in Path(root).glob("0*.ts"):
        item.unlink()
    muxed(root, "25/1", [], seconds=STATE["seconds"], first_tone=first, second_tone=second)
    STATE["tones"] = (first, second)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", kind="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/page.html":
            return self.reply(200, PAGE.read_bytes(), "text/html")
        if url.path == "/hls.js":
            return self.reply(200, Path(HLS).read_bytes(), "text/javascript")
        if url.path == "/ctl/log":
            return self.reply(200, json.dumps(STATE["log"]).encode(), "application/json")
        if url.path.startswith("/s/"):
            relative = url.path[3:]
            try:
                data, epoch = renditions.serve(STATE["root"], relative)
                status = 200
            except renditions.Expired:
                data, epoch, status = b"expired", None, 410
            except FileNotFoundError:
                data, epoch, status = b"missing", None, 404
            STATE["log"].append([relative, status, epoch])
            return self.reply(status, data, TYPES.get(Path(relative).suffix, "application/octet-stream"))
        self.reply(404)

    def do_POST(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        with LOCK:
            if url.path == "/ctl/setup":
                STATE["root"] = tempfile.mkdtemp()
                STATE["log"].clear()
                STATE["seconds"] = int(query.get("seconds", ["40"])[0])
                source(440, 880)
                count = renditions.publish(STATE["root"], names=["Traka 1", "Traka 2"])
            elif url.path == "/ctl/swap":
                first, second = STATE["tones"][::-1]
                source(first, second)
                count = renditions.publish(STATE["root"], names=["Traka 1", "Traka 2"], grace=float(query.get("grace", ["30"])[0]))
            elif url.path == "/ctl/reap":
                renditions.reap(STATE["root"], grace=float(query.get("grace", ["30"])[0]))
                count = 0
            elif url.path == "/ctl/clear":
                STATE["log"].clear()
                count = 0
            else:
                return self.reply(404)
        epoch = os.readlink(Path(STATE["root"]) / ".view") if (Path(STATE["root"]) / ".view").is_symlink() else None
        self.reply(200, json.dumps({"count": count, "epoch": epoch, "tones": STATE["tones"]}).encode(), "application/json")


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
