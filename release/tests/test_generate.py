"""Generation: determinism, provenance, completeness and refusal of unreadable sources."""

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from release import manifest
from release.tests.support import (
    ATTESTATION,
    GATEWAY_INPUTS,
    HASH,
    NPM_LOCK,
    PIN,
    RUNTIME_LOCK,
    RepositoryTest,
    attestation_file,
    blockers,
    commit,
    fixture,
    git,
    run,
)

PROJECT = Path(manifest.__file__).resolve().parent.parent
TOOL = Path(manifest.__file__).resolve()


class Determinism(RepositoryTest):
    def test_golden_instance(self):
        code, document, path = self.generate(None, None, "--strict")
        self.assertEqual(code, 0)
        self.assertEqual(run("validate", path), 0)
        self.assertEqual(run("verify", path, "--repo", self.repo), 0)
        self.assertEqual(blockers(document), [])
        listed = git(self.repo, "ls-tree", "-r", "--name-only", self.head).split("\n")
        self.assertEqual(document["source"]["file_count"], len(listed))
        self.assertNotIn("version", document["product"])

    def test_rebuilt_fixture_gives_same_commit_and_bytes(self):
        again = self.directory() / "again"
        _, head = fixture(again)
        self.assertEqual(head, self.head)
        first = self.generate()[2].read_bytes()
        self.assertEqual(self.generate(again, head)[2].read_bytes(), first)

    def test_other_clone_path_time_zone_and_locale(self):
        clone = self.directory() / "other place" / "clone"
        subprocess.run(["git", "clone", "-q", str(self.repo), str(clone)], check=True)
        first = self.generate()[2]
        output = self.directory()
        environment = dict(
            os.environ,
            TZ="Pacific/Kiritimati",
            LANG="sr_RS.UTF-8",
            LC_ALL="C.UTF-8",
            HOME=str(self.root),
        )
        command = [sys.executable, "-I", str(TOOL), "generate", self.head]
        command += ["--output", str(output), "--repo", str(clone)]
        self.assertEqual(subprocess.run(command, env=environment).returncode, 0)
        self.assertEqual((output / "manifest.json").read_bytes(), first.read_bytes())
        self.assertEqual(
            (output / "manifest.json.sha256").read_bytes(),
            first.with_name("manifest.json.sha256").read_bytes(),
        )

    def test_working_tree_index_and_replace_refs_are_ignored(self):
        repository, head = self.variant({"release/VERSION": "1.0.0-rc.2\n"})
        before = self.generate(repository, head)[2].read_bytes()
        (repository / "gateway/gateway.c").write_text("dirty\n")
        (repository / "new.txt").write_text("x\n")
        (repository / "release/VERSION").write_text("9.0.0\n")
        git(repository, "add", "release/VERSION")
        git(repository, "replace", "-f", head, self.head)
        self.assertEqual(self.generate(repository, head)[2].read_bytes(), before)

    def test_version_comes_only_from_the_target_commit(self):
        repository, head = self.variant({"release/VERSION": "0.1.0-rc.1\n"})
        document = self.generate(repository, head)[1]
        self.assertEqual(document["product"]["version"], "0.1.0-rc.1")
        owner = [
            c["name"]
            for c in document["components"]
            if c["files"][0]["path"] == "release/VERSION"
        ]
        self.assertEqual(owner, ["release-tool"])

    def test_bad_version_file(self):
        for body in ("0.1.0\nextra\n", "v1\n", "01.0.0\n", "1.0.0", "1.0.0-rc.0\n"):
            with self.subTest(body=body):
                repository, head = self.variant({"release/VERSION": body})
                self.assertEqual(self.generate(repository, head)[0], 2)

    def test_space_and_non_ascii_path(self):
        repository, head = self.variant({"dvr/ime sa razmakom č.py": "x\n"})
        self.assertEqual(self.generate(repository, head, "--strict")[0], 0)


