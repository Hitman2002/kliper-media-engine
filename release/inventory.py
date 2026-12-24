"""Installed apk inventory of the product images built from one commit (RE-1.7).

Images are built by this tool from the Git objects of the commit, with a pinned BuildKit, and
exported as OCI archives. The inventory is read from those archives in Python: nothing inside an
image is executed. A file that no package accounts for, and that the rules do not name, refuses.
"""

import base64
import hashlib
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from release import manifest as base

INSTALLED_NAME = "installed.json"
IMAGE_DIRECTORY = "images"
DATABASE = "lib/apk/db/installed"
WORLD = "etc/apk/world"
SHADOW = ("etc/shadow", "etc/shadow-")
APK_LOG = "var/log/apk.log"


def refuse(reason: str):
    raise base.Failure(base.EXIT_INPUT, reason)


def rules() -> dict:
    return base.parse_json(base._read(base.RULES_FILE), base.EXIT_INPUT)


def required_images(tree) -> list[dict]:
    """The listed images whose Dockerfile the commit holds.

    A source build whose pin file the commit holds adds its stage.
    """
    found = []
    for rule in rules()["built_images"]:
        if rule["dockerfile"] not in tree:
            continue
        builds = [b for b in rule.get("source_builds", []) if b["pin"] in tree]
        stages = {**rule["stages"], **{b["stage"]: {} for b in builds}}
        found.append({**rule, "stages": stages, "source_builds": builds})
    return found


# ---------------------------------------------------------------------------------------------
# Reading an OCI archive
# ---------------------------------------------------------------------------------------------


def _clean(name: str) -> str:
    name = name.removeprefix("./").strip("/")
    if name and not all(part not in ("", ".", "..") for part in name.split("/")):
        refuse("image_path")
    return name


def read_archive(archive: Path) -> tuple[str, dict, dict]:
    """``(manifest digest, image config, files)`` with every blob checked against its digest."""
    try:
        with tarfile.open(archive) as outer:

            def blob(digest: str) -> bytes:
                algorithm, _, value = digest.partition(":")
                if algorithm != "sha256" or not re.fullmatch("[0-9a-f]{64}", value):
                    refuse("image_digest")
                data = outer.extractfile("blobs/sha256/" + value).read()
                if base.sha256(data) != value:
                    refuse("image_blob_differs")
                return data

            index = json.loads(outer.extractfile("index.json").read())
            if len(index["manifests"]) != 1:
                refuse("image_not_single")
            digest = index["manifests"][0]["digest"]
            document = json.loads(blob(digest))
            config = json.loads(blob(document["config"]["digest"]))
            files: dict[str, tuple] = {}
            for layer in document["layers"]:
                _apply_layer(files, blob(layer["digest"]))
    except (
        OSError,
        tarfile.TarError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        EOFError,
    ):
        refuse("image_archive:" + archive.name)
    return digest, config, files


def _apply_layer(files: dict, data: bytes) -> None:
    """Entries are ``path: (kind, content or link target, mode, uid, gid)``."""

    def remove(path: str, itself: bool) -> None:
        for key in [
            k for k in files if (itself and k == path) or k.startswith(path + "/")
        ]:
            del files[key]

    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as layer:
        members = layer.getmembers()
        # Whiteouts act on the layers below, so they apply before this layer's own entries.
        for member in members:
            parent, _, name = _clean(member.name).rpartition("/")
            if name == ".wh..wh..opq":
                if parent:
                    remove(parent, False)
                else:
                    files.clear()
            elif name.startswith(".wh."):
                remove("/".join(filter(None, (parent, name[4:]))), True)
        for member in members:
            path = _clean(member.name)
            if not path or path.rsplit("/", 1)[-1].startswith(".wh."):
                continue
            if not member.isdir():
                remove(path, True)
            attributes = (member.mode, member.uid, member.gid)
            if member.isdir():
                files[path] = ("d", b"", *attributes)
            elif member.isfile():
                files[path] = ("f", layer.extractfile(member).read(), *attributes)
            elif member.issym():
                files[path] = ("l", member.linkname.encode("utf-8"), *attributes)
            elif member.islnk():
                files[path] = files[_clean(member.linkname)]
            else:
                refuse("image_special_file:" + path)


