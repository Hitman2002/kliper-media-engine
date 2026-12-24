"""A library built from pinned source: what is accepted, and everything near it that is not.

No Docker: the rules are pointed at a small fixture and the build is stood in for.
"""

import json
import shutil
import unittest
from unittest import mock

from release import inventory, manifest
from release.tests.support import PIN, RepositoryTest, commit
from release.tests.support import git as test_git
from release.tests import test_inventory
from release.tests.test_inventory import Link, database, write_archive

PIN_FILE = "gateway/libsrt/pin.env"
SCRIPT = "gateway/libsrt/build-libsrt.sh"
DOCKERFILE = "gateway/Dockerfile"
ACCEPTED = {
    "LIBSRT_VERSION": "1.5.7",
    "LIBSRT_REPO": "https://example.invalid/srt",
    "LIBSRT_COMMIT": "1" * 40,
    "LIBSRT_TREE": "2" * 40,
    "LIBSRT_MANIFEST_SHA256": "3" * 64,
}
PIN_TEXT = "# pinned\n" + "".join(f"{k}={v}\n" for k, v in ACCEPTED.items())
SCRIPT_TEXT = "#!/bin/sh\n. ./pin.env\n"
TEXT = f"""FROM {PIN} AS libsrt
RUN apk add --no-cache build-base=1-r0
COPY libsrt/ /libsrt/
RUN /libsrt/build-libsrt.sh /opt/libsrt && \\
    cp -a /opt/libsrt/lib /opt/runtime/lib
FROM {PIN} AS build
RUN apk add --no-cache jansson-dev=1-r0
COPY --from=libsrt /opt/libsrt/include /usr/local/include
COPY --from=libsrt /opt/libsrt/lib /usr/local/lib
FROM {PIN}
RUN apk add --no-cache jansson=1-r0
COPY --from=libsrt /opt/runtime/ /usr/local/
"""
LIBRARY = b"library"
RECORD = "".join(
    f"libsrt_{key}={value}\n"
    for key, value in {
        "version": "1.5.7",
        "commit": "1" * 40,
        "tree": "2" * 40,
        "manifest_sha256": "3" * 64,
        "file": "libsrt.so.1.5.7",
        "sha256": manifest.sha256(LIBRARY),
    }.items()
).encode()
PACKAGES = {
    "libsrt": {"build-base": ("1-r0", {"usr/bin/cc": b"cc"})},
    "build": {"jansson-dev": ("1-r0", {"usr/include/jansson.h": b"h"})},
    "": {"jansson": ("1-r0", {"usr/lib/libjansson.so": b"j"})},
}
RUNTIME = {
    "lib/libsrt.so.1.5": Link("libsrt.so.1.5.7"),
    "lib/libsrt.so.1.5.7": LIBRARY,
    "share/kliper/libsrt-build.txt": RECORD,
}


def under(directory: str, files: dict) -> dict:
    return {f"{directory}/{path}": content for path, content in files.items()}


class Image:
    """The three stages as a faithful build would leave them; tests change one thing."""

    def __init__(self):
        self.changes: dict[str, dict] = {}
        self.packages = {stage: dict(value) for stage, value in PACKAGES.items()}
        self.version = "1.5.7"

    def files(self, stage: str) -> dict:
        files = {
            "lib/apk/db/installed": database(self.packages[stage]),
            "etc/apk/world": b"\n",
        }
        for _, owned in self.packages[stage].values():
            files.update(owned)
        headers = {"srt/srt.h": b"header"}
        libraries = {
            "libsrt.so": Link("libsrt.so.1.5"),
            "libsrt.so.1.5": Link("libsrt.so.1.5.7"),
            "libsrt.so.1.5.7": LIBRARY,
        }
        if stage == "libsrt":
            files.update({"libsrt/pin.env": PIN_TEXT.encode()})
            files.update({"libsrt/build-libsrt.sh": SCRIPT_TEXT.encode()})
            files.update(under("opt/libsrt/include", headers))
            files.update(under("opt/libsrt/lib", libraries))
            files.update(under("opt/libsrt", RUNTIME))
            files.update(under("opt/runtime", RUNTIME))
        elif stage == "build":
            files.update(under("usr/local/include", headers))
            files.update(under("usr/local/lib", libraries))
            # What the runtime copy adds below opt/libsrt/lib is below usr/local/lib too.
            files["gateway"] = b"binary"
        else:
            files.update(under("usr/local", RUNTIME))
            files["usr/local/bin/kliper-gateway"] = b"binary"
        files.update(self.changes.get(stage, {}))
        return {p: c for p, c in files.items() if c is not None}

    def build(self, repository, commit_id, rule, pinned, destination):
        for stage in rule["stages"]:
            labels = {}
            if not stage:
                labels = {
                    rule["source_label"]: commit_id,
                    "io.kliper.libsrt-version": self.version,
                }
            write_archive(
                destination / f"{rule['name']}.{stage or 'final'}.oci.tar",
                [self.files(stage)],
                labels,
            )
        # Physical lines of the FROM instructions, which is what BuildKit reports.
        text = test_git(repository, "show", f"{commit_id}:{DOCKERFILE}")
        starts = [
            n for n, line in enumerate(text.split("\n"), 1) if line.startswith("FROM ")
        ]
        return dict(zip(("libsrt", "build", ""), starts, strict=True))