class Refusals(RepositoryTest):
    def assert_refused(self, files, *extra):
        repository, head = self.variant(files)
        code, document, _ = self.generate(repository, head, *extra)
        self.assertEqual((code, document), (2, None))

    def test_command_line_commit(self):
        tree = git(self.repo, "rev-parse", self.head + "^{tree}")
        for revision in (self.head[:12], "HEAD", "0" * 40, tree):
            with self.subTest(revision=revision):
                self.assertEqual(self.generate(None, revision)[0], 2)
        self.assertEqual(run("bogus"), 2)
        self.assertEqual(run("generate", self.head), 2)

    def test_shallow_clone_without_the_attested_commit(self):
        shallow = self.directory() / "shallow"
        source = "file://" + str(self.repo)
        command = ["git", "clone", "-q", "--depth", "1", source, str(shallow)]
        subprocess.run(command, check=True)
        self.assertEqual(self.generate(shallow, self.head)[0], 2)

    def test_attested_reference_must_be_a_commit(self):
        git(self.repo, "tag", "-f", "-a", "-m", "t", "annotated", self.base)
        objects = {
            "tree": git(self.repo, "rev-parse", self.base + "^{tree}"),
            "blob": git(self.repo, "rev-parse", self.base + ":dvr/catalog.py"),
            "annotated tag": git(self.repo, "rev-parse", "annotated"),
            "absent": "0" * 40,
        }
        for kind, object_id in objects.items():
            for extra in ((), ("--strict",)):
                with self.subTest(kind=kind, extra=extra):
                    self.assert_refused(
                        {ATTESTATION: attestation_file(object_id)}, *extra
                    )

    def test_unreadable_sources(self):
        def npm(entry):
            return {
                NPM_LOCK: json.dumps(
                    {"lockfileVersion": 3, "packages": {"node_modules/a": entry}}
                )
            }

        duplicate = (
            '{"decision":"NO-GO","decision":"GO","signoff":"o",'
            '"candidate":{"accepted_source_sha":"%s"}}' % self.base
        )
        cases = {
            "npm without packages": {NPM_LOCK: '{"lockfileVersion":3}'},
            "npm packages not object": {
                NPM_LOCK: '{"lockfileVersion":3,"packages":[]}'
            },
            "npm entry not object": npm(1),
            "npm integrity short": npm({"integrity": "sha512-x"}),
            "npm integrity type": npm({"integrity": 5}),
            "npm version type": npm({"version": 5}),
            "npm lockfile version text": {
                NPM_LOCK: '{"lockfileVersion":"3","packages":{}}'
            },
            "npm not JSON": {NPM_LOCK: "{"},
            "attestation not JSON": {ATTESTATION: "{"},
            "attestation array": {ATTESTATION: "[]"},
            "attestation without candidate": {ATTESTATION: "{}"},
            "attestation signoff false": {
                ATTESTATION: attestation_file(self.base, signoff=False)
            },
            "attestation signoff empty": {
                ATTESTATION: attestation_file(self.base, signoff="")
            },
            "attestation decision number": {
                ATTESTATION: attestation_file(self.base, decision=1)
            },
            "attestation duplicate key": {ATTESTATION: duplicate},
            "lock not UTF-8": {RUNTIME_LOCK: b"\xff\n"},
            "migration directory": {"control_plane/migrations/x.sql/y": "1\n"},
            "newline in path": {"dvr/a\nb.py": "x\n"},
        }
        for name, files in cases.items():
            with self.subTest(name):
                self.assert_refused(files, "--strict")

    def test_symlink_and_submodule(self):
        repository = self.directory() / "r"
        shutil.copytree(self.repo, repository)
        os.symlink("app.py", repository / "control_plane/link")
        self.assertEqual(self.generate(repository, commit(repository, {}))[0], 2)
        entry = f"160000,{self.base},sub"
        git(repository, "update-index", "--add", "--cacheinfo", entry)
        git(repository, "commit", "-qm", "s")
        head = git(repository, "rev-parse", "HEAD")
        self.assertEqual(self.generate(repository, head)[0], 2)


