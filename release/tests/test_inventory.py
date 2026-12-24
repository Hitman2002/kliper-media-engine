"""Installed inventory: what is refused, what verifies, and real builds of hostile Dockerfiles.

The first class needs no Docker: it writes OCI archives itself and stands in for the build.
The second builds real images and runs when KLIPER_BUILDKIT_ORACLE=1.
"""

import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import tarfile
import unittest
from pathlib import Path
from unittest import mock

from release import inventory, manifest
from release.tests.support import PIN, RepositoryTest, run

REAL = "alpine:3.20.3@sha256:1e42bbe2508154c9126d48c2b8a75420c3544343bf86fd041fb7527e017a4b4a"


def checksum(content: bytes) -> str:
    return "Q1" + base64.b64encode(hashlib.sha1(content).digest()).decode()  # noqa: S324


def database(packages: dict) -> bytes:
    """``{name: (version, {path: content})}`` as lib/apk/db/installed."""
    blocks = []
    for name, (version, files) in packages.items():
        lines = ["C:Q1" + "a" * 27 + "=", "P:" + name, "V:" + version, "A:x86_64"]
        for path, content in files.items():
            directory, _, base = path.rpartition("/")
            lines += ["F:" + directory, "R:" + base, "Z:" + checksum(content)]
        blocks.append("\n".join(lines))
    return ("\n\n".join(blocks) + "\n\n").encode()


class Link(str):
    """A symbolic link entry of a synthetic layer."""


def layer(entries: dict) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for path, content in entries.items():
            member = tarfile.TarInfo(path)
            if isinstance(content, Link):
                member.type, member.linkname = tarfile.SYMTYPE, content
                archive.addfile(member)
                continue
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return gzip.compress(stream.getvalue(), mtime=0)


def write_archive(path: Path, layers: list[dict], labels: dict) -> None:
    blobs = {}

    def add(data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return "sha256:" + digest

    config = {"os": "linux", "architecture": "amd64", "config": {"Labels": labels}}
    document = {
        "config": {"digest": add(json.dumps(config).encode())},
        "layers": [{"digest": add(layer(entries))} for entries in layers],
    }
    index = {"manifests": [{"digest": add(json.dumps(document).encode())}]}
    with tarfile.open(path, "w") as archive:
        items = {"index.json": json.dumps(index).encode()}
        items.update({"blobs/sha256/" + d: data for d, data in blobs.items()})
        for name, data in items.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))


PACKAGES = {
    "alpine-baselayout": ("3.6.5-r0", {"etc/shadow": b"as shipped"}),
    "libsrt": ("1.5.3-r0", {"usr/lib/libsrt.so": b"srt"}),
    "libstdc++": ("13.2.1-r1", {"usr/lib/libstdc++.so": b"cxx"}),
}


class Image:
    """A stand-in for one built gateway image; tests change its parts before the build."""

    def __init__(self):
        self.packages = dict(PACKAGES)
        self.world = b"libsrt=1.5.3-r0\n"
        self.shadow = b"root:!::0:::::\nkliper:!:20000:0:99999:7:::\n"
        self.extra: list[dict] = []
        self.label = None
        self.missing = None  # (stage, package) left out of that stage only

    def layers(self, stage: str) -> list[dict]:
        packages = {
            name: value
            for name, value in self.packages.items()
            if (stage, name) != self.missing
        }
        files = {
            "lib/apk/db/installed": database(packages),
            "etc/apk/world": self.world,
        }
        for _, (_, owned) in packages.items():
            files.update(owned)
        files["etc/shadow"] = self.shadow  # adduser changes it
        files["gateway" if stage else "usr/local/bin/kliper-gateway"] = b"binary"
        return [files, *self.extra]

    def build(self, repository, commit, rule, pinned, destination):
        for stage in rule["stages"]:
            write_archive(
                destination / f"{rule['name']}.{stage or 'final'}.oci.tar",
                self.layers(stage),
                {} if stage else {rule["source_label"]: self.label or commit},
            )
        return {"build": 1, "": 3}