# ---------------------------------------------------------------------------------------------
# The package database
# ---------------------------------------------------------------------------------------------


def read_database(data: bytes) -> tuple[list[dict], dict[str, str]]:
    """``(packages, {path: checksum})`` of ``lib/apk/db/installed``."""
    packages, checksums = [], {}
    fields = {
        "P": "name",
        "V": "version",
        "A": "architecture",
        "o": "origin",
        "L": "license",
    }
    fields["C"] = "checksum"
    try:
        for block in data.decode("utf-8").split("\n\n"):
            if not block.strip():
                continue
            package, directory, path = {}, "", None
            for line in block.split("\n"):
                key, _, value = line.partition(":")
                if key in fields:
                    package[fields[key]] = value
                elif key == "F":
                    directory = value
                elif key == "R":
                    path = f"{directory}/{value}" if directory else value
                    checksums[path] = ""
                elif key == "Z" and path:
                    checksums[path] = value
            if not {"name", "version", "architecture", "checksum"} <= set(package):
                refuse("package_database")
            packages.append(package)
    except UnicodeDecodeError:
        refuse("package_database")
    names = [p["name"] for p in packages]
    if not names or len(names) != len(set(names)):
        refuse("package_database")
    return sorted(packages, key=lambda p: p["name"]), checksums


def _matches_checksum(content: bytes, checksum: str) -> bool:
    if not checksum.startswith("Q1"):
        return False
    return checksum[2:] == base64.b64encode(hashlib.sha1(content).digest()).decode()  # noqa: S324


def _stable(path: str, content: bytes) -> bytes:
    """What depends on the day of the build is not compared, and nothing else.

    adduser writes today's day number into shadow; apk 3 logs when it was run.
    """
    if path == APK_LOG:
        when = rb"(?m)^(Running `.*` at )\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$"
        return re.sub(when, rb"\1", content)
    if path not in SHADOW:
        return content
    lines = content.split(b"\n")
    for number, line in enumerate(lines):
        parts = line.split(b":")
        if len(parts) > 2:
            parts[2] = b""
            lines[number] = b":".join(parts)
    return b"\n".join(lines)


def content_digest(files: dict, config: dict) -> str:
    """Everything that runs or configures, without timestamps: comparable across rebuilds."""
    entries = [
        [path, kind, mode, uid, gid, base.sha256(_stable(path, content))]
        for path, (kind, content, mode, uid, gid) in sorted(files.items())
    ]
    return base.sha256(base.canonical([entries, config.get("config", {})]))


# ---------------------------------------------------------------------------------------------
# Files built from source
# ---------------------------------------------------------------------------------------------


def _below(files: dict, directory: str) -> dict:
    """``{path below directory: (kind, content)}`` of everything that is not a directory."""
    prefix = directory + "/"
    return {
        path[len(prefix) :]: entry[:2]
        for path, entry in files.items()
        if path.startswith(prefix) and entry[0] != "d"
    }


def _named(build: dict, template: str) -> str:
    version = build["accepted"][build["prefix"] + "_VERSION"]
    return template.format(version=version, series=version.rsplit(".", 1)[0])


def sourced_files(build: dict, stage: str, produced: dict, context: dict) -> dict:
    """``{path: (kind, content)}`` that ``stage`` must hold because of this source build.

    ``produced`` are the files of the source stage, read from its own archive; ``context`` the
    Git blobs that stage copies. Later stages must hold byte-identical copies.
    """

    def refuse(reason):
        refuse_build(build, reason)

    if stage != build["stage"]:
        expected = {}
        for source, target in build["copies"].get(stage, []):
            copied = _below(produced, source)
            if not copied:
                refuse("nothing_copied")
            expected.update({f"{target}/{p}": entry for p, entry in copied.items()})
        return expected
    output = _below(produced, build["output"])
    runtime = _below(produced, build["runtime"])
    if sorted(runtime) != sorted(_named(build, n) for n in build["runtime_files"]):
        refuse("runtime_files")
    if any(output.get(path) != entry for path, entry in runtime.items()):
        refuse("runtime_not_from_output")
    for path, (kind, content) in output.items():
        if kind == "l" and (b"/" in content or not content):
            refuse("output_link")
    expected = {build["context"] + p: ("f", body) for p, body in context.items()}
    expected.update({f"{build['output']}/{p}": e for p, e in output.items()})
    expected.update({f"{build['runtime']}/{p}": e for p, e in runtime.items()})
    return expected


