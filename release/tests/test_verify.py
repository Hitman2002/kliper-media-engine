"""verify, artifacts, exit code priority and atomic output."""

import copy
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

from release import manifest
from release.tests.support import (
    RUNTIME_LOCK,
    RepositoryTest,
    mutated,
    put,
    run,
)

PROJECT = Path(manifest.__file__).resolve().parent.parent


def false_hash(document):
    component = document["components"][0]
    component["files"][0]["sha256"] = "0" * 64
    component["digest"] = manifest.sha256(manifest.canonical(component["files"]))


def dropped_component(document):
    document["components"].pop(0)
    document["source"]["file_count"] = sum(
        len(c["files"]) for c in document["components"]
    )


class Facts(RepositoryTest):
    def verify(self, path, *extra):
        return run("verify", path, "--repo", self.repo, *extra)

    def test_sidecar_generator_and_source(self):
        _, document, path = self.generate()
        data = path.read_bytes()
        other = "0" * 64
        cases = {
            "missing sidecar": (data, False, 2),
            "wrong sidecar": (data, b"0" * 64 + b"  manifest.json\n", 4),
            "other generator": (
                mutated(
                    document,
                    lambda x: x["generator"].__setitem__("tool_sha256", other),
                ),
                True,
                4,
            ),
            "consistent but false hash": (mutated(document, false_hash), True, 4),
            "component dropped": (mutated(document, dropped_component), True, 4),
        }
        for name, (raw, checksum, code) in cases.items():
            with self.subTest(name):
                self.assertEqual(
                    self.verify(put(self.directory(), raw, checksum)), code
                )

    def test_artifacts(self):
        art = self.artifacts({"one.deb": b"1", ".hidden": b""})
        code, document, path = self.generate(None, None, "--artifacts", art)
        self.assertEqual(code, 0)
        self.assertEqual(
            [(a["name"], a["size"]) for a in document["artifacts"]],
            [(".hidden", 0), ("one.deb", 1)],
        )
        verify = lambda: self.verify(path, "--artifacts", art)  # noqa: E731
        self.assertEqual(verify(), 0)
        self.assertEqual(self.verify(path), 2)
        plain = self.generate()[2]
        self.assertEqual(self.verify(plain), 0)
        self.assertEqual(self.verify(plain, "--artifacts", art), 4)
        self.assertEqual(self.verify(plain, "--artifacts", self.directory()), 2)
        (art / "one.deb").write_bytes(b"2")
        self.assertEqual(verify(), 4)
        (art / "one.deb").write_bytes(b"1")
        (art / "more").write_bytes(b"x")
        self.assertEqual(verify(), 4)
        (art / "more").unlink()
        (art / ".hidden").unlink()
        self.assertEqual(verify(), 4)
        (art / "one.deb").unlink()
        self.assertEqual(verify(), 2)

    def test_unusable_artifacts(self):
        def symlink(d):
            os.symlink("x", d / "link")

        def subdirectory(d):
            (d / "sub").mkdir()

        def fifo(d):
            os.mkfifo(d / "pipe")

        def unreadable(d):
            (d / "x").chmod(0)

        def empty(d):
            (d / "x").unlink()

        def bad_name(d):
            (d / "a\nb").write_bytes(b"1")

        for make in (symlink, subdirectory, fifo, unreadable, empty, bad_name):
            with self.subTest(make.__name__):
                if make is unreadable and os.geteuid() == 0:
                    continue
                art = self.artifacts({"x": b"1"})
                make(art)
                code, document, _ = self.generate(None, None, "--artifacts", art)
                self.assertEqual((code, document), (2, None))
        missing = self.root / "absent"
        self.assertEqual(self.generate(None, None, "--artifacts", missing)[0], 2)


