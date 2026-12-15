"""Verify rejection and the receive boundary before dispatch to FastAPI."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cryptography.fernet import Fernet

from control_plane.request_guard import ChannelMutationGuard, MAX_BODY
from control_plane.settings import Credential, Settings, private_file


class RequestGuardTests(unittest.TestCase):
    def run_request(self, headers, chunks):
        count = 0
        sent = []
        received = []

        async def receive():
            nonlocal count
            count += 1
            item = chunks[count - 1]
            if item is None:
                return {"type": "http.disconnect"}
            return {
                "type": "http.request",
                "body": item,
                "more_body": count < len(chunks),
            }

        async def send(message):
            sent.append(message)

        async def downstream(scope, receive, send):
            received.append(await receive())
            await send({"type": "http.response.start", "status": 200})

        digest = sha256(b"synthetic-guard-token").hexdigest()
        settings = Settings(
            "unused",
            Fernet(Fernet.generate_key()),
            (Credential("mgr", "manage", digest),),
        )
        guard = ChannelMutationGuard(downstream, settings)
        asyncio.run(
            guard(
                {
                    "type": "http",
                    "method": "PATCH",
                    "path": "/api/v1/channels/id/configuration",
                    "headers": headers,
                },
                receive,
                send,
            )
        )
        return sent, count, received

    def test_unauthenticated_body_is_never_read(self):
        messages, count, received = self.run_request([], [b"x" * (MAX_BODY + 1)])
        self.assertEqual((messages[0]["status"], count, received), (401, 0, []))

    def test_oversized_advertised_body_is_never_read(self):
        headers = [
            (b"authorization", b"Bearer synthetic-guard-token"),
            (b"content-length", str(MAX_BODY + 1).encode()),
        ]
        messages, count, received = self.run_request(headers, [b"x"])
        self.assertEqual((messages[0]["status"], count, received), (413, 0, []))

    def test_chunked_and_unframed_stop_reading_at_first_excess(self):
        for extra in ([], [(b"transfer-encoding", b"chunked")]):
            messages, count, received = self.run_request(
                [(b"authorization", b"Bearer synthetic-guard-token"), *extra],
                [b"x" * MAX_BODY, b"x", b"must remain unread"],
            )
            self.assertEqual((messages[0]["status"], count, received), (413, 2, []))
            self.assertNotIn(
                "must remain unread", json.dumps(messages[-1]["body"].decode())
            )

    def test_exact_limit_and_disconnect(self):
        auth = [(b"authorization", b"Bearer synthetic-guard-token")]
        messages, count, received = self.run_request(auth, [b"x" * MAX_BODY, b""])
        self.assertEqual(
            (messages[0]["status"], count, len(received[0]["body"])), (200, 2, MAX_BODY)
        )
        self.assertEqual(self.run_request(auth, [b"x", None]), ([], 2, []))


class PrivateFileTests(unittest.TestCase):
    def test_private_credentials_require_regular_owner_only_file(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "token"
            path.write_text("synthetic")
            path.chmod(0o600)
            self.assertEqual(private_file(str(path)), "synthetic")
            symlink = Path(root) / "alias"
            symlink.symlink_to(path)
            with self.assertRaises(OSError):
                private_file(str(symlink))
            pipe = Path(root) / "pipe"
            os.mkfifo(pipe, 0o600)
            with self.assertRaises(ValueError):
                private_file(str(pipe))
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                private_file(str(path))