class SourceBuild(RepositoryTest):
    create = test_inventory.Synthetic.create
    check = test_inventory.Synthetic.check
    record = test_inventory.Synthetic.record
    assert_refused = test_inventory.Synthetic.assert_refused

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.head = commit(
            cls.repo, {DOCKERFILE: TEXT, PIN_FILE: PIN_TEXT, SCRIPT: SCRIPT_TEXT}
        )
        rules = json.loads(manifest.RULES_FILE.read_bytes())
        (build,) = rules["built_images"][0]["source_builds"]
        stage = dict(manifest.docker_stages(TEXT))["libsrt"]
        build.update(
            accepted=ACCEPTED,
            script_sha256=manifest.sha256(SCRIPT_TEXT.encode()),
            stage_sha256=manifest.stage_digest(stage),
        )
        cls.rules = cls.root / "components.json"
        cls.rules.write_text(json.dumps(rules))

    def setUp(self):
        self.image = Image()
        for patch in (
            mock.patch.object(inventory, "build", self.image.build),
            mock.patch.object(manifest, "RULES_FILE", self.rules),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_accepted_build_is_declared_recorded_and_verified(self):
        code, output = self.create()
        self.assertEqual(code, 0)
        document = json.loads((output / "manifest.json").read_bytes())
        (item,) = [d for d in document["dependencies"] if d["ecosystem"] == "source"]
        self.assertEqual((item["name"], item["version"]), ("libsrt", "1.5.7"))
        self.assertEqual(item["hashes"][0], "git-commit:" + "1" * 40)
        final, build, source = self.record(output)["images"]
        self.assertEqual(source["stage"], "libsrt")
        self.assertEqual(
            final["source_builds"][0]["library_sha256"], manifest.sha256(LIBRARY)
        )
        paths = [f["path"] for f in final["files_outside_packages"]]
        self.assertIn("usr/local/lib/libsrt.so.1.5.7", paths)
        self.assertEqual(self.check(output), 0)

    def refused_generation(self, files: dict):
        repository, revision = self.variant(files)
        code, document, _ = self.generate(repository, revision)
        self.assertEqual((code, document), (2, None))

    def test_only_the_accepted_sources_are_generated(self):
        cases = {
            "other commit": {PIN_FILE: PIN_TEXT.replace("1" * 40, "4" * 40)},
            "other tree": {PIN_FILE: PIN_TEXT.replace("2" * 40, "4" * 40)},
            "other file hash": {PIN_FILE: PIN_TEXT.replace("3" * 64, "4" * 64)},
            "pin runs a command": {PIN_FILE: PIN_TEXT + "X=$(id)\n"},
            "pin assigns twice": {PIN_FILE: PIN_TEXT + "LIBSRT_VERSION=1.5.7\n"},
            "other script": {SCRIPT: SCRIPT_TEXT + "apk add curl\n"},
            "further file": {"gateway/libsrt/extra.patch": "x\n"},
            "pin removed": {PIN_FILE: None},
            "script replaced by a copy": {
                DOCKERFILE: TEXT.replace(
                    "COPY libsrt/ /libsrt/\n",
                    "COPY libsrt/ /libsrt/\nCOPY gateway.c /libsrt/build-libsrt.sh\n",
                )
            },
            "other base image": {
                DOCKERFILE: TEXT.replace(PIN + " AS libsrt", PIN[:-1] + "b AS libsrt")
            },
            "second call elsewhere": {
                DOCKERFILE: TEXT + "RUN /libsrt/build-libsrt.sh /opt/libsrt\n"
            },
            "another script elsewhere": {DOCKERFILE: TEXT + "RUN /opt/build.sh\n"},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.refused_generation(files)

    def test_only_the_accepted_files_are_installed(self):
        record = "usr/local/share/kliper/libsrt-build.txt"
        library = "usr/local/lib/libsrt.so.1.5.7"
        cases = {
            "another library": ("", {library: b"other"}),
            "library missing": ("", {library: None}),
            "link elsewhere": ("", {"usr/local/lib/libsrt.so.1.5": Link("/tmp/x")}),
            "further file": ("", {"usr/local/lib/libother.so": b"x"}),
            "further copy": ("", {"usr/local/include/srt/srt.h": b"header"}),
            "record edited": ("", {record: RECORD.replace(b"1" * 40, b"4" * 40)}),
            "record repeated": ("", {record: RECORD + b"libsrt_version=1.5.7\n"}),
            "header differs": ("build", {"usr/local/include/srt/srt.h": b"other"}),
            "file beside the copy": ("build", {"usr/local/lib/x.so": b"x"}),
            "output not copied": ("libsrt", {"opt/runtime/lib/x": b"x"}),
            "outside the output": ("libsrt", {"opt/other": b"x"}),
            "script differs": ("libsrt", {"libsrt/build-libsrt.sh": b"other"}),
            "output links out": (
                "libsrt",
                {"opt/libsrt/lib/libsrt.so": Link("/etc/passwd")},
            ),
        }
        for name, (stage, changes) in cases.items():
            with self.subTest(name):
                self.image.changes = {stage: changes}
                self.assert_refused()

    def test_version_label_and_distribution_package(self):
        self.image.version = "1.5.3"
        self.assert_refused()
        self.image.version = "1.5.7"
        for stage in ("", "libsrt"):
            with self.subTest(stage):
                self.image.packages = {s: dict(v) for s, v in PACKAGES.items()}
                self.image.packages[stage]["libsrt"] = ("1.5.3-r0", {"usr/x": b"x"})
                self.assert_refused()

    def test_changed_archive_fails_verification(self):
        code, output = self.create()
        self.assertEqual(code, 0)
        other = self.directory()
        self.image.changes = {"": {"usr/local/bin/kliper-gateway": b"other"}}
        code, changed = self.create(output=other)
        self.assertEqual(code, 0)
        shutil.copy(
            changed / "images" / "gateway.final.oci.tar",
            output / "images" / "gateway.final.oci.tar",
        )
        self.assertEqual(self.check(output, "--no-rebuild"), 4)

    def test_declared_package_after_a_continued_instruction_stays_in_its_stage(self):
        # Logical line numbers fall behind physical ones after a continuation.
        source = "cp -a /opt/libsrt/lib /opt/runtime/lib"
        text = TEXT.replace(source, "true && \\\n" * 6 + "    " + source)
        rules = json.loads(self.rules.read_text())
        stage = dict(manifest.docker_stages(text))["libsrt"]
        rules["built_images"][0]["source_builds"][0]["stage_sha256"] = (
            manifest.stage_digest(stage)
        )
        other = self.directory() / "rules.json"
        other.write_text(json.dumps(rules))
        repository, revision = self.variant({DOCKERFILE: text})
        with mock.patch.object(manifest, "RULES_FILE", other):
            code, _ = self.create(revision=revision, repository=repository)
        self.assertEqual(code, 0)


class ApkLog(unittest.TestCase):
    def test_only_the_time_of_a_run_is_ignored(self):
        path = "var/log/apk.log"
        first = b"Running `apk add x` at 2026-01-01 00:00:00\nOK\n"
        later = first.replace(b"00:00:00", b"11:11:11")
        other = first.replace(b"add x", b"add y")
        self.assertEqual(inventory._stable(path, first), inventory._stable(path, later))
        self.assertNotEqual(
            inventory._stable(path, first), inventory._stable(path, other)
        )
        self.assertNotEqual(
            inventory._stable("usr/bin/x", first), inventory._stable("usr/bin/x", later)
        )