class PipLock(RepositoryTest):
    """Every line is exact or nothing is generated, with and without --strict."""

    MARKER = "python_version >= '3.12'"

    def codes(self, line):
        repository, head = self.variant({RUNTIME_LOCK: line + "\n"})
        results = []
        for extra in ((), ("--strict",)):
            code, document, path = self.generate(repository, head, *extra)
            results.append((code, path.exists()))
        return results

    def test_rejected_lines(self):
        good = f"p==1 --hash=sha256:{HASH}"
        marker = self.MARKER
        cases = {
            "not hex": "p==1 --hash=sha256:xyz",
            "63 digits": "p==1 --hash=sha256:" + HASH[1:],
            "65 digits": "p==1 --hash=sha256:" + HASH + "b",
            "uppercase": "p==1 --hash=sha256:" + "B" * 64,
            "other algorithm": "p==1 --hash=sha1:" + "b" * 40,
            "empty hash": "p==1 --hash=sha256:",
            "no hash": "p==1",
            "hash only in a comment": f"p==1 # --hash=sha256:{HASH}",
            "trailing token": good + " junk",
            "second hash bad": good + " --hash=sha256:xyz",
            "no version": f"p --hash=sha256:{HASH}",
            "glued hash": f"p==1--hash=sha256:{HASH}",
            "editable": "-e git+x",
            "bad hash after marker": good + f" ; {marker} --hash=sha256:xyz",
            "good hash after marker": good + f" ; {marker} --hash=sha256:{HASH}",
            "empty marker": good + " ;",
            "token after marker": good + f" ; {marker} junk",
            "empty marker before hash": f"p==1 ; --hash=sha256:{HASH}",
            "token in marker before hash": f"p==1 ; {marker} junk --hash=sha256:{HASH}",
            "two markers": f"p==1 ; {marker} --hash=sha256:{HASH} ; {marker}",
            "unknown variable": good + " ; python >= '3'",
            "unterminated string": good + " ; python_version >= '3",
            "unbalanced": good + f" ; ({marker}",
            "dangling and": good + f" ; {marker} and",
        }
        for name, line in cases.items():
            with self.subTest(name):
                self.assertEqual(self.codes(line), [(2, False), (2, False)])

    def test_accepted_lines(self):
        marker = self.MARKER
        cases = {
            "one hash": f"p==1 --hash=sha256:{HASH}",
            "two continued": f"p==1 \\\n --hash=sha256:{HASH} \\\n"
            f" --hash=sha256:{'c' * 64}",
            "marker after": f"p==1 --hash=sha256:{HASH} ; {marker}",
            "marker before": f"p==1 ; {marker} \\\n --hash=sha256:{HASH}",
            "comments": f"# head\n\np==1 --hash=sha256:{HASH}  # via x",
            "same pin twice": f"p==1 ; sys_platform == 'linux' --hash=sha256:{HASH}\n"
            f"p==1 ; sys_platform == 'win32' --hash=sha256:{'c' * 64}",
        }
        for name, line in cases.items():
            with self.subTest(name):
                self.assertEqual(self.codes(line), [(0, True), (0, True)])

    def test_markers_never_exceed_the_reference_parser(self):
        try:
            from pip._vendor.packaging.markers import InvalidMarker, Marker
        except ImportError:
            self.skipTest("pip is not importable")
        legitimate = [
            self.MARKER,
            'python_version >= "3.8" and sys_platform == "linux"',
            "(os_name == 'posix' or extra == 'x') and platform_machine != 'arm64'",
            "'linux' in sys_platform",
            "platform_system not in 'Windows Darwin'",
            "python_full_version ~= '3.12.0'",
        ]
        for text in legitimate:
            with self.subTest(text=text):
                Marker(text)
                self.assertTrue(manifest.is_marker(text))
        atoms = ["python_version", ">=", "'3'", "and", "or", "(", ")", "in", "not", "x"]
        texts = [""]
        for _ in range(4):
            texts = [f"{t} {a}".strip() for t in texts for a in atoms]
            for text in texts:
                if manifest.is_marker(text):
                    try:
                        Marker(text)
                    except InvalidMarker:
                        self.fail("accepted an invalid marker: " + text)


