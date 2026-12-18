"""Failure boundaries independent of a particular NVIDIA installation."""
from datetime import datetime, timezone
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from .branch import Branch, Profile
from .timeline import Epoch, locate


class ProxyTests(unittest.TestCase):
    def test_fallback(self):
        with patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
            self.assertEqual(Profile().resolve(), "cpu")
            with self.assertRaises(RuntimeError):
                Profile(backend="nvenc").resolve()

    def test_lookup(self):
        data = dict(session="a", discontinuity=2, frames=[[4, 3600, 4600]])
        self.assertEqual(locate(data, "a", 2, 4600), (4, 3600))
        for args in [("b", 2, 4600), ("a", 1, 4600), ("a", 2, 4601)]:
            with self.assertRaises(LookupError):
                locate(data, *args)

    def test_isolation(self):
        with self.assertRaises(ValueError):
            Epoch("..", datetime.now(timezone.utc), 0, 0, 0, "25/1")
        with self.assertRaises(ValueError):
            Profile(height=721)
        with tempfile.TemporaryDirectory() as root:
            epoch = Epoch("a", datetime.now(timezone.utc), 0, 0, 0, "25/1")
            b = Branch(root, epoch, Profile(backend="cpu"))
            self.assertFalse(b.offer(bytes(65537)))
            self.assertTrue(b.finish()["failure"])
            with self.assertRaises(FileExistsError):
                Branch(root, epoch, Profile(backend="cpu"))