class Synthetic(RepositoryTest):
    def setUp(self):
        self.image = Image()
        patch = mock.patch.object(inventory, "build", self.image.build)
        patch.start()
        self.addCleanup(patch.stop)

    def create(self, output=None, revision=None, repository=None):
        output = output or self.directory()
        code = run(
            "inventory",
            revision or self.head,
            "--output",
            output,
            "--repo",
            repository or self.repo,
        )
        return code, output

    def check(self, output, *extra, repository=None):
        return run(
            "verify",
            output / "manifest.json",
            "--repo",
            repository or self.repo,
            *extra,
            source_only=False,
        )

    def record(self, output):
        return json.loads((output / "installed.json").read_bytes())

    def test_installed_is_separate_from_declared_and_includes_dependencies(self):
        code, output = self.create()
        self.assertEqual(code, 0)
        final, build = self.record(output)["images"]
        self.assertEqual((final["stage"], build["stage"]), ("", "build"))
        self.assertEqual((final["released"], build["released"]), (True, False))
        self.assertEqual(
            [(p["name"], p["requested"]) for p in final["packages"]],
            [("alpine-baselayout", False), ("libsrt", True), ("libstdc++", False)],
        )
        declared = json.loads((output / "manifest.json").read_bytes())
        names = [d["name"] for d in declared["dependencies"] if d["ecosystem"] == "apk"]
        self.assertEqual(names, ["libsrt"])
        self.assertIn("declared_apk_only", [g["code"] for g in declared["gaps"]])
        self.assertEqual(self.check(output), 0)
        self.assertEqual(self.check(output, "--no-rebuild"), 0)

    def test_without_inventory_is_incomplete(self):
        path = self.generate()[2]
        self.assertEqual(self.check(path.parent), 5)
        self.assertEqual(self.check(path.parent, "--source-only"), 0)

    def assert_refused(self):
        code, output = self.create()
        self.assertEqual((code, sorted(p.name for p in output.iterdir())), (2, []))

    def test_anything_not_accounted_for_is_refused(self):
        cases = {
            "file outside packages": [{"usr/local/bin/tool": b"x"}],
            "apk hook": [{"etc/apk/commit_hooks.d/h": b"#!/bin/sh\n"}],
            "package file replaced": [{"usr/lib/libsrt.so": b"other"}],
            "package file removed": [{"usr/lib/.wh.libsrt.so": b""}],
            "package directory emptied": [{"usr/lib/.wh..wh..opq": b""}],
            "database entry dropped": [
                {"lib/apk/db/installed": database({"libsrt": PACKAGES["libsrt"]})}
            ],
            "database removed": [{"lib/apk/db/.wh.installed": b""}],
            "path traversal": [{"../x": b""}],
            "link to an unpackaged file": [{"usr/bin/tool": Link("/tmp/tool")}],
        }
        for name, extra in cases.items():
            with self.subTest(name):
                self.image.extra = extra
                self.assert_refused()

    def test_declared_package_must_be_installed_with_its_version(self):
        for packages in (
            {"libstdc++": PACKAGES["libstdc++"]},
            {"libsrt": ("1.5.4-r0", PACKAGES["libsrt"][1])},
        ):
            with self.subTest(packages=list(packages)):
                self.image.packages = {
                    **packages,
                    "alpine-baselayout": PACKAGES["alpine-baselayout"],
                }
                self.assert_refused()

    def test_declared_in_one_stage_and_installed_only_in_another(self):
        # The fixture declares libsrt in the build stage.
        self.image.missing = ("build", "libsrt")
        self.assert_refused()

    def test_a_link_to_a_packaged_file_is_accepted(self):
        self.image.extra = [{"usr/bin/applet": Link("../lib/libsrt.so")}]
        self.assertEqual(self.create()[0], 0)

    def test_artifacts_go_with_the_inventory(self):
        artifacts, output = self.directory(), self.directory()
        (artifacts / "gateway.bin").write_bytes(b"binary")
        arguments = ("--output", output, "--artifacts", artifacts, "--repo", self.repo)
        self.assertEqual(run("inventory", self.head, *arguments), 0)
        self.assertEqual(self.check(output, "--artifacts", artifacts), 0)

    def test_image_of_another_commit_is_refused(self):
        self.image.label = "0" * 40
        self.assert_refused()

    def test_failure_keeps_the_earlier_inventory(self):
        output = self.create()[1]
        before = {p.name: p.read_bytes() for p in output.glob("*.json")}
        self.image.extra = [{"usr/bin/x": b"x"}]
        self.assertEqual(self.create(output)[0], 2)
        self.assertEqual(
            {p.name: p.read_bytes() for p in output.glob("*.json")}, before
        )

    def rewrite(self, output, change, checksum_too=True):
        document = self.record(output)
        change(document)
        data = manifest.canonical(document)
        (output / "installed.json").write_bytes(data)
        if checksum_too:
            line = f"{manifest.sha256(data)}  installed.json\n"
            (output / "installed.json.sha256").write_text(line)

    def test_incomplete_or_changed_inventory_does_not_verify(self):
        def drop_package(document):
            document["images"][0]["packages"].pop()

        def drop_image(document):
            document["images"].pop()

        def other_digest(document):
            document["images"][0]["digest"] = "sha256:" + "0" * 64

        for change in (drop_package, drop_image, other_digest):
            with self.subTest(change.__name__):
                output = self.create()[1]
                self.rewrite(output, change)
                self.assertEqual(self.check(output), 4)

    def test_every_missing_or_broken_part(self):
        def broken(action):
            output = self.create()[1]
            action(output)
            return self.check(output)

        archive = "images/gateway.final.oci.tar"
        other = self.create()[1]
        cases = {
            "no inventory": (5, lambda o: (o / "installed.json").unlink()),
            "no checksum": (2, lambda o: (o / "installed.json.sha256").unlink()),
            "wrong checksum": (
                4,
                lambda o: (o / "installed.json.sha256").write_text("x"),
            ),
            "not JSON": (3, lambda o: (o / "installed.json").write_text("{")),
            "other shape": (3, lambda o: (o / "installed.json").write_text("{}\n")),
            "archive missing": (2, lambda o: (o / archive).unlink()),
            "archive truncated": (2, lambda o: (o / archive).write_bytes(b"x")),
        }
        for name, (code, action) in cases.items():
            with self.subTest(name):
                self.assertEqual(broken(action), code)
        self.image.packages["extra"] = ("1-r0", {"usr/lib/extra": b"e"})
        swapped = self.create()[1]
        shutil.copy(swapped / archive, other / archive)
        del self.image.packages["extra"]
        self.assertEqual(self.check(other), 4)

    def test_inventory_of_another_commit(self):
        first = self.create()[1]
        repository, head = self.variant({"dvr/new.py": "x\n"})
        second = self.create(None, head, repository)[1]
        for name in ("installed.json", "installed.json.sha256"):
            shutil.copy(first / name, second / name)
        shutil.copytree(first / "images", second / "images", dirs_exist_ok=True)
        self.assertEqual(self.check(second, repository=repository), 2)

    def test_rebuild_is_the_proof_of_origin(self):
        output = self.create()[1]
        self.image.shadow = self.image.shadow.replace(b":20000:", b":20001:")
        self.assertEqual(self.check(output), 0)  # only the day number of adduser
        self.image.shadow = self.image.shadow.replace(b"root:!", b"root:x")
        self.assertEqual(self.check(output), 4)
        self.assertEqual(self.check(output, "--no-rebuild"), 0)

    def test_an_unlisted_product_dockerfile_blocks(self):
        for name in ("control_plane/Dockerfile", "control_plane/api.Dockerfile"):
            with self.subTest(name):
                repository, head = self.variant({name: f"FROM {PIN}\n"})
                document = self.generate(repository, head)[1]
                subjects = [(g["code"], g["subject"]) for g in document["gaps"]]
                self.assertIn(("unlisted_image_build", name), subjects)
                self.assertEqual(self.generate(repository, head, "--strict")[0], 5)