class ExitPriority(RepositoryTest):
    FAULTS = (
        "no_sidecar",
        "absent_dir",
        "not_json",
        "semantic_invalid",
        "no_dir_arg",
        "unknown_commit",
        "wrong_sidecar",
        "other_generator",
        "source_lie",
        "changed_artifact",
    )
    CONFLICTS = (
        {"no_sidecar", "wrong_sidecar"},
        {"absent_dir", "no_dir_arg"},
        {"not_json", "semantic_invalid"},
    )

    def scenario(self, golden, faults):
        document = copy.deepcopy(golden)
        if "unknown_commit" in faults:
            document["source"]["commit"] = "0" * 40
        if "other_generator" in faults:
            document["generator"]["tool_sha256"] = "0" * 64
        if "source_lie" in faults:
            false_hash(document)
        if "semantic_invalid" in faults:
            document["images"][0]["file"] = "../x"
        data = b"not JSON" if "not_json" in faults else manifest.canonical(document)
        checksum = True
        if "no_sidecar" in faults:
            checksum = False
        elif "wrong_sidecar" in faults:
            checksum = b"wrong\n"
        path = put(self.directory(), data, checksum)
        art = self.artifacts({"a.deb": b"1", "b": b""})
        if "changed_artifact" in faults:
            (art / "a.deb").write_bytes(b"2")
        extra = ["--artifacts", art]
        if "absent_dir" in faults:
            extra = ["--artifacts", art.parent / "absent"]
        if "no_dir_arg" in faults:
            extra = []
        return run("verify", path, "--repo", self.repo, *extra)

    @staticmethod
    def expected(faults):
        if faults & {"no_sidecar", "absent_dir"}:
            return 2
        if faults & {"not_json", "semantic_invalid"}:
            return 3
        if faults & {"no_dir_arg", "unknown_commit"}:
            return 2
        return 4 if faults else 0

    def test_verify_fault_combinations(self):
        art = self.artifacts({"a.deb": b"1", "b": b""})
        golden = self.generate(None, None, "--artifacts", art)[1]
        combinations = [
            set(c)
            for size in range(4)
            for c in itertools.combinations(self.FAULTS, size)
        ]
        combinations = [
            c for c in combinations if not any(x <= c for x in self.CONFLICTS)
        ]
        self.assertEqual(len(combinations), 149)
        wrong = [
            (sorted(c), code)
            for c in combinations
            if (code := self.scenario(golden, c)) != self.expected(c)
        ]
        self.assertEqual(wrong, [])

    def test_generate_combinations(self):
        broken, broken_head = self.variant({RUNTIME_LOCK: "p==1 --hash=sha256:xyz\n"})
        for flags in itertools.product((False, True), repeat=5):
            absent_dir, bad_output, unknown, bad_hash, strict = flags
            with self.subTest(flags=flags):
                repository = broken if bad_hash else self.repo
                revision = broken_head if bad_hash else self.head
                output = self.directory()
                if bad_output:
                    (output / "manifest.json.sha256").mkdir()
                extra = ["--artifacts", self.root / "absent"] if absent_dir else []
                extra += ["--strict"] if strict else []
                code = run(
                    "generate",
                    "0" * 40 if unknown else revision,
                    "--output",
                    output,
                    "--repo",
                    repository,
                    *extra,
                )
                expected = 2 if any(flags[:4]) else 0
                written = (output / "manifest.json").exists()
                self.assertEqual((code, written), (expected, expected == 0))

    def test_strict_blocker_against_bad_input(self):
        repository, head = self.variant({"mystery": "1\n"})
        self.assertEqual(self.generate(repository, head, "--strict")[0], 5)
        code = self.generate(
            repository, head, "--strict", "--artifacts", self.root / "absent"
        )[0]
        self.assertEqual(code, 2)

    def test_unexpected_fault_is_not_a_refusal(self):
        with mock.patch.object(manifest, "generate", side_effect=RuntimeError):
            self.assertEqual(self.generate()[0], 70)


