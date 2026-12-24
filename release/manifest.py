"""Release manifest: a deterministic inventory of one Git commit (RE-1.1).

The manifest is a function of the target commit, the three generator files (this module,
``components.json`` and the schema) and, optionally, a directory of artifacts. Sources are read
from Git objects only; the working tree, the index and replace refs are never consulted.

It records what would ship and what blocks shipping. It does not build, sign or approve anything.
Contract and exit codes: docs/release/manifest.md.
"""

import argparse
import base64
import binascii
import contextlib
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import typing
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULES_FILE = HERE / "components.json"
SCHEMA_FILE = HERE / "schema" / "manifest-v1.schema.json"

EXIT_OK, EXIT_INPUT, EXIT_INVALID, EXIT_MISMATCH, EXIT_BLOCKED, EXIT_INTERNAL = (
    0,
    2,
    3,
    4,
    5,
    70,
)

MANIFEST_NAME = "manifest.json"
SIDECAR_NAME = "manifest.json.sha256"
MAX_BYTES = 16 * 1024 * 1024
MAX_INTEGER = 2**53 - 1
END = r"(?![\s\S])"  # true end of string; "$" would also match before a final LF

WARNING_CODES = frozenset(
    {
        "apt_closure_not_defined",
        "declared_apk_only",
        "hashless_dependency",
        "missing_license",
        "undeclared_module_dependencies",
        "unpinned_nonproduct_image",
        "unversioned_sqlite",
    }
)
FIXED_SUBJECTS = {
    "apt_closure_not_defined": {"product"},
    "declared_apk_only": {"product"},
    "missing_license": {"product"},
    "undeclared_module_dependencies": {"dvr", "proxy"},
    "unversioned_sqlite": {"dvr"},
}
KEYWORDS = frozenset(
    "$schema $defs $ref title type required properties additionalProperties items minItems "
    "uniqueItems enum const pattern minimum maximum minLength maxLength".split()
)
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int}
SRI_BYTES = {"sha1": 20, "sha256": 32, "sha384": 48, "sha512": 64}


class Failure(Exception):
    """A refusal with its exit code."""

    def __init__(self, code: int, reason: str):
        super().__init__(f"{code}:{reason}")
        self.code, self.reason = code, reason


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(document) -> bytes:
    """The only accepted serialization of a manifest and of a component file list."""
    text = json.dumps(
        document,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        separators=(",", ": "),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def sidecar(data: bytes) -> bytes:
    return f"{sha256(data)}  {MANIFEST_NAME}\n".encode("ascii")


def parse_json(data: bytes, code: int = EXIT_INVALID):
    """Strict JSON: UTF-8 without BOM, unique keys, integers only and within 53 bits."""

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise Failure(code, "duplicate_key")
        return result

    def refuse(_):
        raise Failure(code, "non_integer_number")

    def integer(text):
        if len(text) > 17 or abs(int(text)) > MAX_INTEGER:
            raise Failure(code, "integer_range")
        return int(text)

    if len(data) > MAX_BYTES:
        raise Failure(code, "too_large")
    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=pairs,
            parse_float=refuse,
            parse_constant=refuse,
            parse_int=integer,
        )
    except (ValueError, RecursionError):
        raise Failure(code, "not_json") from None


# ---------------------------------------------------------------------------------------------
# Schema (a closed subset of JSON Schema Draft 2020-12) and semantic rules
# ---------------------------------------------------------------------------------------------


def check_dialect(node) -> None:
    """Refuse any schema construct this validator would silently ignore."""
    unknown = set(node) - KEYWORDS
    if unknown:
        raise Failure(EXIT_INPUT, "unknown_schema_keyword:" + ",".join(sorted(unknown)))
    if node.get("additionalProperties", False) is not False:
        raise Failure(EXIT_INPUT, "open_object")
    if "$ref" in node and not node["$ref"].startswith("#/$defs/"):
        raise Failure(EXIT_INPUT, "remote_ref")
    pattern = node.get("pattern")
    if pattern is not None and not (pattern.startswith("^") and pattern.endswith(END)):
        raise Failure(EXIT_INPUT, "unanchored_pattern")
    if node.get("type") == "integer" and not {"minimum", "maximum"} <= set(node):
        raise Failure(EXIT_INPUT, "unbounded_integer")
    for key in ("properties", "$defs"):
        for child in node.get(key, {}).values():
            check_dialect(child)
    if "items" in node:
        check_dialect(node["items"])


def load_schema() -> dict:
    schema = parse_json(_read(SCHEMA_FILE), EXIT_INPUT)
    check_dialect(schema)
    return schema


def check_structure(value, node: dict, definitions: dict, at: str = "$") -> None:
    if "$ref" in node:
        check_structure(
            value, definitions[node["$ref"][len("#/$defs/") :]], definitions, at
        )
        return

    def refuse(rule):
        raise Failure(EXIT_INVALID, f"{rule}@{at}")

    # type() on purpose: bool must not pass as integer.
    if "type" in node and type(value) is not TYPES[node["type"]]:
        refuse("type")
    if "const" in node and (
        type(value) is not type(node["const"]) or value != node["const"]
    ):
        refuse("const")
    if "enum" in node and not any(
        type(value) is type(e) and value == e for e in node["enum"]
    ):
        refuse("enum")
    if type(value) is str:
        if (
            not node.get("minLength", 0)
            <= len(value)
            <= node.get("maxLength", MAX_BYTES)
        ):
            refuse("length")
        if "pattern" in node and not re.search(node["pattern"], value):
            refuse("pattern")
    if type(value) is int and not node.get("minimum", value) <= value <= node.get(
        "maximum", value
    ):
        refuse("range")
    if type(value) is list:
        if len(value) < node.get("minItems", 0):
            refuse("minItems")
        if node.get("uniqueItems"):
            if len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
                refuse("uniqueItems")
        for index, item in enumerate(value):
            check_structure(item, node["items"], definitions, f"{at}[{index}]")
    if type(value) is dict:
        properties = node.get("properties", {})
        if set(node.get("required", [])) - set(value):
            refuse("missing_field")
        if set(value) - set(properties):
            refuse("unknown_field")
        for key, item in value.items():
            check_structure(item, properties[key], definitions, f"{at}.{key}")


def is_relative_path(path: str) -> bool:
    return (
        "\\" not in path
        and not any(ord(c) < 32 or ord(c) == 127 for c in path)
        and all(part not in ("", ".", "..") for part in path.split("/"))
    )


def is_base_name(name: str) -> bool:
    return is_relative_path(name) and "/" not in name


def is_gap_subject(code: str, subject: str) -> bool:
    if code in FIXED_SUBJECTS:
        return subject in FIXED_SUBJECTS[code]
    if code in (
        "unclassified_file",
        "unlisted_image_build",
        "missing_lock",
        "unlisted_lock",
        "missing_contract",
    ):
        return is_relative_path(subject)
    if code in ("unpinned_product_image", "unpinned_nonproduct_image"):
        path, _, line = subject.rpartition(":")
        return is_relative_path(path) and bool(re.search(r"^[1-9][0-9]*" + END, line))
    if code == "hashless_dependency":
        path, _, name = subject.partition(":")
        return is_relative_path(path) and bool(name)
    return is_base_name(subject)  # name of an attestation