@unittest.skipUnless(os.environ.get("KLIPER_BUILDKIT_ORACLE") == "1", "needs Docker")
class RealBuilds(RepositoryTest):
    """Dockerfiles that the source parser cannot fully describe; the image decides."""

    def dockerfile(self, step: str) -> str:
        return (
            f"FROM {REAL} AS build\n"
            "COPY gateway.c /src/gateway.c\n"
            f"FROM {REAL}\n"
            "ARG GATEWAY_SOURCE_SHA=none\n"
            'LABEL io.kliper.source-sha="${GATEWAY_SOURCE_SHA}"\n'
            "RUN apk add --no-cache jansson=2.14-r4\n"
            f"{step}\n"
            "COPY --from=build /src/gateway.c /usr/local/bin/kliper-gateway\n"
        )

    def inventory(self, step: str):
        repository, head = self.variant({"gateway/Dockerfile": self.dockerfile(step)})
        output = self.directory()
        code = run("inventory", head, "--output", output, "--repo", repository)
        return code, repository, output

    def names(self, output):
        final = json.loads((output / "installed.json").read_bytes())["images"][0]
        return {p["name"] for p in final["packages"]}

    def test_an_install_the_sources_do_not_show_is_recorded(self):
        # BuildKit does not continue a line ending in two backslashes; the source parser does.
        step = "ENV T=apk\nLABEL a=b\\\\\nRUN $T add --no-cache tzdata"
        code, repository, output = self.inventory(step)
        self.assertEqual(code, 0)
        self.assertLessEqual({"jansson", "tzdata", "musl"}, self.names(output))
        declared = json.loads((output / "manifest.json").read_bytes())["dependencies"]
        self.assertNotIn("tzdata", [d["name"] for d in declared])
        path = output / "manifest.json"
        self.assertEqual(
            run("verify", path, "--repo", repository, source_only=False), 0
        )

    def test_what_no_package_accounts_for_is_refused(self):
        hook = (
            "RUN mkdir -p /etc/apk/commit_hooks.d && "
            "printf '#!/bin/sh\\n' >/etc/apk/commit_hooks.d/h"
        )
        cases = {
            "apk hook": hook,
            "file written by RUN": "RUN echo x >/etc/kliper-extra",
            "package file overwritten": "RUN echo x >/etc/profile",
            "package database removed": "RUN rm /lib/apk/db/installed",
            "declared but removed": "RUN apk add --no-cache zlib-dev && apk del zlib-dev",
            "link to a file of no package": "RUN ln -s /tmp/tool /usr/bin/tool",
        }
        for name, step in cases.items():
            with self.subTest(name):
                code, _, output = self.inventory(step)
                self.assertEqual((code, list(output.iterdir())), (2, []))

    def test_an_added_stage_is_refused(self):
        code, _, _ = self.inventory(f"FROM {REAL} AS extra\nFROM build")
        self.assertEqual(code, 2)