def refuse_build(build: dict, reason: str):
    refuse(f"source_build:{build['name']}:{reason}")


def check_built(build: dict, files: dict, config: dict, packages: list) -> dict:
    """What the released image must say about, and hold of, one source build."""
    names = {p["name"] for p in packages}
    if names & set(build["forbidden_packages"]):
        refuse_build(build, "distribution_package")
    pin, prefix = build["accepted"], build["prefix"]
    labels = (config.get("config") or {}).get("Labels") or {}
    if labels.get(build["version_label"]) != pin[prefix + "_VERSION"]:
        refuse_build(build, "version_label")
    library = "usr/local/" + _named(build, build["library"])
    record = "usr/local/" + build["record"]
    if library not in files or files[library][0] != "f" or record not in files:
        refuse_build(build, "missing")
    said = {}
    for line in files[record][1].decode("utf-8", "replace").splitlines():
        key, _, value = line.partition("=")
        if key in said:
            refuse_build(build, "record")
        said[key] = value
    low = prefix.lower()
    expected = {
        low + "_version": pin[prefix + "_VERSION"],
        low + "_commit": pin[prefix + "_COMMIT"],
        low + "_tree": pin[prefix + "_TREE"],
        low + "_manifest_sha256": pin[prefix + "_MANIFEST_SHA256"],
        low + "_file": library.rsplit("/", 1)[-1],
        low + "_sha256": base.sha256(files[library][1]),
    }
    if any(said.get(key) != value for key, value in expected.items()):
        refuse_build(build, "record")
    return {
        "name": build["name"],
        "version": pin[prefix + "_VERSION"],
        "commit": pin[prefix + "_COMMIT"],
        "tree": pin[prefix + "_TREE"],
        "files_sha256": pin[prefix + "_MANIFEST_SHA256"],
        "library": library,
        "library_sha256": expected[low + "_sha256"],
    }


def inventory_of(files: dict, allowed: dict) -> dict:
    """The installed packages, or a refusal if any file is not accounted for."""
    if DATABASE not in files or WORLD not in files:
        refuse("package_database")
    packages, checksums = read_database(files[DATABASE][1])
    world = sorted(files[WORLD][1].decode("utf-8", "replace").split())
    requested = {re.split(r"[=<>~@]", word)[0] for word in world}
    for package in packages:
        package["requested"] = package["name"] in requested

    outside, changed = [], []
    for path, checksum in sorted(checksums.items()):
        if path not in files:
            refuse("package_file_missing:" + path)
        kind, content = files[path][:2]
        if kind == "d" or not _matches_checksum(content, checksum):
            if path not in allowed["changed"]:
                refuse("package_file_changed:" + path)
            changed.append(
                {"path": path, "sha256": base.sha256(_stable(path, content))}
            )
    sourced = allowed.get("sourced", {})
    for path in sorted(sourced):
        if path in checksums or files.get(path, ("",))[:2] != sourced[path]:
            refuse("source_file_differs:" + path)
    for path, (kind, content, *_) in sorted(files.items()):
        if kind == "d" or path in checksums:
            continue
        if path in sourced:
            value = content if kind == "l" else _stable(path, content)
            outside.append({"path": path, "sha256": base.sha256(value)})
            continue
        if kind == "l":
            # busybox installs its applets as links; a link is accepted only to a packaged file.
            target = posixpath.join(
                posixpath.dirname("/" + path), content.decode("utf-8")
            )
            if posixpath.normpath(target).lstrip("/") not in checksums:
                refuse("unpackaged_link:" + path)
            continue
        named = path in allowed["unpackaged"]
        if not named and not any(path.startswith(p) for p in allowed["prefixes"]):
            refuse("unpackaged_file:" + path)
        outside.append({"path": path, "sha256": base.sha256(_stable(path, content))})
    return {
        "packages": packages,
        "requested": world,
        "repositories": files.get("etc/apk/repositories", ("f", b""))[1]
        .decode()
        .split(),
        "files_outside_packages": outside,
        "files_changed_from_packages": changed,
    }