def _dependency_key(item: dict):
    return (
        item["ecosystem"],
        item["source_file"],
        item["name"],
        item.get("version", ""),
        item["locator"],
    )


def check_semantics(manifest: dict) -> None:
    """Rules the schema cannot express. They only narrow what the schema accepts."""

    def refuse(rule):
        raise Failure(EXIT_INVALID, rule)

    def ordered(items, key, label):
        keys = [key(item) for item in items]
        if keys != sorted(keys):
            refuse("unsorted:" + label)
        if len(keys) != len(set(keys)):
            refuse("duplicate:" + label)

    def name(item):
        return item["name"]

    components = manifest["components"]
    databases = manifest["databases"]
    attestations = manifest["attestations"]

    ordered(components, name, "components")
    paths = []
    for component in components:
        ordered(component["files"], lambda f: f["path"], "files")
        if sha256(canonical(component["files"])) != component["digest"]:
            refuse("component_digest")
        paths += [f["path"] for f in component["files"]]
    if len(paths) != len(set(paths)):
        refuse("duplicate:path")
    if len(paths) != manifest["source"]["file_count"]:
        refuse("file_count")

    ordered(
        manifest["images"], lambda i: (i["file"], i["line"], i["reference"]), "images"
    )
    ordered(manifest["dependencies"], _dependency_key, "dependencies")
    ordered(databases["postgresql"], name, "postgresql")
    ordered(databases["sqlite"]["definitions"], name, "sqlite")
    ordered(manifest["contracts"], name, "contracts")
    ordered(attestations, name, "attestations")
    ordered(manifest["artifacts"], name, "artifacts")
    ordered(manifest["gaps"], lambda g: (g["code"], g["subject"]), "gaps")
    for dependency in manifest["dependencies"]:
        ordered(dependency["hashes"], str, "hashes")
    for attestation in attestations:
        ordered(attestation["changed_inputs"], str, "changed_inputs")

    relative = (
        paths
        + [i["file"] for i in manifest["images"]]
        + [d["source_file"] for d in manifest["dependencies"]]
        + [
            x["name"]
            for x in manifest["contracts"] + databases["sqlite"]["definitions"]
        ]
        + [p for a in attestations for p in a["changed_inputs"]]
    )
    if not all(map(is_relative_path, relative)):
        refuse("path")
    for item in manifest["artifacts"] + databases["postgresql"] + attestations:
        if not is_base_name(item["name"]):
            refuse("basename")
    if any(not x["name"].endswith(".sql") for x in databases["postgresql"]):
        refuse("migration_name")

    for image in manifest["images"]:
        pinned = bool(re.search(r"@sha256:[0-9a-f]{64}" + END, image["reference"]))
        if image["pinned"] != pinned:
            refuse("pinned_incoherent")
    for dependency in manifest["dependencies"]:
        locator = dependency["locator"]
        if dependency["ecosystem"] == "pypi":
            valid = locator == ""
        elif dependency["ecosystem"] == "npm":
            valid = is_relative_path(locator)
        elif dependency["ecosystem"] == "source":
            valid = bool(re.search(r"^https://[A-Za-z0-9._/-]+" + END, locator))
            if [h.split(":")[0] for h in dependency["hashes"]] != [
                "git-commit",
                "git-tree",
                "sha256-files",
            ]:
                refuse("source_hashes")
        else:
            valid = bool(re.search(r"^stage-line-[1-9][0-9]*" + END, locator))
        if not valid:
            refuse("locator")

    for gap in manifest["gaps"]:
        if not is_gap_subject(gap["code"], gap["subject"]):
            refuse("gap_subject")
        if gap["severity"] != (
            "warning" if gap["code"] in WARNING_CODES else "blocker"
        ):
            refuse("gap_severity")
    gaps = {(g["code"], g["subject"]) for g in manifest["gaps"]}
    for attestation in attestations:
        subject, stale = attestation["name"], attestation["stale"]
        if stale != bool(attestation["changed_inputs"]):
            refuse("stale_incoherent")
        if stale != (("stale_attestation", subject) in gaps):
            refuse("stale_gap_incoherent")
        unapproved = attestation["decision"] != "GO" or not attestation["signed_off"]
        if unapproved != (("attestation_not_approved", subject) in gaps):
            refuse("approval_gap_incoherent")


def validate(data: bytes) -> dict:
    """Structural and semantic validation of manifest bytes. Does not use Git."""
    manifest = parse_json(data)
    schema = load_schema()
    check_structure(manifest, schema, schema["$defs"])
    try:
        again = canonical(manifest)
    except UnicodeEncodeError:
        raise Failure(EXIT_INVALID, "surrogate") from None
    if again != data:
        raise Failure(EXIT_INVALID, "not_canonical")
    check_semantics(manifest)
    return manifest


# ---------------------------------------------------------------------------------------------
# Git objects
# ---------------------------------------------------------------------------------------------


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        raise Failure(EXIT_INPUT, f"unreadable:{path.name}") from None


