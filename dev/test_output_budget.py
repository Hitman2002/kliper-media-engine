"""Run with python3 -m unittest discover -s dev."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import output_budget

GIB = 1 << 30


class OutputBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files = [self.root / f"ch{i:02d}.ts" for i in range(10)]
        usage = self.enterContext(patch.object(shutil, "disk_usage"))
        self.usage = usage
        usage.return_value.free = 100 * GIB

    def assert_rejected(self, text, *args):
        with self.assertRaises(SystemExit) as caught:
            output_budget.check(*args)
        self.assertIn(text, str(caught.exception))

    def test_ten_channels_of_eight_gib(self):
        output_budget.check(self.files, 8 * GIB, 80 * GIB, 2 * GIB)

    def test_total_budget(self):
        self.assert_rejected("budget", self.files, 8 * GIB, 80 * GIB - 1, 0)

    def test_free_space(self):
        self.usage.return_value.free = 81 * GIB
        self.assert_rejected("free space", self.files, 8 * GIB, 80 * GIB, 2 * GIB)

    def test_existing_bytes_need_no_new_space(self):
        with self.files[0].open("wb") as handle:
            handle.truncate(GIB)
        self.usage.return_value.free = 7 * GIB
        output_budget.check(self.files[:1], 8 * GIB, 8 * GIB, 0)

    def test_oversized_existing_file_counts(self):
        with self.files[0].open("wb") as handle:
            handle.truncate(9 * GIB)
        self.assert_rejected("budget", self.files[:1], 8 * GIB, 8 * GIB, 0)

    def test_every_filesystem_is_checked(self):
        first, second = self.root / "a", self.root / "b"
        first.mkdir()
        second.mkdir()
        real_stat = Path.stat

        def stat(path, *args, **kwargs):
            result = real_stat(path, *args, **kwargs)
            if path != second:
                return result
            fields = list(result)
            fields[2] = result.st_dev + 1  # st_dev
            return os.stat_result(fields)

        self.usage.side_effect = lambda path: type("U", (), {"free": (9 if path == first else 7) * GIB})
        with patch.object(Path, "stat", stat):
            self.assert_rejected(str(second), [first / "x.ts", second / "y.ts"], 8 * GIB, 16 * GIB, 0)

    def test_per_file_bounds(self):
        for value in (0, 187, output_budget.MAX_FILE_BYTES + 1):
            self.assert_rejected("limit", self.files[:1], value, 100 * GIB, 0)


if __name__ == "__main__":
    unittest.main()
