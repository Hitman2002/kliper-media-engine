"""The reader unit's real command line against a server that redirects first, like MediaMTX."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

UNIT = Path(__file__).resolve().parents[2] / "lab" / "review" / "kliper-reader.service"
URL = "http://10.63.2.1:8888/ch01/index.m3u8"


def server(final_status):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if "cookieCheck" not in self.path:
                self.send_response(302)
                self.send_header("Location", self.path + "?cookieCheck=1")
            else:
                self.send_response(final_status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


@unittest.skipUnless(shutil.which("curl"), "needs curl")
class ReaderUnitTests(unittest.TestCase):
    def run_reader(self, final_status):
        line = next(
            row.removeprefix("ExecStart=")
            for row in UNIT.read_text().splitlines()
            if row.startswith("ExecStart=")
        )
        httpd = server(final_status)
        thread = Thread(target=httpd.serve_forever)
        thread.start()
        try:
            with TemporaryDirectory() as temp:
                netrc = Path(temp) / "reader"
                netrc.write_text("machine 127.0.0.1 login preview password x\n")
                url = f"http://127.0.0.1:{httpd.server_port}/ch01/index.m3u8"
                self.assertIn(URL, line)
                argv = shlex.split(line.replace("%d/reader", str(netrc)))
                argv[0] = shutil.which("curl")
                argv[argv.index(URL)] = url
                return subprocess.run(
                    [*argv, "--noproxy", "*"], capture_output=True, timeout=20
                ).returncode
        finally:
            httpd.shutdown()
            thread.join()
            httpd.server_close()

    def test_refused_credentials_after_a_redirect_fail(self):
        self.assertEqual(self.run_reader(401), 22)

    def test_missing_stream_after_a_redirect_fails(self):
        self.assertEqual(self.run_reader(404), 22)

    def test_playlist_after_a_redirect_succeeds(self):
        self.assertEqual(self.run_reader(200), 0)


if __name__ == "__main__":
    unittest.main()