def git(repository: Path, *arguments: str, stdin: bytes | None = None) -> bytes:
    """Run Git with user configuration, GIT_* variables and replace refs out of the picture."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update(
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        LC_ALL="C",
    )
    try:
        done = subprocess.run(
            ["git", "-C", str(repository), *arguments],
            input=stdin,
            capture_output=True,
            env=environment,
            check=False,
        )
    except OSError:
        raise Failure(EXIT_INPUT, "git_unavailable") from None
    if done.returncode:
        raise Failure(EXIT_INPUT, "git:" + arguments[0])
    return done.stdout


def commit_tree(repository: Path, commit: str) -> dict[str, tuple[str, str]]:
    """``{path: (mode, object id)}`` of a commit. Anything but a commit object is refused."""
    if git(repository, "cat-file", "-t", commit).strip() != b"commit":
        raise Failure(EXIT_INPUT, "not_a_commit")
    entries = {}
    listing = git(repository, "ls-tree", "-r", "-z", "--full-tree", commit)
    for record in filter(None, listing.split(b"\0")):
        meta, raw = record.split(b"\t", 1)
        mode, kind, object_id = meta.decode("ascii").split()
        try:
            path = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Failure(EXIT_INPUT, "path_not_utf8") from None
        if mode not in ("100644", "100755") or kind != "blob":
            raise Failure(EXIT_INPUT, "unsupported_entry:" + mode)
        if not is_relative_path(path):
            raise Failure(EXIT_INPUT, "invalid_path")
        entries[path] = (mode, object_id)
    return entries


def read_blobs(repository: Path, object_ids) -> dict[str, bytes]:
    wanted = sorted(set(object_ids))
    request = "".join(o + "\n" for o in wanted).encode("ascii")
    output = git(repository, "cat-file", "--batch", stdin=request)
    blobs, offset = {}, 0
    for object_id in wanted:
        newline = output.index(b"\n", offset)
        header = output[offset:newline].split()
        if len(header) != 3:
            raise Failure(EXIT_INPUT, "missing_object")
        size = int(header[2])
        blobs[object_id] = output[newline + 1 : newline + 1 + size]
        offset = newline + size + 2
    return blobs


# ---------------------------------------------------------------------------------------------
# Sources: dependency locks, images, attestations
# ---------------------------------------------------------------------------------------------

# The release of packaging that pip 25.3 vendors, installed by release/requirements.lock with its
# hash. Another release accepts other input, so the tool refuses to run with one.
PACKAGING_VERSION = "25.0"
# Only the layout of a lock line. Names, extras, versions and markers are judged by packaging.
REQUIREMENT = re.compile(
    r"(?P<requirement>(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]\s]+\])?"
    r"==(?P<version>[^\s;=,<>~*\[\]]+))"
    r"(?P<before>[ \t]*;.*?)??"  # marker ahead of the hashes: what pip-compile writes
    # pip splits options off at a space: a TAB alone would glue the hash to the requirement
    r"(?P<hashes>(?:[ \t]* --hash=sha256:[0-9a-f]{64})+)"
    r"(?P<after>[ \t]+;.*)?"
)
COMMENT = re.compile(r"(^|\s+)#.*$")  # pip's own expression
# Anything else that str.splitlines() treats as a line break, and the remaining controls.
FORBIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]")


def _packaging():
    try:
        import packaging
        from packaging.requirements import Requirement
        from packaging.version import Version
    except ImportError:
        raise Failure(EXIT_INPUT, "packaging_unavailable") from None
    if packaging.__version__ != PACKAGING_VERSION:
        raise Failure(EXIT_INPUT, "packaging_version:" + packaging.__version__)
    return Requirement, Version


def parse_requirement(line: str):
    """Return ``(name, version, hashes)`` of one logical lock line, or None if it is not exact.

    Every requirement is ASCII, pinned with one ``==`` and carries at least one SHA-256. At most
    one environment marker may stand before or after the hashes.
    """
    Requirement, Version = _packaging()
    # Unicode case folding makes non-ASCII letters pass case-insensitive version expressions.
    match = line.isascii() and REQUIREMENT.fullmatch(line)
    if not match:
        return None
    markers = [
        m.lstrip(" \t")[1:] for m in (match["before"], match["after"]) if m is not None
    ]
    if len(markers) > 1:
        return None
    text = match["requirement"]
    for marker in markers:
        # pip reads a word starting with "-" as an option, even inside a quoted string.
        if "\\" in marker or re.search(r"(?<!\S)-", marker):
            return None
        text += " ;" + marker
    try:
        requirement = Requirement(text)
        specifiers = [(s.operator, s.version) for s in requirement.specifier]
        Version(match["version"])
    except Exception:  # noqa: BLE001 - packaging also lets SyntaxError escape; all refuse
        return None
    if requirement.name != match["name"] or specifiers != [("==", match["version"])]:
        return None
    hashes = re.findall(r"sha256:[0-9a-f]{64}", match["hashes"])
    return match["name"].lower(), match["version"], hashes


def pip_logical_lines(path: str, text: str) -> list[str]:
    """Join and strip lines as pip does; refuse what pip would read in a surprising way."""

    def refuse():
        raise Failure(EXIT_INPUT, "pip_lock_line:" + path)

    if FORBIDDEN.search(text):
        refuse()
    lines = text.split("\n")
    for line in lines[:2]:  # pip honours a coding declaration and would read other text
        declared = re.match(r"#.*?coding[:=]\s*([-\w.]+)", line)
        if declared and declared[1].lower() not in ("utf-8", "utf8"):
            refuse()
    result, pending = [], ""
    for line in lines:
        if re.match(r"\s*#", line):
            # A comment never continues, whatever it ends with; it does end a continuation.
            result.append(pending)
            pending = ""
        elif line.endswith("\\"):
            if COMMENT.search(line):
                refuse()  # the comment would swallow the next line
            pending += line[:-1]
        else:
            result.append(pending + line)
            pending = ""
    result.append(pending)
    return [s for s in (COMMENT.sub("", r).strip(" \t") for r in result) if s]


def is_integrity(value) -> bool:
    """A well formed Subresource Integrity string, as npm writes it."""
    if type(value) is not str or not value:
        return False
    for part in value.split(" "):
        algorithm, _, digest = part.partition("-")
        try:
            raw = base64.b64decode(digest, validate=True)
        except (binascii.Error, ValueError):
            return False
        if len(raw) != SRI_BYTES.get(algorithm):
            return False
    return True


def _dependency(ecosystem, source, name, locator="", hashes=(), **optional) -> dict:
    record = {
        "ecosystem": ecosystem,
        "source_file": source,
        "name": name,
        "locator": locator,
        "hashes": sorted(set(hashes)),
    }
    record.update({k: v for k, v in optional.items() if v not in (None, "")})
    return record


def _source_text(path: str, body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        raise Failure(EXIT_INPUT, "source_not_utf8:" + path) from None


def read_pip_lock(path: str, body: bytes) -> list[dict]:
    _packaging()
    found = {}
    for line in pip_logical_lines(path, _source_text(path, body)):
        parsed = parse_requirement(line)
        if not parsed:
            raise Failure(EXIT_INPUT, "pip_lock_line:" + path)
        name, version, hashes = parsed
        found.setdefault((name, version), set()).update(hashes)
    return [
        _dependency("pypi", path, name, hashes=hashes, version=version)
        for (name, version), hashes in found.items()
    ]


def read_npm_lock(path: str, body: bytes) -> list[dict]:
    def refuse(reason):
        raise Failure(EXIT_INPUT, f"{reason}:{path}")

    lock = parse_json(body, EXIT_INPUT)
    if type(lock) is not dict or type(lock.get("lockfileVersion")) is not int:
        refuse("npm_lock_version")
    if lock["lockfileVersion"] != 3:
        refuse("npm_lock_version")
    if type(lock.get("packages")) is not dict:
        refuse("npm_packages")
    found = []
    for key, entry in lock["packages"].items():
        if type(entry) is not dict:
            refuse("npm_entry")
        if not key:
            continue
        if not is_relative_path(key):
            refuse("npm_key")
        if "version" in entry and (
            type(entry["version"]) is not str or not entry["version"]
        ):
            refuse("npm_entry_version")
        if "integrity" in entry and not is_integrity(entry["integrity"]):
            refuse("npm_integrity")
        licence = entry.get("license")
        found.append(
            _dependency(
                "npm",
                path,
                key.split("node_modules/")[-1],
                key,
                [entry["integrity"]] if "integrity" in entry else [],
                version=entry.get("version"),
                license=licence if type(licence) is str else None,
                dev=True if entry.get("dev") else None,
            )
        )
    return found


APK_WORD = re.compile(r"(?<![\w.-])apk(?![\w./-])")
APK_INSTALL = re.compile(APK_WORD.pattern + r".*(?<![\w./-])add(?![\w./-])")
APK_PACKAGE = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._+-]*(?:@[A-Za-z0-9_-]+)?)"
    r"(?:=(?P<version>[A-Za-z0-9][A-Za-z0-9._+~-]*))?"
)
APK_FLAGS = frozenset(
    "--no-cache -U --update-cache --update -u --upgrade -q --quiet -v --verbose --no-progress "
    "--no-interactive --no-network --purge --no-scripts --latest -l".split()
)
APK_VALUE_OPTIONS = frozenset(
    "-t --virtual -X --repository --repositories-file --arch".split()
)
APK_WITHOUT_INSTALL = frozenset(
    "audit cache del info list policy search update version".split()
)
APK_PROGRAMS = frozenset({"apk", "/sbin/apk"})
# Programs that do not run their arguments. Anything else could install, so it refuses.
SAFE_PROGRAMS = frozenset(
    ": [ addgroup adduser cat cc cd chmod chown echo exit false ls mkdir printf rm set test "
    "true".split()
)
APK_DATA = ("/etc/apk", "/var/cache/apk", "/var/lib/apk", "/lib/apk")
RESERVED = frozenset(
    "case do done elif else esac fi for if in then until while".split()
)
DANGEROUS_VARIABLES = re.compile(r"(?:PATH|IFS|ENV|BASH_ENV|SHELL|CDPATH|LD_\w*)\Z")
BIN_DIRECTORIES = frozenset(
    "/bin /sbin /usr/bin /usr/sbin /usr/local/bin /usr/local/sbin".split()
)
INSTRUCTIONS = frozenset(
    "ADD ARG CMD COPY ENTRYPOINT ENV EXPOSE FROM HEALTHCHECK LABEL MAINTAINER RUN STOPSIGNAL "
    "USER VOLUME WORKDIR".split()
)


def docker_instructions(text: str) -> list[tuple[int, str]]:
    """``(line, instruction)`` joined as BuildKit joins them.

    Comment lines and empty lines disappear, also inside a continuation; a comment never continues.
    The number counts logical lines: physical lines minus the continuations before them.
    """
    result, pending, start, joined = [], "", 0, 0
    for number, line in enumerate(text.split("\n"), 1):
        line = line.removesuffix("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        start = start or number - joined
        body = re.sub(r"\\[ \t]*$", "", line)
        pending += body
        if body == line:
            result.append((start, pending.strip()))
            pending, start = "", 0
        else:
            joined += 1
    if pending.strip():
        result.append((start, pending.strip()))
    return result


class Token(typing.NamedTuple):
    text: str
    operator: bool = False
    literal: bool = True  # no expansion and no glob
    quoted: bool = False
    assignment: bool = False  # starts with an unquoted NAME=


SHELL_TOKEN = re.compile(
    r"""(?P<space>[ \t]+)
      | (?P<operator>&&|\|\||;;|>>|>&|<<|<&|[;&|()<>])
      | (?P<single>'[^']*')
      | (?P<double>"(?:\\.|[^"\\`])*")
      | (?P<escape>\\.)
      | (?P<variable>\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*|[0-9?#@*$!-]))
      | (?P<plain>[^ \t&|;()<>'"\\`$]+)""",
    re.VERBOSE,
)


def shell_tokens(command: str) -> list[Token]:
    """Words and operators of one command line. ValueError for anything not listed above."""
    tokens: list[Token] = []
    word: list[tuple[str, str, str]] = []  # (kind, raw, value)
    position = 0

    def finish():
        if not word:
            return
        value = "".join(v for _, _, v in word)
        plain = "".join(raw for kind, raw, _ in word if kind == "plain")
        literal = not (
            any(
                kind == "variable" or (kind == "double" and "$" in raw)
                for kind, raw, _ in word
            )
            or re.search(r"[*?]|\[.*\]|^~", plain)
        )
        first = word[0]
        if first[0] == "plain" and first[1].startswith("#"):
            raise ValueError("shell comment")
        tokens.append(
            Token(
                value,
                literal=bool(literal),
                quoted=any(
                    kind in ("single", "double", "escape") for kind, _, _ in word
                ),
                assignment=first[0] == "plain"
                and bool(re.match(r"[A-Za-z_]\w*=", first[1])),
            )
        )
        word.clear()

    while position < len(command):
        match = SHELL_TOKEN.match(command, position)
        if not match:
            raise ValueError(
                "unsupported shell syntax"
            )  # backquote, $(, open quote, ...
        kind, raw, position = match.lastgroup, match[0], match.end()
        if kind == "space":
            finish()
        elif kind == "operator":
            if raw[0] in "<>" and word and all(k == "plain" for k, _, _ in word):
                if "".join(v for _, _, v in word).isdigit():
                    word.clear()  # the file descriptor of 2>file
            finish()
            tokens.append(Token(raw, operator=True))
        else:
            value = raw
            if kind == "single":
                value = raw[1:-1]
            elif kind == "double":
                bare = re.sub(r"\\.", "", raw)  # an escaped backslash hides nothing
                if re.search(r"\$\(|\$\{(?![A-Za-z_]\w*\})", bare):
                    raise ValueError("substitution")
                value = re.sub(r'\\(["\\$`])', r"\1", raw[1:-1])
            elif kind == "escape":
                value = raw[1]
            word.append((kind, raw, value))
    finish()
    return tokens


class ShellScript:
    """A closed subset of sh: simple commands, ``&&``, ``||``, ``;``, ``if`` and ``case``.

    Collects what ``apk add`` installs in every branch. Raises ValueError for anything else.
    """

    def __init__(self, command: str, state: dict):
        self.tokens, self.index, self.state = shell_tokens(command), 0, state
        self.packages: list[tuple[str, str | None]] = []

    def run(self) -> list[tuple[str, str | None]]:
        self.commands(())
        if self.index != len(self.tokens):
            raise ValueError("unexpected " + self.tokens[self.index].text)
        return self.packages

    def peek(self) -> Token | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def at(self, *words: str) -> bool:
        """Whether the next token is one of these operators or unquoted reserved words."""
        token = self.peek()
        return token is not None and not token.quoted and token.text in words

    def take(self) -> Token:
        token = self.peek()
        if token is None:
            raise ValueError("unexpected end")
        self.index += 1
        return token

    def expect(self, text: str) -> None:
        if not self.at(text):
            raise ValueError("expected " + text)
        self.index += 1

    def commands(self, closing: tuple, empty: bool = False) -> None:
        count, required = 0, False
        while self.peek() is not None and not self.at(*closing):
            self.command()
            count, required = count + 1, False
            if not self.at(";", "&&", "||"):
                break
            required = self.take().text != ";"
        if required or not (count or empty):
            raise ValueError("missing command")

    def command(self) -> None:
        if self.at("if"):
            self.take()
            while True:
                self.commands(("then",))
                self.expect("then")
                self.commands(("elif", "else", "fi"))
                if not self.at("elif"):
                    break
                self.take()
            if self.at("else"):
                self.take()
                self.commands(("fi",))
            self.expect("fi")
        elif self.at("case"):
            self.take()
            if self.take().operator:
                raise ValueError("case without a word")
            self.expect("in")
            while not self.at("esac"):
                if self.at("("):
                    self.take()
                while True:
                    if self.take().operator:
                        raise ValueError("case without a pattern")
                    if not self.at("|"):
                        break
                    self.take()
                self.expect(")")
                self.commands((";;", "esac"), empty=True)
                if not self.at(";;"):
                    break
                self.take()
            self.expect("esac")
        else:
            self.simple()

    def simple(self) -> None:
        words: list[Token] = []
        while (token := self.peek()) is not None and not (
            token.operator and token.text in (";", "&&", "||", ";;", ")")
        ):
            self.take()
            if not token.operator:
                words.append(token)
            elif token.text in (">", ">>", ">&"):
                self.redirection(token.text)
            else:
                raise ValueError("unsupported operator " + token.text)
        if not words:
            raise ValueError("missing command")
        while words and words[0].assignment:
            name, _, value = words.pop(0).text.partition("=")
            if DANGEROUS_VARIABLES.match(name) or APK_WORD.search(value):
                raise ValueError("unsupported assignment")
        if not words:
            return
        program, arguments = words[0], words[1:]
        if program.text in RESERVED and not program.quoted or not program.literal:
            raise ValueError("unsupported command")
        if program.text in APK_PROGRAMS:
            self.apk(arguments)
        elif program.text not in SAFE_PROGRAMS:
            raise ValueError("program not on the list: " + program.text)
        else:
            for argument in arguments:
                if APK_WORD.search(argument.text) and not argument.text.startswith(
                    APK_DATA
                ):
                    raise ValueError("apk named in another command")

    def redirection(self, operator: str) -> None:
        target = self.take()
        if target.operator or not target.literal:
            raise ValueError("redirection without a literal target")
        if operator == ">&":
            if not target.text.isdigit():
                raise ValueError("unsupported redirection")
            return
        path = posixpath.normpath(target.text)
        if path != "/dev/null" and not path.startswith(("/etc/", "/tmp/")):
            raise ValueError("redirection may replace a program")
        if path.startswith("/etc/apk/world"):
            self.state["world"] = True

    def apk(self, arguments: list[Token]) -> None:
        if not all(a.literal for a in arguments):
            raise ValueError("apk argument is not literal")
        subcommand, packages = None, []
        remaining = iter([a.text for a in arguments])
        for argument in remaining:
            option, assigned, value = argument.partition("=")
            if argument in APK_FLAGS:
                continue
            if option in APK_VALUE_OPTIONS:
                if not assigned:
                    value = next(remaining, "")
                if not value or value.startswith("-"):
                    raise ValueError("option without a value")
            elif argument.startswith("-"):
                raise ValueError("unknown apk option")
            elif subcommand is None:
                subcommand = argument
            else:
                packages.append(argument)
        if subcommand in APK_WITHOUT_INSTALL:
            return
        if subcommand != "add":
            raise ValueError("unsupported apk subcommand")
        # apk add also installs everything listed in /etc/apk/world.
        if not packages or self.state.get("world"):
            raise ValueError("installs what is not named here")
        for package in packages:
            match = APK_PACKAGE.fullmatch(package)
            if not match:
                raise ValueError("package is not a literal name or name=version")
            self.packages.append((match["name"], match["version"]))


def dockerfile_step(instruction: str, state: dict) -> list[tuple[str, str | None]]:
    """Packages installed by one instruction; ValueError if that cannot be known."""
    keyword, rest = [*instruction.split(None, 1), ""][:2]
    if keyword.upper() == "ONBUILD":
        keyword, rest = [*rest.split(None, 1), "", ""][:2]
    keyword, rest = keyword.upper(), rest.strip()
    if keyword not in INSTRUCTIONS:
        raise ValueError("unsupported instruction " + keyword)
    if keyword == "RUN":
        if not rest.isascii():
            raise ValueError("RUN is not ASCII")
        while option := re.match(r"(--[A-Za-z-]+)(?:=\S*)?\s+", rest):
            if option[1] != "--network":
                raise ValueError(
                    "unsupported RUN option"
                )  # a mount can replace programs
            rest = rest[option.end() :]
        try:
            exec_form = isinstance(json.loads(rest), list)
        except ValueError:
            exec_form = False
        if exec_form:
            raise ValueError("exec form")
        return ShellScript(rest, state).run()
    if APK_INSTALL.search(instruction):
        raise ValueError("install outside RUN")
    if keyword == "FROM":
        state["directory"] = "/"
    elif keyword == "ENV" and re.search(r"(?:^|\s)PATH(?:=|\s)", rest):
        raise ValueError("PATH changes which program runs")
    elif keyword in ("WORKDIR", "COPY", "ADD"):
        words = rest.split()
        if "<<" in rest or "$" in (words[-1] if words else "$"):
            raise ValueError("destination is not literal")
        target = posixpath.normpath(
            posixpath.join(state.get("directory", "/"), words[-1].strip("\"'[],"))
        )
        target = re.sub(r"^/+", "/", target)
        if keyword == "WORKDIR":
            state["directory"] = target
            return []
        parent, name = posixpath.split(target)
        programs = SAFE_PROGRAMS | {"apk"}
        if target == "/" or target in BIN_DIRECTORIES:
            raise ValueError("copy may replace a program")
        if parent in BIN_DIRECTORIES and name in programs:
            raise ValueError("copy replaces a program")
        if target == "/etc" or target.startswith("/etc/apk"):
            state["world"] = True
    return []


def docker_stages(text: str) -> list[tuple[str, list[tuple[int, str]]]]:
    """``(stage name, [(line, instruction)])`` for every FROM; unnamed stages are ``""``."""
    stages: list = []
    for number, instruction in docker_instructions(text):
        words = instruction.split()
        if words and words[0].upper() == "FROM":
            named = len(words) > 2 and words[-2].upper() == "AS"
            stages.append((words[-1] if named else "", []))
        if stages:
            stages[-1][1].append((number, instruction))
    return stages


def stage_digest(instructions: list[tuple[int, str]]) -> str:
    """One build stage as BuildKit reads it: its instructions, without comments."""
    return sha256(canonical([text for _, text in instructions]))


def read_pin(path: str, body: bytes) -> dict[str, str]:
    """A pin file a shell script sources: comments and literal ``NAME=value`` lines only."""
    values: dict[str, str] = {}
    for line in _source_text(path, body).split("\n"):
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Z][A-Z0-9_]*)=([A-Za-z0-9._:/-]+)", line)
        if not match or match[1] in values:
            raise Failure(EXIT_INPUT, "source_build_pin:" + path)
        values[match[1]] = match[2]
    return values


def check_source_build(build: dict, dockerfile: str, tree: dict, body) -> set[int]:
    """The lines of the accepted script call, or a refusal.

    Only exactly the accepted thing passes: the whole stage, the script, the pinned upstream
    identity and no further file in the directory the stage copies.
    """

    def refuse(reason):
        raise Failure(EXIT_INPUT, f"source_build:{build['name']}:{reason}")

    present = sorted(p for p in tree if p.startswith(build["directory"]))
    if present != sorted([build["pin"], build["script"]]):
        refuse("directory")
    if read_pin(build["pin"], body(build["pin"])) != build["accepted"]:
        refuse("pin")
    if sha256(body(build["script"])) != build["script_sha256"]:
        refuse("script")
    text = _source_text(dockerfile, body(dockerfile))
    own = [i for name, i in docker_stages(text) if name == build["stage"]]
    if len(own) != 1 or stage_digest(own[0]) != build["stage_sha256"]:
        refuse("stage")
    lines = {n for n, t in own[0] if t.startswith("RUN " + build["command"] + " ")}
    if len(lines) != 1:
        refuse("command")
    return lines


def read_dockerfile_apk(
    path: str, body: bytes, accepted: frozenset[int] = frozenset()
) -> list[dict]:
    """Every package the Dockerfile installs with apk, or a refusal; never a part of the list."""

    def refuse():
        raise Failure(EXIT_INPUT, "dockerfile_apk:" + path)

    text = _source_text(path, body)
    if FORBIDDEN.search(text.replace("\r\n", "\n")):
        refuse()
    # Parser directives that change how the file is read.
    if re.search(r"(?im)^\s*#\s*(syntax\s*=|escape\s*=\s*(?!\\\s*$))", text):
        refuse()
    found, state = {}, {}
    for number, instruction in docker_instructions(text):
        if number in accepted:  # an accepted source build; it installs no package
            continue
        try:
            packages = dockerfile_step(instruction, state)
        except ValueError:
            refuse()
        for name, version in packages:
            locator = f"stage-line-{number}"
            found[(name, version, locator)] = _dependency(
                "apk", path, name, locator, version=version
            )
    return list(found.values())


PARSERS = {
    "pip-lock": read_pip_lock,
    "npm-lock-v3": read_npm_lock,
    "dockerfile-apk": read_dockerfile_apk,
}


def find_images(path: str, role: str, text: str, repositories: list[str]) -> list[dict]:
    """Image references of one file: FROM, YAML ``image:``, elsewhere ``repo:<digit>`` tokens."""
    name = path.rsplit("/", 1)[-1]
    anywhere = re.compile(
        r"(?<![\w./-])((?:%s):v?[0-9][\w.-]*(?:@sha256:[0-9a-f]{64})?)"
        % "|".join(map(re.escape, repositories))
    )
    found, stages = [], set()
    for number, line in enumerate(text.splitlines(), 1):
        references = []
        if name.startswith("Dockerfile"):
            match = re.match(
                r"^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", line, re.I
            )
            if match:
                if match[1] not in stages:
                    references = [match[1]]
                if match[2]:
                    stages.add(match[2])
        elif name.endswith((".yml", ".yaml")) and re.match(
            r"^\s*(-\s+)?image:\s*\S", line
        ):
            references = [
                line.split("image:", 1)[1].split(" #")[0].strip().strip("'\"")
            ]
        else:
            references = anywhere.findall(line)
        for reference in references:
            found.append(
                {
                    "file": path,
                    "line": number,
                    "reference": reference,
                    "role": role,
                    "pinned": bool(re.search(r"@sha256:[0-9a-f]{64}$", reference)),
                }
            )
    return found


def read_attestation(body: bytes) -> tuple[str, str, bool]:
    """``(accepted commit, decision, signed off)``. Anything ambiguous is refused."""

    def refuse(reason):
        raise Failure(EXIT_INPUT, "attestation_" + reason)

    document = parse_json(body, EXIT_INPUT)
    if type(document) is not dict or type(document.get("candidate")) is not dict:
        refuse("shape")
    accepted = document["candidate"].get("accepted_source_sha")
    if type(accepted) is not str or not re.fullmatch("[0-9a-f]{40}", accepted):
        refuse("source_invalid")
    decision, signoff = document.get("decision"), document.get("signoff")
    if decision is not None and type(decision) is not str:
        refuse("decision_type")
    if signoff is not None and not (type(signoff) in (str, dict) and signoff):
        refuse("signoff_type")
    return accepted, decision or "absent", signoff is not None


# ---------------------------------------------------------------------------------------------
# Generation and verification
# ---------------------------------------------------------------------------------------------


def read_artifacts(directory: Path) -> list[dict]:
    """Hash every regular file directly inside ``directory``; anything else is refused."""
    try:
        if directory.is_symlink() or not directory.is_dir():
            raise Failure(EXIT_INPUT, "artifacts_not_directory")
        found = []
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if not entry.is_file(follow_symlinks=False):
                    raise Failure(EXIT_INPUT, "artifact_not_regular")
                entry.name.encode("utf-8")
                if not is_base_name(entry.name):
                    raise Failure(EXIT_INPUT, "artifact_name")
                descriptor = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW)
                digest, size = hashlib.sha256(), 0
                with os.fdopen(descriptor, "rb") as handle:
                    while block := handle.read(1 << 20):
                        digest.update(block)
                        size += len(block)
                found.append(
                    {
                        "name": entry.name,
                        "size": size,
                        "sha256": digest.hexdigest(),
                        "provenance": "unattested",
                    }
                )
    except (OSError, UnicodeError):
        raise Failure(EXIT_INPUT, "artifact_read") from None
    if not found:
        raise Failure(EXIT_INPUT, "artifacts_empty")
    return found


def generator_identity() -> dict:
    return {
        "tool_sha256": sha256(_read(Path(__file__))),
        "rules_sha256": sha256(_read(RULES_FILE)),
        "schema_sha256": sha256(_read(SCHEMA_FILE)),
    }


def _matches(rule: dict, path: str) -> bool:
    if path in rule["files"]:
        return True
    if any(path.startswith(p) for p in rule["except_prefix"]):
        return False
    return any(path.startswith(p) for p in rule["prefix"])


class _Inventory:
    """One commit's files with their roles and the gaps found while reading them."""

    def __init__(self, repository: Path, commit: str, rules: dict):
        self.repository, self.commit, self.rules = repository, commit, rules
        self.tree = commit_tree(repository, commit)
        if not self.tree:
            raise Failure(EXIT_INPUT, "empty_tree")
        self.content = read_blobs(repository, [o for _, o in self.tree.values()])
        self.gaps: set[tuple[str, str]] = set()
        self.roles: dict[str, str] = {}

    def body(self, path: str) -> bytes:
        return self.content[self.tree[path][1]]

    def gap(self, code: str, subject: str) -> None:
        self.gaps.add((code, subject))

    def named(self, paths) -> list[dict]:
        return [{"name": p, "sha256": sha256(self.body(p))} for p in sorted(paths)]

    def components(self) -> list[dict]:
        grouped: dict[tuple[str, str], list] = {}
        for path, (mode, _) in self.tree.items():
            rules = [r for r in self.rules["components"] if _matches(r, path)]
            if len(rules) > 1:
                raise Failure(EXIT_INPUT, "ambiguous_rules:" + path)
            name, role = "_unclassified", "unclassified"
            if rules:
                name, role = rules[0]["name"], rules[0]["role"]
            else:
                self.gap("unclassified_file", path)
            self.roles[path] = role
            entry = {"path": path, "mode": mode, "sha256": sha256(self.body(path))}
            grouped.setdefault((name, role), []).append(entry)
        result = []
        for (name, role), files in sorted(grouped.items()):
            files.sort(key=lambda f: f["path"])
            digest = sha256(canonical(files))
            result.append(
                {"name": name, "role": role, "digest": digest, "files": files}
            )
        return result

    def dependencies(self) -> list[dict]:
        found, listed = [], set()
        accepted = self.source_builds(found)
        for source in self.rules["dependency_sources"]:
            path = source["path"]
            listed.add(path)
            if path not in self.tree:
                self.gap("missing_lock", path)
                continue
            extra = {"accepted": accepted[path]} if path in accepted else {}
            found += PARSERS[source["parser"]](path, self.body(path), **extra)
        for path in self.tree:
            base = path.rsplit("/", 1)[-1]
            if path not in listed and (
                base == "package-lock.json"
                or re.fullmatch(r"requirements.*\.lock", base)
            ):
                self.gap("unlisted_lock", path)
        for item in found:
            if not item["hashes"]:
                self.gap("hashless_dependency", f"{item['source_file']}:{item['name']}")
        return sorted(found, key=_dependency_key)

    def source_builds(self, found: list) -> dict[str, frozenset[int]]:
        """Check and declare what is built from source; ``{Dockerfile: accepted lines}``."""
        accepted: dict[str, frozenset[int]] = {}
        for image in self.rules["built_images"]:
            for build in image.get("source_builds", []):
                # The pin file is what says that this commit builds from source.
                if build["pin"] not in self.tree:
                    continue
                dockerfile = image["dockerfile"]
                if dockerfile not in self.tree:
                    raise Failure(EXIT_INPUT, f"source_build:{build['name']}:stage")
                lines = check_source_build(build, dockerfile, self.tree, self.body)
                accepted[dockerfile] = accepted.get(dockerfile, frozenset()) | lines
                pin = build["accepted"]
                prefix = build["prefix"]
                item = _dependency(
                    "source",
                    build["pin"],
                    build["name"],
                    pin[prefix + "_REPO"],
                    version=pin[prefix + "_VERSION"],
                )
                item["hashes"] = [
                    "git-commit:" + pin[prefix + "_COMMIT"],
                    "git-tree:" + pin[prefix + "_TREE"],
                    "sha256-files:" + pin[prefix + "_MANIFEST_SHA256"],
                ]
                found.append(item)
        return accepted

    def images(self) -> list[dict]:
        found = {}
        for path in self.tree:
            if self.roles[path] == "docs":
                continue
            try:
                text = self.body(path).decode("utf-8")
            except UnicodeDecodeError:
                continue
            repositories = self.rules["image_repositories"]
            for image in find_images(path, self.roles[path], text, repositories):
                found[(image["file"], image["line"], image["reference"])] = image
        for image in found.values():
            if not image["pinned"]:
                kind = "product" if image["role"] == "product" else "nonproduct"
                self.gap(f"unpinned_{kind}_image", f"{image['file']}:{image['line']}")
        return [found[key] for key in sorted(found)]

    def migrations(self) -> list[dict]:
        """Exactly what ``control_plane.database.migration_files`` globs: direct ``*.sql``."""
        prefix = self.rules["migrations_prefix"]
        below = [p[len(prefix) :] for p in self.tree if p.startswith(prefix)]
        if any("/" in r and r.split("/")[0].endswith(".sql") for r in below):
            raise Failure(EXIT_INPUT, "migration_is_directory")
        names = sorted(r for r in below if "/" not in r and r.endswith(".sql"))
        for item in names:
            _source_text(prefix + item, self.body(prefix + item))
        return [{"name": n, "sha256": sha256(self.body(prefix + n))} for n in names]

    def contracts(self) -> list[dict]:
        for path in self.rules["contracts"]:
            if path not in self.tree:
                self.gap("missing_contract", path)
        return self.named(p for p in self.rules["contracts"] if p in self.tree)

    def attestations(self) -> list[dict]:
        result = []
        for rule in self.rules["attestations"]:
            name = rule["name"]
            if rule["file"] not in self.tree:
                self.gap("attestation_not_approved", name)
                continue
            accepted, decision, signed = read_attestation(self.body(rule["file"]))
            # A missing or non-commit object refuses; it never yields a different manifest.
            before = commit_tree(self.repository, accepted)
            changed = sorted(
                p for p in rule["inputs"] if before.get(p) != self.tree.get(p)
            )
            if changed:
                self.gap("stale_attestation", name)
            if decision != "GO" or not signed:
                self.gap("attestation_not_approved", name)
            result.append(
                {
                    "name": name,
                    "decision": decision,
                    "signed_off": signed,
                    "source_commit": accepted,
                    "stale": bool(changed),
                    "changed_inputs": changed,
                }
            )
        return sorted(result, key=lambda a: a["name"])

    def product(self) -> dict:
        product = {"name": "kliper-media-engine", "platform": "ubuntu-24.04-amd64"}
        version_file = self.rules["version_file"]
        if version_file in self.tree:
            raw = self.body(version_file)
            if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
                raise Failure(EXIT_INPUT, "version_file_format")
            version = raw[:-1].decode("ascii", "replace")
            if not re.search(load_schema()["$defs"]["semver"]["pattern"], version):
                raise Failure(EXIT_INPUT, "version_not_semver")
            product["version"] = version
        return product


