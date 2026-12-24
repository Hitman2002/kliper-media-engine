"""validate: parser, schema and semantic rules; agreement with an independent validator."""

import copy
import json

from release import manifest
from release.tests.support import (
    PIN,
    RepositoryTest,
    assign,
    mutated,
    put,
    run,
)


def with_stale(value):
    """A coherent stale attestation whose changed_inputs is ``value``."""

    def change(document):
        document["attestations"][0].update(changed_inputs=value, stale=True)
        gap = {
            "code": "stale_attestation",
            "severity": "blocker",
            "subject": "gateway",
        }
        document["gaps"] = sorted(
            document["gaps"] + [gap], key=lambda g: (g["code"], g["subject"])
        )

    return change


class Golden(RepositoryTest):
    """A manifest with every optional field present."""

    def setUp(self):
        repository, head = self.variant({"release/VERSION": "1.0.0\n"})
        self.source = repository
        self.art = self.artifacts({"a.deb": b"1", "b": b""})
        code, self.document, path = self.generate(
            repository, head, "--artifacts", self.art
        )
        self.assertEqual(code, 0)
        self.data = path.read_bytes()

    def assert_invalid(self, data, also_verify=True):
        path = put(self.directory(), data)
        self.assertEqual(run("validate", path), 3)
        if also_verify:
            code = run("verify", path, "--repo", self.source, "--artifacts", self.art)
            self.assertEqual(code, 3)


class Parser(Golden):
    def test_bytes(self):
        data = self.data
        one = b'"schema_version": 1'
        cases = {
            "duplicate key": data.replace(one, one + b",\n  " + one),
            "float const": data.replace(one, b'"schema_version": 1.0'),
            "NaN": data.replace(one, b'"schema_version": NaN'),
            "BOM": b"\xef\xbb\xbf" + data,
            "invalid UTF-8": data.replace(b"kliper-media-engine", b"kliper-\xff"),
            "lone surrogate": data.replace(b"kliper-media-engine", b"\\ud800"),
            "no final LF": data[:-1],
            "CRLF": data.replace(b"\n", b"\r\n"),
            "compact form": json.dumps(self.document).encode() + b"\n",
            "trailing data": data + b"{}",
            "not an object": b"[]\n",
            "not JSON": b"not JSON",
        }
        for name, raw in cases.items():
            with self.subTest(name):
                self.assertNotEqual(raw, data)
                self.assert_invalid(raw)

    def test_unreadable_file_is_an_input_error(self):
        self.assertEqual(run("validate", self.root / "nope"), 2)


class Rules(Golden):
    def test_structure(self):
        head = self.document["source"]["commit"]
        artifact = {
            "name": "a",
            "size": -1,
            "sha256": "0" * 64,
            "provenance": "unattested",
        }
        cases = {
            "bool as int": assign("schema_version", value=True),
            "unknown top field": assign("extra", value=1),
            "unknown nested field": assign(
                "components", 0, "files", 0, "extra", value=1
            ),
            "null optional": assign("product", "version", value=None),
            "bad semver": assign("product", "version", value="01.0.0"),
            "semver trailing LF": assign("product", "version", value="1.2.3\n"),
            "sha trailing LF": assign("source", "commit", value=head + "\n"),
            "uppercase sha": assign("source", "commit", value=head.upper()),
            "file_count zero": assign("source", "file_count", value=0),
            "empty components": assign("components", value=[]),
            "empty files": assign("components", 0, "files", value=[]),
            "negative size": assign("artifacts", value=[artifact]),
            "attested artifact": assign("artifacts", 0, "provenance", value="signed"),
            "unknown gap code": assign("gaps", 0, "code", value="zzz"),
        }
        for key in self.document:
            cases["missing " + key] = lambda x, key=key: x.pop(key)
        for name, change in cases.items():
            with self.subTest(name):
                self.assert_invalid(mutated(self.document, change))

    def test_integer_bounds_keep_the_order(self):
        for field, key, low in (("images", "line", 1), ("artifacts", "size", 0)):
            for value, expected in (
                (low, 0),
                (2**53 - 1, 0),
                (2**53, 3),
                (10**40, 3),
                (low - 1, 3),
                (True, 3),
            ):
                with self.subTest(field=field, value=value):
                    change = assign(field, -1, key, value=value)
                    if field == "images" and value == low:
                        continue  # the last image would sort before its neighbours
                    path = put(self.directory(), mutated(self.document, change))
                    self.assertEqual(run("validate", path), expected)

    def test_paths_names_and_order(self):
        def traversal(x):
            component = x["components"][0]
            component["files"][0]["path"] = "../x"
            component["digest"] = manifest.sha256(
                manifest.canonical(component["files"])
            )

        def duplicated_path(x):
            clone = dict(x["components"][0], name=x["components"][0]["name"] + "2")
            x["components"].insert(1, clone)

        databases = ("databases", "postgresql", 0, "name")
        cases = {
            "traversal in files": traversal,
            "images.file": assign("images", 0, "file", value="../x"),
            "contracts.name": assign("contracts", 0, "name", value="/x"),
            "source_file": assign("dependencies", 0, "source_file", value="bad//path"),
            "sqlite name": assign(
                "databases", "sqlite", "definitions", 0, "name", value="/x"
            ),
            "migration traversal": assign(*databases, value="../x"),
            "migration with directory": assign(*databases, value="a/001.sql"),
            "migration without .sql": assign(*databases, value="001.txt"),
            "changed_inputs traversal": with_stale(["../x"]),
            "changed_inputs duplicate": with_stale(["gateway/gateway.c"] * 2),
            "changed_inputs unsorted": with_stale(
                ["gateway/gateway.c", "gateway/Dockerfile"]
            ),
            "attestation name": assign("attestations", 0, "name", value="a/b"),
            "artifact name dots": assign("artifacts", 0, "name", value=".."),
            "artifact name slash": assign("artifacts", 0, "name", value="a/b"),
            "npm locator": assign("dependencies", 1, "locator", value="../x"),
            "pinned contradicts": assign("images", 0, "pinned", value=False),
            "gap subject": assign("gaps", 0, "subject", value="../x"),
            "gap severity": assign("gaps", 0, "severity", value="blocker"),
            "control character": assign(
                "images", 0, "reference", value=PIN.replace("alpine", "al\tpine")
            ),
            "stale without input": assign("attestations", 0, "stale", value=True),
            "unsorted components": lambda x: x["components"].reverse(),
            "duplicate path": duplicated_path,
            "component digest": assign("components", 0, "digest", value="0" * 64),
            "duplicate dependency": lambda x: x["dependencies"].insert(
                0, x["dependencies"][0]
            ),
            "file_count wrong": assign("source", "file_count", value=1),
        }
        for name, change in cases.items():
            with self.subTest(name):
                self.assert_invalid(mutated(self.document, change))


