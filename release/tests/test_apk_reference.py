"""The apk inventory against what sh, and in CI BuildKit, really hand to apk.

``apk`` is replaced by a stub that only records its arguments, so nothing is ever installed.
The BuildKit comparison needs Docker and a registry; it runs when KLIPER_BUILDKIT_ORACLE=1.
"""

import itertools
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from release import manifest

IMAGE = "alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"
FIRST = [
    "apk add p1",
    "apk --no-cache add p1=1-r0",
    "/sbin/apk -U add p1",
    "apk add --virtual .v p1",
    "apk add -X http://x/r p1",
    'apk add "p1"',
    "apk add p\\1",
    "ap'k' add p1",
    "X=1 apk add p1",
]
SECOND = [
    "apk add p2",
    "true",
    "apk del p9",
    "apk update",
    "if true; then apk add p2; fi",
    "if false; then apk add p2; else apk add p3; fi",
    'case "$A" in x) apk add p2;; *) apk add p3;; esac',
    "apk add p2 >/dev/null 2>&1",
    "echo apk_ 2>/dev/null",
    "exit 0",
]
JOINS = [" && ", "; ", " || "]
BREAKS = [None, " \\\n  ", " \\\n# note \\\n\n  ", " \\  \n"]


def commands() -> list[str]:
    """Every combination; a line break replaces the blank after the connector."""
    result = []
    for number, (first, join, second) in enumerate(
        itertools.product(FIRST, JOINS, SECOND)
    ):
        broken = BREAKS[number % len(BREAKS)]
        result.append(
            first + (join if broken is None else join.rstrip() + broken) + second
        )
    return result


def parsed(command: str) -> set[str]:
    body = f"FROM {IMAGE}\nRUN {command}\n".encode()
    return {
        d["name"] + ("=" + d["version"] if "version" in d else "")
        for d in manifest.read_dockerfile_apk("D", body)
    }


def installed(calls) -> set[str]:
    """Package words of the recorded ``apk … add …`` calls."""
    found = set()
    for call in calls:
        words = call.split()
        if "add" not in words:
            continue
        rest = iter(words[words.index("add") + 1 :])
        for word in rest:
            if word in ("--virtual", "-X"):
                next(rest)
            elif not word.startswith("-"):
                found.add(word)
    return found


def branches(command: str) -> bool:
    return any(w in command for w in ("if ", "case ", "||", "exit"))


class Differential(unittest.TestCase):
    def check(self, cases, observed):
        wrong = []
        for command, real in zip(cases, observed):
            ours = parsed(command)
            # A branch not taken is still recorded; otherwise the two must be equal.
            if not (real <= ours if branches(command) else real == ours):
                wrong.append((command, sorted(ours), sorted(real)))
        self.assertEqual(wrong[:5], [])

    def test_sh_runs_nothing_the_inventory_misses(self):
        cases = commands()
        with tempfile.TemporaryDirectory() as directory:
            stub = Path(directory) / "apk"
            stub.write_text('#!/bin/sh\necho "$*" >>"$LOG"\n')
            stub.chmod(0o700)
            observed = []
            for number, command in enumerate(cases):
                log = Path(directory) / f"log{number}"
                # sh joins the continued lines the way docker_instructions does.
                ((_, joined),) = manifest.docker_instructions("RUN " + command)
                subprocess.run(
                    ["/bin/sh", "-c", joined[4:].replace("/sbin/apk", str(stub))],
                    env={"PATH": directory, "LOG": str(log)},
                    capture_output=True,
                    timeout=10,
                )
                observed.append(
                    installed(log.read_text().split("\n") if log.exists() else [])
                )
        self.assertGreater(len(cases), 250)
        self.check(cases, observed)

    @unittest.skipUnless(
        os.environ.get("KLIPER_BUILDKIT_ORACLE") == "1", "needs Docker"
    )
    def test_buildkit_runs_nothing_the_inventory_misses(self):
        cases = commands()[::3]
        # The oracle's own stub is written by a step the tool never sees.
        stages = [
            f"FROM {IMAGE} AS c{n}\n"
            f"RUN printf '#!/bin/sh\\necho STUB {n} \"$*\" >/proc/1/fd/1\\n' >/sbin/apk\n"
            f"RUN {command}\n"
            for n, command in enumerate(cases)
        ]
        copies = "".join(
            f"COPY --from=c{n} /etc/hostname /c{n}\n" for n in range(len(cases))
        )
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "Dockerfile").write_text(
                "".join(stages) + f"FROM {IMAGE}\n" + copies
            )
            done = subprocess.run(
                ["docker", "buildx", "build", "--network", "none", "--no-cache"]
                + ["--progress=plain", "--output", "type=cacheonly", directory],
                capture_output=True,
                text=True,
                timeout=900,
            )
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        calls = [[] for _ in cases]
        for number, call in re.findall(r"STUB (\d+) (.*)$", done.stderr, re.M):
            calls[int(number)].append(call)
        observed = [installed(c) for c in calls]
        self.assertGreater(sum(map(bool, observed)), len(cases) // 2)
        self.check(cases, observed)

    def test_wrapping_a_call_refuses(self):
        """No indirection around an accepted call may yield a successful, shorter list."""
        wrappers = [
            "env {}",
            "xargs {}",
            "exec {}",
            "command {}",
            "nice {}",
            'sh -c "{}"',
            "eval '{}'",
            "({})",
            "echo $({})",
            "T=/sbin/apk && $T add p2",
            "export T=/sbin/apk && $T add p2",
            "{} | cat",
            "{} &",
            "{} >",
            "{} <<EOF",
        ]
        for wrapper, join in itertools.product(wrappers, JOINS):
            command = "apk add p1" + join + wrapper.format("apk add p2")
            with self.subTest(command):
                with self.assertRaises(manifest.Failure) as caught:
                    parsed(command)
                self.assertEqual(caught.exception.code, 2)