def generate(
    repository: Path, commit: str, artifact_directory: Path | None = None
) -> bytes:
    """Return the canonical manifest of ``commit``. Sources that cannot be read refuse (2)."""
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise Failure(EXIT_INPUT, "full_commit_sha_required")
    artifacts = [] if artifact_directory is None else read_artifacts(artifact_directory)
    rules = parse_json(_read(RULES_FILE), EXIT_INPUT)
    inventory = _Inventory(repository, commit, rules)
    components = inventory.components()  # assigns the roles the other readers use
    dependencies = inventory.dependencies()
    images = inventory.images()
    attestations = inventory.attestations()
    contracts = inventory.contracts()
    migrations = inventory.migrations()
    definitions = inventory.named(
        p for p in rules["sqlite_definitions"] if p in inventory.tree
    )
    for module in rules["undeclared_dependency_modules"]:
        inventory.gap("undeclared_module_dependencies", module)
    inventory.gap("unversioned_sqlite", "dvr")
    inventory.gap("apt_closure_not_defined", "product")
    # What a Dockerfile asks for is not what gets installed: see release/inventory.py.
    if any(d["ecosystem"] == "apk" for d in dependencies):
        inventory.gap("declared_apk_only", "product")
    built = {rule["dockerfile"] for rule in rules["built_images"]}
    for path, role in inventory.roles.items():
        name = path.rsplit("/", 1)[-1].lower()
        if role == "product" and re.search(
            r"(^|\.)(dockerfile|containerfile)(\.|$)", name
        ):
            if path not in built and not name.endswith(".md"):
                inventory.gap("unlisted_image_build", path)
    if "LICENSE" not in inventory.tree:
        inventory.gap("missing_license", "product")

    tree_id = git(repository, "rev-parse", commit + "^{tree}").decode("ascii").strip()
    manifest = {
        "schema_version": 1,
        "generator": generator_identity(),
        "source": {
            "commit": commit,
            "tree": tree_id,
            "file_count": len(inventory.tree),
        },
        "product": inventory.product(),
        "components": components,
        "images": images,
        "dependencies": dependencies,
        "databases": {
            "postgresql": migrations,
            "sqlite": {"versioned": False, "definitions": definitions},
        },
        "contracts": contracts,
        "attestations": attestations,
        "artifacts": artifacts,
        "gaps": [
            {
                "code": code,
                "severity": "warning" if code in WARNING_CODES else "blocker",
                "subject": subject,
            }
            for code, subject in sorted(inventory.gaps)
        ],
    }
    try:
        data = canonical(manifest)
        validate(data)
    except UnicodeEncodeError:
        raise Failure(EXIT_INPUT, "source_not_encodable") from None
    except Failure as failure:
        if failure.code != EXIT_INVALID:
            raise
        # The sources are at fault here, not a manifest somebody handed in.
        reason = "source_yields_invalid_manifest:" + failure.reason
        raise Failure(EXIT_INPUT, reason) from None
    return data