class Dialect(Golden):
    def test_unsupported_schema_constructs(self):
        cases = {
            "unknown keyword": {"type": "object", "format": "x"},
            "remote ref": {"$ref": "http://x"},
            "open object": {"additionalProperties": True},
            "unanchored pattern": {"pattern": "^a$"},
            "unbounded integer": {"type": "integer", "minimum": 0},
        }
        for name, schema in cases.items():
            with self.subTest(name):
                with self.assertRaises(manifest.Failure) as caught:
                    manifest.check_dialect(schema)
                self.assertEqual(caught.exception.code, 2)


HOSTILE = [
    *[None, True, False, 0, 1, -1, 2**53 - 1, 2**53, "", "x", ".", "..", "../x", "/x"],
    *["a/", "a//b", "a/./b", ".git/x", "...", "a\\b", "a\nb", "a\n", "\u007f", "č ž"],
    *["001.sql", "a/001.sql", "1.2.3", "1.2.3\n", "f" * 64, "f" * 64 + "\n"],
    *["f" * 40, "F" * 40, [], {}, ["a", "a"], ["b", "a"], ["../x"], [1]],
]


def walk(node, path=()):
    """Every field, sampling the first two and the last item of each list."""
    yield path, node
    if type(node) is dict:
        items = node.items()
    elif type(node) is list and node:
        items = list(enumerate(node))[:2] + [(-1, node[-1])]
    else:
        return
    for key, value in items:
        yield from walk(value, path + (key,))


class Agreement(Golden):
    def test_schema_and_structural_validator_agree(self):
        try:
            from jsonschema import Draft202012Validator
        except ImportError:
            self.skipTest("install release/requirements-test.lock")
        schema = manifest.load_schema()
        Draft202012Validator.check_schema(schema)
        reference = Draft202012Validator(schema)
        base = copy.deepcopy(self.document)
        with_stale(["gateway/gateway.c"])(base)

        def changed(path, change):
            document = copy.deepcopy(base)
            node = document
            for key in path[:-1]:
                node = node[key]
            change(node, path[-1] if path else None, document)
            return document

        documents = []
        for path, node in walk(base):
            if path:
                for hostile in HOSTILE:
                    documents.append(
                        changed(path, lambda n, k, _, h=hostile: n.__setitem__(k, h))
                    )
                documents.append(changed(path, lambda n, k, _: n.__delitem__(k)))
            if type(node) is dict:
                documents.append(
                    changed(
                        path,
                        lambda n, k, d: (d if k is None else n[k]).update(zz=1),
                    )
                )
        self.assertGreater(len(documents), 5000)
        disagreements = []
        for document in documents:
            try:
                manifest.check_structure(document, schema, schema["$defs"])
                accepted = True
            except manifest.Failure:
                accepted = False
            if accepted != reference.is_valid(document):
                disagreements.append(document)
        self.assertEqual(len(disagreements), 0)
