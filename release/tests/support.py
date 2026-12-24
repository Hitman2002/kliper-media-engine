"""Synthetic repositories for the release manifest tests. Nothing here touches the project."""

import contextlib
import copy
import io
import itertools
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from release import manifest

PIN = "alpine:3.20.3@sha256:" + "a" * 64
GATEWAY_INPUTS = [
    "gateway/" + name
    for name in (
        "Dockerfile dvr_sink.c dvr_sink.h gateway.c media_sink.c media_sink.h queue_lock.h"
    ).split()
]
RUNTIME_LOCK = "control_plane/requirements-runtime.lock"
NPM_LOCK = "frontend/package-lock.json"
ATTESTATION = "lab/review/artifact.json"
HASH = "b" * 64
SRI = "sha512-" + "A" * 86 + "=="


def git(repository, *arguments) -> str:
    environment = dict(
        os.environ,
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@invalid",
        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z",
        GIT_COMMITTER_DATE="2026-01-01T00:00:00Z",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
    )
    command = ["git", "-C", str(repository), "-c", "advice.detachedHead=false"]
    done = subprocess.run(
        command + list(arguments), check=True, capture_output=True, env=environment
    )
    return done.stdout.decode().strip()


def commit(repository, files: dict) -> str:
    """Write (or with None delete) files, commit everything and return the commit."""
    for path, body in files.items():
        target = Path(repository) / path
        if body is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            target.write_bytes(body)
        else:
            target.write_text(body)
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", "c", "--allow-empty")
    return git(repository, "rev-parse", "HEAD")


def attestation_file(accepted: str, **changes) -> str:
    document = {
        "decision": "GO",
        "signoff": "owner",
        "candidate": {"accepted_source_sha": accepted},
    }
    document.update(changes)
    return json.dumps(document) + "\n"


def fixture(repository: Path) -> tuple[str, str]:
    """A minimal product tree without blockers; fixed dates give fixed commit ids."""
    subprocess.run(["git", "init", "-q", "-b", "main", str(repository)], check=True)
    files = {path: f"// {path}\n" for path in GATEWAY_INPUTS}
    lock = {
        "lockfileVersion": 3,
        "packages": {
            "": {},
            "node_modules/a": {"version": "1.0.0", "integrity": SRI, "license": "MIT"},
        },
    }
    files.update(
        {
            "gateway/Dockerfile": f"FROM {PIN} AS build\n"
            f"RUN apk add --no-cache libsrt=1.5.3-r0\nFROM {PIN}\n",
            "control_plane/app.py": "x = 1\n",
            "control_plane/migrations/001_a.sql": "select 1;\n",
            RUNTIME_LOCK: f"pkg==1.0 \\\n    --hash=sha256:{HASH}\n",
            "control_plane/requirements-test.lock": f"tst==2.0 --hash=sha256:{HASH}\n",
            "release/requirements.lock": f"packaging==25.0 --hash=sha256:{HASH}\n",
            "release/requirements-pip24.lock": f"pip==24.0 --hash=sha256:{HASH}\n",
            "release/requirements-pip25.lock": f"pip==25.3 --hash=sha256:{HASH}\n",
            "release/requirements-test.lock": f"lnt==3.0 --hash=sha256:{HASH}\n",
            NPM_LOCK: json.dumps(lock),
            "dvr/catalog.py": "c = 1\n",
            "dvr/proxy_store.py": "p = 1\n",
            "docs/openapi.json": "{}\n",
            "docs/dvr-openapi.json": "{}\n",
            "proxy/contract-v2.schema.json": "{}\n",
            "gateway/tests/test_a.py": "t = 1\n",
        }
    )
    base = commit(repository, files)
    head = commit(repository, {ATTESTATION: attestation_file(base)})
    return base, head


def run(*arguments, source_only=True) -> int:
    """The CLI entry point in process; returns the exit code.

    ``verify`` asks for the declared sources alone unless a test is about installed inventory.
    """
    if arguments[0] == "verify" and source_only:
        arguments = (*arguments, "--source-only")
    with contextlib.redirect_stderr(io.StringIO()):
        with contextlib.redirect_stdout(io.StringIO()):
            return manifest.main([str(a) for a in arguments])


def put(directory: Path, data: bytes, checksum=True) -> Path:
    """A manifest file with a matching, a given or no sidecar."""
    target = directory / manifest.MANIFEST_NAME
    target.write_bytes(data)
    if checksum:
        content = manifest.sidecar(data) if checksum is True else checksum
        (directory / manifest.SIDECAR_NAME).write_bytes(content)
    return target


def mutated(document: dict, change) -> bytes:
    """Canonical bytes of a changed copy, so that only the intended rule is broken."""
    other = copy.deepcopy(document)
    change(other)
    return manifest.canonical(other)


def assign(*keys, value):
    def change(document):
        node = document
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = value

    return change


def blockers(document: dict) -> list[str]:
    return sorted({g["code"] for g in document["gaps"] if g["severity"] == "blocker"})


class RepositoryTest(unittest.TestCase):
    """One fixture repository per class; cases that change it work on a copy."""

    @classmethod
    def setUpClass(cls):
        cls._temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls._temporary.name)
        cls.repo = cls.root / "repo"
        cls.base, cls.head = fixture(cls.repo)
        cls._counter = itertools.count()

    @classmethod
    def tearDownClass(cls):
        cls._temporary.cleanup()

    def directory(self) -> Path:
        path = self.root / f"d{next(self._counter)}"
        path.mkdir()
        return path

    def variant(self, files: dict) -> tuple[Path, str]:
        """A copy of the fixture with one more commit."""
        repository = self.directory() / "r"
        shutil.copytree(self.repo, repository)
        return repository, commit(repository, files)

    def generate(self, repository=None, revision=None, *extra):
        """``(exit code, manifest or None, manifest path)``."""
        output = self.directory()
        code = run(
            "generate",
            revision or self.head,
            "--output",
            output,
            "--repo",
            repository or self.repo,
            *extra,
        )
        target = output / manifest.MANIFEST_NAME
        document = json.loads(target.read_bytes()) if target.is_file() else None
        return code, document, target

    def artifacts(self, files: dict) -> Path:
        directory = self.directory()
        for name, body in files.items():
            (directory / name).write_bytes(body)
        return directory