class Completeness(RepositoryTest):
    def gaps_of(self, files, code=5):
        repository, head = self.variant(files)
        result, document, _ = self.generate(repository, head, "--strict")
        self.assertEqual(result, code)
        return document

    def test_each_blocker(self):
        cases = {
            "unclassified_file": {"mystery.bin": "?\n"},
            "unpinned_product_image": {"gateway/Dockerfile": "FROM alpine:3.20.3\n"},
            "missing_lock": {RUNTIME_LOCK: None},
            "unlisted_lock": {"dvr/requirements.lock": "a==1\n"},
            "missing_contract": {"docs/openapi.json": None},
        }
        for code, files in cases.items():
            with self.subTest(code):
                self.assertIn(code, blockers(self.gaps_of(files)))

    def test_variable_image_is_unpinned(self):
        document = self.gaps_of({"gateway/Dockerfile": "FROM ${BASE}\n"})
        self.assertFalse(document["images"][0]["pinned"])

    def test_blocker_without_strict_succeeds(self):
        repository, head = self.variant({"mystery.bin": "?\n"})
        self.assertEqual(self.generate(repository, head)[0], 0)

    def test_attestation_inputs(self):
        document = self.gaps_of({"gateway/tests/test_a.py": "t = 2\n"}, 0)
        self.assertFalse(document["attestations"][0]["stale"])
        for path in GATEWAY_INPUTS:
            with self.subTest(path):
                body = (self.repo / path).read_text() + "\n"
                if path.endswith("Dockerfile"):
                    body = f"FROM {PIN}\n# changed\n"
                document = self.gaps_of({path: body})
                self.assertEqual(document["attestations"][0]["changed_inputs"], [path])
                self.assertEqual(blockers(document), ["stale_attestation"])
        removed = self.gaps_of({"gateway/queue_lock.h": None})
        self.assertEqual(
            removed["attestations"][0]["changed_inputs"], ["gateway/queue_lock.h"]
        )

    def test_attestation_mode_change(self):
        repository = self.directory() / "r"
        shutil.copytree(self.repo, repository)
        (repository / "gateway/gateway.c").chmod(0o755)
        document = self.generate(repository, commit(repository, {}))[1]
        self.assertTrue(document["attestations"][0]["stale"])

    def test_approval_is_separate_from_staleness(self):
        files = {
            ATTESTATION: attestation_file(self.base, decision="NO-GO", signoff=None)
        }
        document = self.gaps_of(files)
        self.assertEqual(blockers(document), ["attestation_not_approved"])
        self.assertFalse(document["attestations"][0]["stale"])
        absent = self.gaps_of({ATTESTATION: None})
        self.assertEqual(blockers(absent), ["attestation_not_approved"])

    def test_migrations_match_the_database_module(self):
        prefix = "control_plane/migrations/"
        files = {
            prefix + "old/999.sql": "select 9;\n",
            prefix + "old/001_a.sql": "select 2;\n",
            prefix + ".hidden.sql": "select 3;\n",
            prefix + "002_b.SQL": "x\n",
            prefix + "note.txt": "x\n",
        }
        repository, head = self.variant(files)
        document = self.generate(repository, head)[1]
        names = [m["name"] for m in document["databases"]["postgresql"]]
        globbed = sorted(p.name for p in (repository / prefix).glob("*.sql"))
        self.assertEqual(names, globbed)
        paths = [f["path"] for c in document["components"] for f in c["files"]]
        self.assertEqual(sum(p.startswith(prefix + "old/") for p in paths), 2)


@unittest.skipUnless((PROJECT / ".git").exists(), "not a repository checkout")
class RealTree(unittest.TestCase):
    """A1 and A3 on the checkout that holds the tool. Blockers are reported, not judged."""

    def test_inventory_of_head(self):
        if git(PROJECT, "rev-parse", "--is-shallow-repository") == "true":
            self.skipTest("full history is required")
        head = git(PROJECT, "rev-parse", "HEAD")
        with tempfile.TemporaryDirectory() as output:
            started = time.monotonic()
            code = run("generate", head, "--output", output, "--repo", PROJECT)
            elapsed = time.monotonic() - started
            self.assertEqual(code, 0)
            document = json.loads((Path(output) / "manifest.json").read_bytes())
        self.assertLess(elapsed, 60)
        listing = git(PROJECT, "ls-tree", "-r", "-z", "--name-only", head)
        paths = [f["path"] for c in document["components"] for f in c["files"]]
        self.assertEqual(sorted(paths), sorted(filter(None, listing.split("\0"))))

        source = git(PROJECT, "show", head + ":control_plane/database.py")
        function = next(
            node
            for node in ast.parse(source).body
            if getattr(node, "name", "") == "migration_files"
        )
        with tempfile.TemporaryDirectory() as directory:
            for item in document["databases"]["postgresql"]:
                blob = subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(PROJECT),
                        "cat-file",
                        "blob",
                        f"{head}:control_plane/migrations/{item['name']}",
                    ]
                )
                (Path(directory) / item["name"]).write_bytes(blob)
            scope = {"MIGRATIONS": Path(directory), "sha256": hashlib.sha256}
            module = ast.Module(body=[function], type_ignores=[])
            exec(compile(module, "database.py", "exec"), scope)  # noqa: S102
            expected = {k: v[1] for k, v in scope["migration_files"]().items()}
        actual = {m["name"]: m["sha256"] for m in document["databases"]["postgresql"]}
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
