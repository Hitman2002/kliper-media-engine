"""The lock grammar never accepts more, or records less, than the reference tools read.

pip's internals are used on purpose: they parse a requirements file without an index. The
supported releases are those of release/requirements-pip*.lock; CI runs this module under each.
"""

import itertools
import os
import tempfile
import unittest

from release import manifest

HASH = "b" * 64
H = f" --hash=sha256:{HASH}"
NAMES = ["\u212a", "a\u0131", "a", "A.b_c-d", "a-", "a.", "-a", "_a", "a b", ""]
EXTRAS = ["", "[x]", "[x,y]", "[]", "[,]", "[x,,y]", "[x,]", "[-x]", "[x-]"]
VERSIONS = (
    "1 1.0 v1.0 1!2.3 1.0a1 1.0.rc1 1.0-1 1.0.post2 1.0.dev3 1.0+local.1 26.1.0 "
    "not-a-version 1.* 1..0 1.0- +1 1.0+ 1_0 x "
    "1.0+\u0130 1.0+\u212a 1.0+\u017f 1.0+\u0131 \uff11 1.0rc\u0131"
).split()
TAILS = [
    H,
    " \\\n  " + H.strip(),
    "\t" + H.strip(),
    " ; os_name == 'posix'" + H,
    H + " ; os_name == 'posix'",
    H + "; os_name == 'posix'",
    " ; os_name == 'a\\'" + H,
    " ; os_name == 'a -b'" + H,
    H + " # note",
    H + " # note \\",
    "",
]
FILES = [
    f"# c \\\na==1{H}\n",
    "# c \\\na==1\n",
    f"  # c \\\n# d \\\na==1{H}\n",
    f"a==1{H} \\\n# c\nb==2{H}\n",
    f"a==1{H} \\\n\nb==2{H}\n",
    f"a==1 \\\n# c\n  {H.strip()}\n",
    f"a==1{H} # c \\\nb==2{H}\n",
    f"a==1 \\\n  {H.strip()} \\\n",
    f"# x\ra==1{H}\n",
    f"# x\u2028a==1{H}\n",
    f"# coding: utf-7\n# +AAo-a==1\nb==2{H}\n",
]


def pip_reads(text):
    """``{(name, version, hashes)}`` as pip sees the file; raises if pip rejects it."""
    from pip._internal.network.session import PipSession
    from pip._internal.req.constructors import install_req_from_line
    from pip._internal.req.req_file import parse_requirements

    handle, path = tempfile.mkstemp(suffix=".txt")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text.encode("utf-8"))
        found = {}
        for parsed in parse_requirements(path, session=PipSession()):
            requirement = install_req_from_line(parsed.requirement).req
            version = str(requirement.specifier).removeprefix("==")
            hashes = (parsed.options or {}).get("hashes", {}).get("sha256", [])
            found.setdefault((requirement.name.lower(), version), set()).update(hashes)
        return {(n, v, tuple(sorted(h))) for (n, v), h in found.items()}
    finally:
        os.unlink(path)


def tool_reads(text):
    records = manifest.read_pip_lock("x.lock", text.encode("utf-8"))
    return {
        (r["name"], r["version"], tuple(h.removeprefix("sha256:") for h in r["hashes"]))
        for r in records
    }


def normalized(entries):
    """Compare versions as written by either side: packaging may respell them."""
    from pip._vendor.packaging.version import Version

    return {(name, Version(version), hashes) for name, version, hashes in entries}


class PipReference(unittest.TestCase):
    def setUp(self):
        try:
            import pip  # noqa: F401
        except ImportError:
            self.skipTest("pip is not importable")

    def compare(self, texts, minimum):
        accepted, differences = 0, []
        for text in texts:
            try:
                ours = tool_reads(text)
            except manifest.Failure:
                continue  # refusing more than pip does is allowed
            accepted += 1
            try:
                if normalized(ours) != normalized(pip_reads(text)):
                    differences.append((text, "differs"))
            except Exception as error:  # noqa: BLE001 - any pip failure is a finding
                differences.append((text, type(error).__name__))
        self.assertEqual(differences[:10], [])
        self.assertGreaterEqual(accepted, minimum)

    def test_single_lines(self):
        texts = (
            f"{name}{extra}=={version}{TAILS[0]}\n"
            for name, extra, version in itertools.product(NAMES, EXTRAS, VERSIONS)
        )
        self.compare(texts, 2 * 3 * 11)

    def test_line_layouts(self):
        texts = [f"a==1{tail}\n" for tail in TAILS]
        texts += [f"a==1{a}\nb==2{b}\n" for a, b in itertools.product(TAILS, TAILS)]
        self.compare(texts, 20)

    def test_whole_files(self):
        self.compare(FILES, 3)


class PackagingReference(unittest.TestCase):
    def test_names_extras_and_versions(self):
        try:
            from packaging.requirements import Requirement
            from packaging.version import Version
        except ImportError:
            self.skipTest("install release/requirements-test.lock")
        for name, extra, version in itertools.product(NAMES, EXTRAS, VERSIONS):
            parsed = manifest.parse_requirement(f"{name}{extra}=={version}{H}")
            if parsed:
                Requirement(f"{name}{extra}=={version}")
                Version(version)