class AtomicOutput(RepositoryTest):
    """A10: never a partial file; a mismatched pair does not verify."""

    def setUp(self):
        self.output = self.directory()
        art = self.artifacts({"a": b"1"})
        self.old = self.generate()[2].read_bytes()
        new_path = self.generate(None, None, "--artifacts", art)[2]
        self.new, self.art = new_path.read_bytes(), art
        put(self.output, self.old)

    def arguments(self):
        return [
            "generate",
            self.head,
            "--output",
            str(self.output),
            "--repo",
            str(self.repo),
            "--artifacts",
            str(self.art),
        ]

    def state(self):
        data = (self.output / "manifest.json").read_bytes()
        side = (self.output / "manifest.json.sha256").read_bytes()
        self.assertIn(data, (self.old, self.new))
        self.assertIn(side, (manifest.sidecar(self.old), manifest.sidecar(self.new)))
        return data == self.new, side == manifest.sidecar(self.new)

    def assert_recovers(self):
        path = self.output / "manifest.json"
        verify = ("verify", path, "--repo", self.repo, "--artifacts", self.art)
        new_data, new_side = self.state()
        if new_data != new_side:
            self.assertEqual(run(*verify), 4)
        self.assertEqual(run(*self.arguments()), 0)
        self.assertEqual(self.state(), (True, True))
        self.assertEqual(run(*verify), 0)

    def test_process_killed_around_each_rename(self):
        script = (
            "import os, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from release import manifest\n"
            "target, after = int(sys.argv[2]), sys.argv[3] == 'after'\n"
            "real, calls = os.replace, []\n"
            "def replace(a, b):\n"
            "    calls.append(b)\n"
            "    if len(calls) == target and not after: os._exit(9)\n"
            "    real(a, b)\n"
            "    if len(calls) == target and after: os._exit(9)\n"
            "manifest.os.replace = replace\n"
            "manifest.main(sys.argv[4:])\n"
        )
        expected = {
            (1, "before"): (False, False),
            (1, "after"): (True, False),
            (2, "before"): (True, False),
            (2, "after"): (True, True),
        }
        for (rename, moment), state in expected.items():
            with self.subTest(rename=rename, moment=moment):
                put(self.output, self.old)
                command = [sys.executable, "-I", "-c", script, str(PROJECT)]
                command += [str(rename), moment, *self.arguments()]
                self.assertEqual(subprocess.run(command).returncode, 9)
                self.assertEqual(self.state(), state)
                self.assert_recovers()

    def test_write_error_on_either_file(self):
        real = os.replace
        for failing in (1, 2):
            with self.subTest(failing=failing):
                put(self.output, self.old)
                calls = []

                def replace(source, target, failing=failing, calls=calls):
                    calls.append(target)
                    if len(calls) == failing:
                        raise OSError(28, "No space left on device")
                    real(source, target)

                with mock.patch.object(manifest.os, "replace", replace):
                    self.assertEqual(run(*self.arguments()), 2)
                self.assertEqual(self.state(), (failing == 2, False))
                leftovers = [p.name for p in self.output.iterdir()]
                self.assertEqual(
                    sorted(leftovers), ["manifest.json", "manifest.json.sha256"]
                )
                self.assert_recovers()

    def test_output_preconditions(self):
        os.symlink("elsewhere", self.output / "link")
        cases = {
            "missing directory": self.root / "no-such",
            "inside artifacts": self.art,
        }
        for name, output in cases.items():
            with self.subTest(name):
                code = run(
                    "generate",
                    self.head,
                    "--output",
                    output,
                    "--repo",
                    self.repo,
                    "--artifacts",
                    self.art,
                )
                self.assertEqual(code, 2)
        (self.output / "manifest.json").unlink()
        os.symlink("elsewhere", self.output / "manifest.json")
        self.assertEqual(run(*self.arguments()), 2)

    def test_sidecar_is_a_checksum_line(self):
        data = self.generate()[2]
        line = data.with_name("manifest.json.sha256").read_text()
        self.assertEqual(line, f"{manifest.sha256(data.read_bytes())}  manifest.json\n")
        self.assertEqual(json.loads(data.read_bytes())["schema_version"], 1)