def image_record(
    archive: Path,
    rule: dict,
    stage: str,
    commit: str,
    line: int,
    sources: list[tuple] = (),
) -> dict:
    """``sources`` are ``(build, source stage files, context blobs)``."""
    digest, config, files = read_archive(archive)
    stage_rule = rule["stages"][stage]
    allowed = {
        "unpackaged": set(rule["unpackaged"]) | set(stage_rule.get("unpackaged", [])),
        "changed": set(rule["changed"]),
        "prefixes": stage_rule.get("prefixes", []),
    }
    for build, produced, context in sources:
        allowed.setdefault("sourced", {}).update(
            sourced_files(build, stage, produced, context)
        )
    if not stage:
        labels = (config.get("config") or {}).get("Labels") or {}
        if labels.get(rule["source_label"]) != commit:
            refuse("image_not_from_commit")
    platform = f"{config.get('os')}/{config.get('architecture')}"
    if platform != rule["platform"]:
        refuse("image_platform")
    record = {
        "name": rule["name"],
        "stage": stage,
        "released": not stage,
        "dockerfile_line": line,
        "platform": platform,
        "archive": f"{IMAGE_DIRECTORY}/{rule['name']}.{stage or 'final'}.oci.tar",
        "digest": digest,
        "content_digest": content_digest(files, config),
    }
    record.update(inventory_of(files, allowed))
    record["source_builds"] = [
        check_built(build, files, config, record["packages"])
        for build, _, _ in sources
        if not stage
    ]
    if any(
        p["name"] in build["forbidden_packages"]
        for build, _, _ in sources
        for p in record["packages"]
    ):
        refuse("source_build:distribution_package")
    return record


def image_records(
    repository: Path, commit: str, rule: dict, directory: Path, lines: dict
) -> list[dict]:
    """The records of every stage of one image, from its archives."""

    def archive(stage):
        return directory / f"{rule['name']}.{stage or 'final'}.oci.tar"

    tree = base.commit_tree(repository, commit)
    sources = []
    for build in rule["source_builds"]:
        prefix = rule["context"].rstrip("/") + "/" + build["context"]
        own = {p: o for p, (_, o) in tree.items() if p.startswith(prefix)}
        blobs = base.read_blobs(repository, list(own.values()))
        context = {p[len(prefix) :]: blobs[o] for p, o in own.items()}
        sources.append((build, read_archive(archive(build["stage"]))[2], context))
    return [
        image_record(
            archive(stage), rule, stage, commit, lines.get(stage, 0), sources
        )
        for stage in sorted(rule["stages"])
    ]


def check_declared(document: dict, images: list[dict], repository: Path) -> None:
    """Every apk dependency the sources declare must be installed in the stage that declares it.

    The stage is found by name. A declared locator counts logical lines and BuildKit's stage lines
    count physical ones, so the two numbers are not compared.
    """
    commit = document["source"]["commit"]
    tree = base.commit_tree(repository, commit)
    for rule in required_images(tree):
        object_id = tree[rule["dockerfile"]][1]
        text = base.read_blobs(repository, [object_id])[object_id].decode("utf-8")
        stages = base.docker_stages(text)
        stage_of = {}
        for position, (name, instructions) in enumerate(stages):
            own_name = "" if position == len(stages) - 1 else name
            stage_of.update({number: own_name for number, _ in instructions})
        own = {i["stage"]: i for i in images if i["name"] == rule["name"]}
        for item in document["dependencies"]:
            if item["ecosystem"] != "apk" or item["source_file"] != rule["dockerfile"]:
                continue
            line = int(item["locator"].rsplit("-", 1)[-1])
            if stage_of.get(line) not in own:
                refuse("declared_outside_stages")
            stage = own[stage_of[line]]
            installed = {p["name"]: p["version"] for p in stage["packages"]}
            name, version = item["name"].split("@")[0], item.get("version")
            if name not in installed or (version and installed[name] != version):
                refuse("declared_not_installed:" + name)