def has_blocker(data: bytes) -> bool:
    return any(g["severity"] == "blocker" for g in json.loads(data)["gaps"])


def _replace_atomically(target: Path, data: bytes) -> None:
    """Publish a complete file or nothing: temporary file, fsync, rename, directory fsync."""
    descriptor, temporary = tempfile.mkstemp(
        dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), 0o644)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def check_output(output: Path, artifact_directory: Path | None) -> None:
    if artifact_directory is not None:
        if output.resolve().is_relative_to(artifact_directory.resolve()):
            raise Failure(EXIT_INPUT, "output_inside_artifacts")
    if not output.is_dir():
        raise Failure(EXIT_INPUT, "output_not_directory")
    for name in (MANIFEST_NAME, SIDECAR_NAME):
        target = output / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise Failure(EXIT_INPUT, "output_unusable")


def write_output(output: Path, data: bytes) -> None:
    """Each file is atomic; the pair is not a transaction.

    An interruption between the two leaves a pair that ``verify`` rejects. Generate again.
    """
    try:
        _replace_atomically(output / MANIFEST_NAME, data)
        _replace_atomically(output / SIDECAR_NAME, sidecar(data))
    except OSError:
        raise Failure(EXIT_INPUT, "output_write") from None


def verify(
    repository: Path,
    manifest_path: Path,
    artifact_directory: Path | None = None,
    source_only: bool = False,
    rebuild: bool = True,
) -> None:
    """The first failing stage decides the exit code: 2, 3, 2, 4, then the installed inventory.

    A commit with product images is verified only together with their installed inventory, unless
    ``source_only`` asks for the declared part alone.
    """
    # A: everything named on the command line can be read.
    data = _read(manifest_path)
    claimed_sidecar = _read(manifest_path.with_name(manifest_path.name + ".sha256"))
    present = None if artifact_directory is None else read_artifacts(artifact_directory)
    git(repository, "rev-parse", "--git-dir")
    # B: the document itself.
    manifest = validate(data)
    # C: preconditions that only a valid document can state.
    if manifest["artifacts"] and present is None:
        raise Failure(EXIT_INPUT, "artifacts_dir_required")
    expected = json.loads(generate(repository, manifest["source"]["commit"]))
    # D: facts. Report every mismatch.
    wrong = []
    if claimed_sidecar != sidecar(data):
        wrong.append("sidecar")
    if manifest["generator"] != generator_identity():
        wrong.append("generator_differs")
    expected.update(artifacts=manifest["artifacts"], generator=manifest["generator"])
    if canonical(expected) != data:
        wrong.append("source_mismatch")
    if (present or []) != manifest["artifacts"]:
        wrong.append("artifact_mismatch")
    if wrong:
        raise Failure(EXIT_MISMATCH, ",".join(wrong))
    if source_only:
        print("source only: installed packages are not verified", file=sys.stderr)
        return
    from release import inventory

    if inventory.required_images(commit_tree(repository, manifest["source"]["commit"])):
        inventory.verify(repository, manifest_path.parent, data, rebuild)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="manifest.py", description=__doc__, allow_abbrev=False
    )
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("generate", help="write manifest.json and its checksum")
    make.add_argument("commit", help="full 40 character commit SHA")
    make.add_argument("--output", type=Path, required=True)
    make.add_argument(
        "--strict", action="store_true", help="exit 5 if the commit has blockers"
    )
    full = commands.add_parser(
        "inventory", help="build the images and record what they install"
    )
    full.add_argument("commit", help="full 40 character commit SHA")
    full.add_argument("--output", type=Path, required=True)
    full.add_argument("--artifacts", type=Path)
    full.add_argument(
        "--strict", action="store_true", help="exit 5 if the commit has blockers"
    )
    full.add_argument("--repo", type=Path, default=HERE.parent)
    check = commands.add_parser("validate", help="check a manifest without Git")
    check.add_argument("manifest", type=Path)
    prove = commands.add_parser(
        "verify", help="compare a manifest with its commit and artifacts"
    )
    prove.add_argument("manifest", type=Path)
    prove.add_argument(
        "--source-only", action="store_true", help="declared sources alone"
    )
    prove.add_argument(
        "--no-rebuild", action="store_true", help="do not prove origin by rebuild"
    )
    for command in (make, prove):
        command.add_argument("--artifacts", type=Path)
        command.add_argument("--repo", type=Path, default=HERE.parent)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        arguments = _parser().parse_args(argv)
    except SystemExit as stop:  # argparse: 0 for --help, 2 for a usage error
        return int(stop.code or 0)
    try:
        if arguments.command == "validate":
            validate(_read(arguments.manifest))
        elif arguments.command == "verify":
            verify(
                arguments.repo,
                arguments.manifest,
                arguments.artifacts,
                arguments.source_only,
                not arguments.no_rebuild,
            )
        elif arguments.command == "inventory":
            from release import inventory

            data = inventory.create(
                arguments.repo, arguments.commit, arguments.output, arguments.artifacts
            )
            if arguments.strict and has_blocker(data):
                return EXIT_BLOCKED
        else:
            check_output(arguments.output, arguments.artifacts)
            data = generate(arguments.repo, arguments.commit, arguments.artifacts)
            write_output(arguments.output, data)
            if arguments.strict and has_blocker(data):
                return EXIT_BLOCKED
        return EXIT_OK
    except Failure as failure:
        print(failure, file=sys.stderr)
        return failure.code
    except Exception as error:  # noqa: BLE001 - CI must tell a tool fault from a refusal
        print("internal:" + type(error).__name__, file=sys.stderr)
        return EXIT_INTERNAL


if __name__ == "__main__":
    # -I leaves the tool's own tree off the path. Run as the package module, so that this file and
    # inventory.py share one Failure class.
    sys.path.insert(0, str(HERE.parent))
    from release.manifest import main as run_tool

    sys.exit(run_tool())