# ---------------------------------------------------------------------------------------------
# Building from the commit
# ---------------------------------------------------------------------------------------------


def docker(
    arguments: list[str], environment: dict | None = None, quiet: bool = False
) -> str:
    try:
        done = subprocess.run(
            ["docker", "buildx", *arguments],
            capture_output=True,
            text=True,
            env={**os.environ, **(environment or {})},
            check=False,
        )
    except OSError:
        refuse("docker_unavailable")
    if done.returncode:
        if not quiet:
            print(done.stderr[-4000:], file=sys.stderr)
        refuse("docker_failed:" + arguments[0])
    return done.stdout


def builder(pinned: str) -> str:
    """A container builder with exactly this BuildKit; created once."""
    name = "kliper-release-" + pinned.rsplit(":", 1)[-1][:12]
    try:
        described = docker(["inspect", name], quiet=True)
    except base.Failure:
        docker(
            ["create", "--name", name, "--driver", "docker-container"]
            + ["--driver-opt", "image=" + pinned]
        )
        described = docker(["inspect", name])
    # A builder of this name that someone made otherwise is not used.
    if f'image="{pinned}"' not in described:
        refuse("builder_is_not_the_pinned_one")
    return name


def build(
    repository: Path, commit: str, rule: dict, pinned: str, destination: Path
) -> dict:
    """Build every stage of one image into ``destination``; return ``{stage: Dockerfile line}``."""
    tree = base.commit_tree(repository, commit)
    prefix = rule["context"].rstrip("/") + "/"
    selected = {path: entry for path, entry in tree.items() if path.startswith(prefix)}
    blobs = base.read_blobs(
        repository, [object_id for _, object_id in selected.values()]
    )
    epoch = base.git(repository, "show", "-s", "--format=%ct", commit).decode().strip()
    with tempfile.TemporaryDirectory() as directory:
        context = Path(directory)
        for path, (mode, object_id) in selected.items():
            target = context / path[len(prefix) :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(blobs[object_id])
            target.chmod(0o755 if mode == "100755" else 0o644)
        dockerfile = context / rule["dockerfile"][len(prefix) :]
        common = ["build", "--builder", builder(pinned), "--platform", rule["platform"]]
        common += ["--provenance=false", "--sbom=false", "-f", str(dockerfile)]
        common += ["--build-arg", f"{rule['source_argument']}={commit}"]
        # BuildKit, not this tool, says which stages the Dockerfile has.
        listed = json.loads(
            docker([*common, "--call=targets,format=json", str(context)])
        )
        stages = {}
        for target in listed["targets"]:
            name = "" if target.get("default") else target.get("name", "")
            if (not target.get("default") and not name) or name in stages:
                refuse("image_stage_without_name")
            stages[name] = target["location"]["ranges"][0]["start"]["line"]
        if sorted(stages) != sorted(rule["stages"]):
            refuse("image_stages_differ_from_rules")
        for stage in sorted(stages):
            output = destination / f"{rule['name']}.{stage or 'final'}.oci.tar"
            command = [*common, "--no-cache", "--output"]
            command.append(f"type=oci,dest={output},rewrite-timestamp=true")
            if stage:
                command += ["--target", stage]
            docker([*command, str(context)], {"SOURCE_DATE_EPOCH": epoch})
    return stages


def build_records(repository: Path, commit: str, destination: Path) -> list[dict]:
    pinned = rules()["buildkit"]
    records = []
    for rule in required_images(base.commit_tree(repository, commit)):
        stages = build(repository, commit, rule, pinned, destination)
        records += image_records(repository, commit, rule, destination, stages)
    return records


def document_for(
    repository: Path, commit: str, data: bytes, images: list[dict]
) -> dict:
    return {
        "schema_version": 1,
        "generator": {
            "tool_sha256": base.sha256(base._read(Path(base.__file__))),
            "inventory_sha256": base.sha256(base._read(Path(__file__))),
            "rules_sha256": base.sha256(base._read(base.RULES_FILE)),
        },
        "source": {
            "commit": commit,
            "tree": base.git(repository, "rev-parse", commit + "^{tree}")
            .decode()
            .strip(),
        },
        "manifest_sha256": base.sha256(data),
        "buildkit": rules()["buildkit"],
        "images": images,
    }


def create(
    repository: Path, commit: str, output: Path, artifacts: Path | None = None
) -> bytes:
    """Write manifest.json, the image archives and installed.json; nothing if anything fails."""
    base.check_output(output, artifacts)
    images_target = output / IMAGE_DIRECTORY
    if images_target.is_symlink() or (
        images_target.exists() and not images_target.is_dir()
    ):
        refuse("output_unusable")
    data = base.generate(repository, commit, artifacts)
    if not required_images(base.commit_tree(repository, commit)):
        refuse("no_image_to_inventory")
    with tempfile.TemporaryDirectory(dir=output, prefix=".building-") as staging:
        records = build_records(repository, commit, Path(staging))
        check_declared(json.loads(data), records, repository)
        installed = base.canonical(document_for(repository, commit, data, records))
        try:
            # A new run must never leave an older inventory next to new images.
            for name in (INSTALLED_NAME, INSTALLED_NAME + ".sha256"):
                (output / name).unlink(missing_ok=True)
            images_target.mkdir(exist_ok=True)
            for archive in sorted(Path(staging).iterdir()):
                os.replace(archive, images_target / archive.name)
        except OSError:
            refuse("output_write")
    base.write_output(output, data)
    try:
        base._replace_atomically(output / INSTALLED_NAME, installed)
        checksum = f"{base.sha256(installed)}  {INSTALLED_NAME}\n".encode("ascii")
        base._replace_atomically(output / (INSTALLED_NAME + ".sha256"), checksum)
    except OSError:
        refuse("output_write")
    return data


def verify(repository: Path, directory: Path, data: bytes, rebuild: bool) -> None:
    """Check installed.json against its archives, the manifest and, by default, a new build."""
    path = directory / INSTALLED_NAME
    if not path.exists():
        raise base.Failure(base.EXIT_BLOCKED, "installed_inventory_missing")
    installed = base._read(path)
    checksum = base._read(directory / (INSTALLED_NAME + ".sha256"))
    document = base.parse_json(installed)
    shape = {
        "schema_version",
        "generator",
        "source",
        "manifest_sha256",
        "buildkit",
        "images",
    }
    if (
        type(document) is not dict
        or set(document) != shape
        or base.canonical(document) != installed
    ):
        raise base.Failure(base.EXIT_INVALID, "installed_inventory_invalid")

    manifest = json.loads(data)
    commit = manifest["source"]["commit"]
    # The stage lines are BuildKit's; a rebuild proves them, the archives are checked either way.
    lines = {}
    for image in document["images"] if type(document["images"]) is list else []:
        if type(image) is dict and type(image.get("dockerfile_line")) is int:
            lines[(image.get("name"), image.get("stage"))] = image["dockerfile_line"]
    records = []
    for rule in required_images(base.commit_tree(repository, commit)):
        own = {stage: lines.get((rule["name"], stage), 0) for stage in rule["stages"]}
        images = directory / IMAGE_DIRECTORY
        records += image_records(repository, commit, rule, images, own)
    check_declared(manifest, records, repository)

    wrong = []
    if checksum != f"{base.sha256(installed)}  {INSTALLED_NAME}\n".encode("ascii"):
        wrong.append("inventory_sidecar")
    if base.canonical(document_for(repository, commit, data, records)) != installed:
        wrong.append("inventory_mismatch")
    if wrong:
        raise base.Failure(base.EXIT_MISMATCH, ",".join(wrong))
    if not rebuild:
        print(
            "note: not rebuilt; images are not proven to come from this commit",
            file=sys.stderr,
        )
        return
    with tempfile.TemporaryDirectory() as staging:
        again = build_records(repository, commit, Path(staging))

    def comparable(items):
        return [{k: v for k, v in item.items() if k != "digest"} for item in items]

    if comparable(again) != comparable(records):
        raise base.Failure(base.EXIT_MISMATCH, "rebuild_differs")
    if [r["digest"] for r in again] != [r["digest"] for r in records]:
        print(
            "note: rebuilt with identical content but another digest", file=sys.stderr
        )
