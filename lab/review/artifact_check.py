"""Offline artifact evidence. Layers are read as data. Nothing is executed, installed or approved.

Accepted input is an OCI image layout (``oci-layout``, ``index.json``, ``blobs/sha256``), including
nested index descriptors. The legacy ``docker save`` archive (top-level ``manifest.json``) is refused:
convert it first, for example with ``docker buildx build --output type=oci,dest=image.tar`` from the
same source, or ``skopeo copy docker-archive:IN oci:DIR:TAG``.
"""

from dataclasses import dataclass
import errno
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import sys
import tarfile

INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
DOCKER_INDEX = "application/vnd.docker.distribution.manifest.list.v2+json"
DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
MAX_DEPTH = 4
MAX_LINKS = 40
PSEUDO = ("proc", "sys", "dev", "run")  # targets that may dangle inside a static rootfs
LIB_DIRS = ("lib", "usr/local/lib", "usr/lib")
MOUNT_POINTS = ("config", "output")
# libsrt is built from pinned upstream source into /usr/local (gateway/libsrt/pin.env, GATEWAY-SEC-1): it is
# not an apk package. These values are repeated here on purpose, so the verifier does not trust the source tree
# it checks; control_plane/tests/test_artifact_check.py fails if they drift from pin.env.
LIBSRT_PIN = {
    "libsrt_version": "1.5.7",
    "libsrt_commit": "899348d8318eb9a3c5a5b6ec43c4a1114288773a",
    "libsrt_tree": "95b14102dbc108629a4e6f0edfbb9e67ced984bb",
    "libsrt_manifest_sha256": "b9f02b8c959fc14a350e6918c5346abe24274e6c26682c26c78517e303b99ea1",
}
LIBSRT_DIR = "usr/local/lib"
LIBSRT_RECORD = "usr/local/share/kliper/libsrt-build.txt"
# Packages the runtime stage installs by exact version (gateway/Dockerfile, Alpine 3.24.4).
APK_PINNED = {
    "jansson": "2.15.0-r0",
    "libcrypto3": "3.5.10-r0",
    "libstdc++": "15.2.0-r5",
    "libgcc": "15.2.0-r5",
}
DOCKER_SAVE = (
    "docker save archive refused. Convert it to an OCI layout from the same source: "
    "docker buildx build --output type=oci,dest=image.tar, or skopeo copy docker-archive:IN oci:DIR:TAG"
)


def digest(path):
    """Stream a SHA-256 digest of one regular file."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("regular file required")
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def descriptor(layout, desc):
    """Verify content, algorithm and length before parsing."""
    name = desc["digest"]
    if not re.fullmatch("sha256:[0-9a-f]{64}", name):
        raise ValueError("unexpected digest")
    path = layout / "blobs" / "sha256" / name[7:]
    if path.stat().st_size != desc["size"] or digest(path) != name[7:]:
        raise ValueError("OCI digest or size mismatch")
    return path


def read_json(layout, desc):
    return json.loads(descriptor(layout, desc).read_bytes())


# ---------------------------------------------------------------- layout and index


def open_layout(layout):
    """Require an OCI layout. Distinguish and refuse the docker save format."""
    if (layout / "manifest.json").exists() or (layout / "repositories").exists():
        raise ValueError(DOCKER_SAVE)
    try:
        marker = json.loads((layout / "oci-layout").read_text())
    except (OSError, ValueError):
        raise ValueError("not an OCI layout: oci-layout missing") from None
    if marker.get("imageLayoutVersion") != "1.0.0":
        raise ValueError("unsupported OCI layout version")
    return json.loads((layout / "index.json").read_text())


def leaves(layout, index, depth=0, inherited=None):
    """Yield image manifest descriptors from nested indexes, with the platform naming them."""
    if depth > MAX_DEPTH:
        raise ValueError("index nesting too deep")
    for entry in index["manifests"]:
        platform = entry.get("platform") or inherited
        kind = entry.get("mediaType")
        if kind in (INDEX, DOCKER_INDEX):
            yield from leaves(layout, read_json(layout, entry), depth + 1, platform)
        elif kind in (MANIFEST, DOCKER_MANIFEST):
            yield entry, platform or {}
        else:
            raise ValueError("unexpected descriptor type")


def select(layout):
    """Exactly one linux/amd64 image. Attestation manifests are returned separately."""
    images, attestations = [], []
    for entry, platform in leaves(layout, open_layout(layout)):
        ref = (entry.get("annotations") or {}).get("vnd.docker.reference.type")
        if ref == "attestation-manifest" or platform.get("architecture") == "unknown":
            attestations.append(entry)
        elif platform.get("os") == "linux" and platform.get("architecture") == "amd64":
            images.append(entry)
    if len(images) != 1:
        raise ValueError("exactly one linux/amd64 manifest required")
    descriptor(
        layout, images[0]
    )  # other platforms may be absent from an offline export
    present = []
    for entry in attestations:
        name = entry["digest"]
        if (layout / "blobs" / "sha256" / name[7:]).exists():
            descriptor(layout, entry)
            present.append(entry)
    return images[0], present


def provenance(layout, image, attestations):
    """Report what the layout itself proves about origin. Absence is reported, never assumed."""
    found = []
    for entry in attestations:
        ann = entry.get("annotations") or {}
        if ann.get("vnd.docker.reference.digest") not in (None, image["digest"]):
            continue
        for layer in read_json(layout, entry).get("layers", []):
            if "in-toto" not in layer.get("mediaType", ""):
                continue
            statement = read_json(layout, layer)
            predicate = statement.get("predicate", {})
            found.append(
                dict(
                    predicate_type=statement.get("predicateType"),
                    materials=[m.get("uri") for m in predicate.get("materials", [])],
                    builder=(predicate.get("builder") or {}).get("id"),
                )
            )
    return dict(attested=bool(found), statements=found)


# ---------------------------------------------------------------- virtual root filesystem


@dataclass
class Entry:
    kind: str  # f, d, l
    mode: int  # st_mode, type bits included
    uid: int
    gid: int
    attrs: dict
    content: str | None  # sha256 for f, target for l
    source: tuple | None = None  # (layer blob, member name) for later reads


def clean(name):
    """Normalise a tar name inside the virtual root. Reject traversal."""
    parts = [p for p in PurePosixPath(name).parts if p not in ("/", ".")]
    if ".." in parts:
        raise ValueError("path traversal in layer")
    return "/".join(parts)


def xattrs(member):
    prefix = "SCHILY.xattr."
    return {
        k[len(prefix) :]: v.encode("utf-8", "surrogateescape").hex()
        for k, v in member.pax_headers.items()
        if k.startswith(prefix)
    }


def open_layer(path):
    raw = Path(path).read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    elif raw[:4] == b"\x28\xb5\x2f\xfd":
        raise ValueError("zstd layers are not supported")
    return tarfile.open(fileobj=io.BytesIO(raw))


class Rootfs:
    """The union of layers with whiteout semantics, held as metadata only."""

    def __init__(self):
        self.entries = {}

    def drop(self, path, keep_self=False):
        for name in [
            n
            for n in self.entries
            if n.startswith(path + "/") or (n == path and not keep_self)
        ]:
            del self.entries[name]

    def apply(self, blob):
        with open_layer(blob) as tar:
            members = tar.getmembers()
            for member in members:  # whiteouts act on lower layers only
                path = clean(member.name)
                base = os.path.basename(path)
                parent = os.path.dirname(path)
                if base == ".wh..wh..opq":
                    self.drop(parent, keep_self=True)
                elif base.startswith(".wh."):
                    self.drop((parent + "/" if parent else "") + base[4:])
            added = {}
            for member in members:
                path = clean(member.name)
                if not path or os.path.basename(path).startswith(".wh."):
                    continue
                added[path] = self.entry(tar, member, blob, added)
            for path, entry in added.items():
                old = self.entries.get(path)
                if old and old.kind == "d" and entry.kind != "d":
                    self.drop(path, keep_self=True)
                self.entries[path] = entry

    def entry(self, tar, member, blob, added):
        common = (member.uid, member.gid, xattrs(member))
        perm = member.mode & 0o7777
        if member.isdir():
            return Entry("d", stat.S_IFDIR | perm, *common, None)
        if member.issym():
            return Entry("l", stat.S_IFLNK | 0o777, *common, member.linkname)
        if member.islnk():
            origin = added.get(clean(member.linkname)) or self.entries.get(
                clean(member.linkname)
            )
            if not origin or origin.kind != "f":
                raise ValueError("hard link to a missing file")
            return Entry("f", origin.mode, *common, origin.content, origin.source)
        if member.isreg():
            sha = hashlib.sha256()
            source = tar.extractfile(member)
            for chunk in iter(lambda: source.read(1 << 20), b""):
                sha.update(chunk)
            return Entry(
                "f",
                stat.S_IFREG | perm,
                *common,
                sha.hexdigest(),
                (str(blob), member.name),
            )
        raise ValueError("unexpected inode")

    def read(self, path):
        """Read one regular file through its recorded (layer, member) source."""
        blob, name = self.entries[path].source
        with open_layer(blob) as tar:
            return tar.extractfile(tar.getmember(name)).read()

    def resolve(self, path, follow_last=True):
        """Resolve inside the rootfs. Absolute links are relative to this root, never the host."""
        todo = [p for p in path.split("/") if p]
        done, hops = [], 0
        while todo:
            part = todo.pop(0)
            if part == ".":
                continue
            if part == "..":
                if not done:
                    raise ValueError("outside root")
                done.pop()
                continue
            current = "/".join(done + [part])
            entry = self.entries.get(current)
            if entry and entry.kind == "l" and (todo or follow_last):
                hops += 1
                if hops > MAX_LINKS:
                    raise ValueError("link cycle")
                if entry.content.startswith("/"):
                    done = []
                todo = [p for p in entry.content.split("/") if p] + todo
                continue
            done.append(part)
        return "/".join(done)

    def check_links(self):
        """Links resolve inside the root, or dangle only into a pseudo filesystem."""
        pseudo = []
        for path, entry in sorted(self.entries.items()):
            if entry.kind != "l":
                continue
            final = self.resolve(path)
            if final and final not in self.entries:
                if final.split("/")[0] not in PSEUDO:
                    raise ValueError("dangling link")
                pseudo.append(path)
        return pseudo

    def check_parents(self):
        for path in self.entries:
            parent = os.path.dirname(path)
            if parent and (
                parent not in self.entries or self.entries[parent].kind != "d"
            ):
                raise ValueError("orphan path")

    def records(self):
        return [
            [p, e.mode, e.uid, e.gid, e.attrs, e.content]
            for p, e in self.entries.items()
        ]


# ---------------------------------------------------------------- inventory and policy


def canonical(records):
    """Hash sorted metadata. One function covers a layer model and an extracted tree."""
    h = hashlib.sha256()
    for record in sorted(records, key=lambda r: os.fsencode(r[0])):
        h.update(json.dumps(record, sort_keys=True).encode() + b"\n")
    return h.hexdigest()


def policy(records, *, writable=True):
    """Reject capabilities and setuid or setgid regular files, and optionally writable executables."""
    setgid = []
    for path, mode, _, _, attrs, _ in records:
        if "security.capability" in attrs:
            raise ValueError("capability")
        if stat.S_ISREG(mode) and mode & 0o6000:
            raise ValueError("privileged regular file")
        if writable and stat.S_ISREG(mode) and mode & 0o111 and mode & 0o022:
            raise ValueError("privileged or writable executable")
        if stat.S_ISDIR(mode) and mode & 0o2000:
            setgid.append(path)
    return setgid


def disk_attrs(path):
    """Mounted SquashFS without an xattr table answers ENOTSUP: it can hold no attributes."""
    try:
        names = os.listxattr(path, follow_symlinks=False)
    except OSError as error:
        if error.errno != errno.ENOTSUP:
            raise
        return {}
    return {
        name: os.getxattr(path, name, follow_symlinks=False).hex() for name in names
    }


def disk_records(root):
    """Walk an extracted tree without following links."""
    records = []

    def visit(directory):
        with os.scandir(directory) as scan:
            for item in sorted(scan, key=lambda i: os.fsencode(i.name)):
                path = Path(item.path)
                st = path.lstat()
                mode = st.st_mode
                attrs = disk_attrs(path)
                if stat.S_ISREG(mode):
                    content = digest(path)
                elif stat.S_ISLNK(mode):
                    content = os.readlink(path)
                elif stat.S_ISDIR(mode):
                    content = None
                else:
                    raise ValueError("unexpected inode")
                records.append(
                    [
                        str(path.relative_to(root)),
                        mode,
                        st.st_uid,
                        st.st_gid,
                        attrs,
                        content,
                    ]
                )
                if stat.S_ISDIR(mode):
                    visit(item.path)

    visit(root)
    return records


def inventory(root):
    """Hash an extracted tree. Links are interpreted inside it, never against the host."""
    model = Rootfs()
    for path, mode, uid, gid, attrs, content in disk_records(root):
        kind = "d" if stat.S_ISDIR(mode) else "l" if stat.S_ISLNK(mode) else "f"
        model.entries[path] = Entry(kind, mode, uid, gid, attrs, content)
    policy(model.records())
    model.check_links()
    return canonical(model.records())


# ---------------------------------------------------------------- ELF


def elf_info(data):
    """Interpreter and needed libraries of a little-endian ELF64, without readelf."""
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise ValueError("ELF64 little-endian required")
    (phoff,) = struct.unpack_from("<Q", data, 0x20)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x36)
    interp, dynamic, loads = None, None, []
    for i in range(phnum):
        p_type, _, off, vaddr, _, filesz, _, _ = struct.unpack_from(
            "<IIQQQQQQ", data, phoff + i * phentsize
        )
        if p_type == 3:
            interp = data[off : off + filesz].split(b"\0")[0].decode()
        elif p_type == 2:
            dynamic = (off, filesz)
        elif p_type == 1:
            loads.append((vaddr, off, filesz))
    needed, rpath = [], []
    if dynamic:
        entries = []
        for pos in range(dynamic[0], dynamic[0] + dynamic[1], 16):
            tag, value = struct.unpack_from("<qQ", data, pos)
            if tag == 0:
                break
            entries.append((tag, value))

        def offset(vaddr):
            for base, off, size in loads:
                if base <= vaddr < base + size:
                    return vaddr - base + off
            raise ValueError("bad dynamic table")

        strtab = offset(next(v for t, v in entries if t == 5))
        for tag, value in entries:
            if tag in (1, 15, 29):
                name = data[strtab + value :].split(b"\0")[0].decode()
                (needed if tag == 1 else rpath).append(name)
    return dict(interp=interp, needed=needed, rpath=rpath)


def closure(model, path):
    """Resolve every needed library inside the rootfs, recursively."""
    seen, queue = {}, [path]
    while queue:
        info = elf_info(model.read(queue.pop()))
        if info["rpath"]:
            raise ValueError("RPATH or RUNPATH present")
        for name in info["needed"]:
            if name in seen:
                continue
            for directory in LIB_DIRS:
                final = model.resolve(f"{directory}/{name}")
                if final in model.entries and model.entries[final].kind == "f":
                    seen[name] = final
                    queue.append(final)
                    break
            else:
                raise ValueError("needed library absent")
    return seen


def apk_versions(model):
    """Installed package versions from the apk database inside the image."""
    text = model.read(model.resolve("lib/apk/db/installed")).decode()
    result, name = {}, None
    for line in text.splitlines():
        if line.startswith("P:"):
            name = line[2:]
        elif line.startswith("V:") and name:
            result[name] = line[2:]
    return result


# ---------------------------------------------------------------- libsrt


def libsrt_evidence(model, versions, libs):
    """The libsrt that the gateway loads is the pinned source build, and no other libsrt is in the image.

    Refuses: a distribution package named libsrt, any libsrt file outside /usr/local/lib (musl would search
    /lib first), a build record that differs from the pin, or a record whose hash is not the loaded file's.
    """
    if any(name.startswith("libsrt") or name.startswith("srt") for name in versions):
        raise ValueError("a distribution libsrt package is installed")
    stray = sorted(
        path
        for path, entry in model.entries.items()
        if entry.kind in ("f", "l")
        and re.fullmatch(r"libsrt.*\.(so(\..*)?|a)", PurePosixPath(path).name)
        and str(PurePosixPath(path).parent) != LIBSRT_DIR
    )
    if stray:
        raise ValueError(f"libsrt outside {LIBSRT_DIR}: {stray[0]}")
    loaded = libs.get("libsrt.so.1.5")
    if loaded is None or str(PurePosixPath(loaded).parent) != LIBSRT_DIR:
        raise ValueError("the loaded libsrt is not the source build")
    record_path = model.resolve(LIBSRT_RECORD)
    if record_path not in model.entries or model.entries[record_path].kind != "f":
        raise ValueError("libsrt build record missing")
    record = {}
    for line in model.read(record_path).decode().splitlines():
        key, _, value = line.partition("=")
        record[key] = value
    for key, expected in LIBSRT_PIN.items():
        if record.get(key) != expected:
            raise ValueError(f"libsrt build record differs from the pin: {key}")
    if PurePosixPath(loaded).name != record.get("libsrt_file") or model.entries[
        loaded
    ].content != record.get("libsrt_sha256"):
        raise ValueError("libsrt build record does not describe the loaded file")
    return {
        **{k: record[k] for k in LIBSRT_PIN},
        "file": loaded,
        "sha256": model.entries[loaded].content,
    }


# ---------------------------------------------------------------- evidence


def build_model(layout):
    """Layers into a rootfs model, with the image configuration."""
    image, attestations = select(layout)
    manifest = read_json(layout, image)
    config = read_json(layout, manifest["config"])
    model = Rootfs()
    for layer in manifest["layers"]:
        model.apply(descriptor(layout, layer))
    model.check_parents()
    return image, manifest, config, model, attestations


def derive_runtime(model, owner=(0, 0)):
    """Derive the runtime rootfs: add empty mount points, clear group and other write on executables.

    Every normalisation is recorded in the second value. Privileged files are never repaired here.
    """
    derived = Rootfs()
    derived.entries = {
        p: Entry(e.kind, e.mode, e.uid, e.gid, dict(e.attrs), e.content, e.source)
        for p, e in model.entries.items()
    }
    normalized = []
    for path, entry in sorted(derived.entries.items()):
        if entry.kind == "f" and entry.mode & 0o111 and entry.mode & 0o022:
            normalized.append(
                [path, oct(entry.mode & 0o7777), oct(entry.mode & ~0o022 & 0o7777)]
            )
            entry.mode &= ~0o022
    for name in MOUNT_POINTS:
        if name in derived.entries:
            raise ValueError("mount point already present")
        derived.entries[name] = Entry("d", stat.S_IFDIR | 0o755, *owner, {}, None)
    policy(derived.records())
    return derived, normalized


def evidence(layout, source):
    """Everything one build can show. Approval and signing stay external."""
    if not re.fullmatch("[0-9a-f]{40}", source):
        raise ValueError("accepted source SHA required")
    image, manifest, config, model, attestations = build_model(layout)
    labels = config["config"].get("Labels") or {}
    if (
        labels.get("io.kliper.source-sha") != source
        or labels.get("io.kliper.test-hooks") != "0"
    ):
        raise ValueError("untrusted labels")
    setgid = policy(model.records(), writable=False)
    pseudo = model.check_links()
    elf_path = model.resolve("usr/local/bin/kliper-gateway")
    elf = model.entries[elf_path]
    if elf.kind != "f" or elf.uid != 0 or not elf.mode & 0o111:
        raise ValueError("untrusted executable")
    info = elf_info(model.read(elf_path))
    libs = closure(model, elf_path)
    if info["interp"] != "/lib/ld-musl-x86_64.so.1":
        raise ValueError("musl loader required")
    if not {"libsrt.so.1.5", "libjansson.so.4"} <= set(info["needed"]):
        raise ValueError("libsrt or jansson missing")
    versions = apk_versions(model)
    for name, expected in APK_PINNED.items():
        if versions.get(name) != expected:
            raise ValueError(f"unexpected library version: {name}")
    libsrt = libsrt_evidence(model, versions, libs)
    derived, normalized = derive_runtime(model)
    return dict(
        source=source,
        manifest=image["digest"],
        config=manifest["config"]["digest"],
        layers=[x["digest"] for x in manifest["layers"]],
        provenance=provenance(layout, image, attestations),
        image_rootfs=canonical(model.records()),
        runtime_rootfs=canonical(derived.records()),
        elf=elf.content,
        interpreter=info["interp"],
        needed=info["needed"],
        libraries={n: derived.entries[p].content for n, p in sorted(libs.items())},
        apk={k: versions[k] for k in ("musl", *APK_PINNED) if k in versions},
        libsrt=libsrt,
        mount_points=list(MOUNT_POINTS),
        normalized_modes=normalized,
        setgid_directories=setgid,
        pseudo_links=pseudo,
        owned_by_image_user=sorted(
            p for p, e in model.entries.items() if e.uid == 20051 or e.gid == 20051
        ),
    )


def candidate(layout, second, media_layout, source, pinned=None):
    """Two independent builds must agree on rootfs and ELF. The decision stays NO-GO."""
    if layout.resolve() == second.resolve():
        raise ValueError("independent layouts required")
    first, other = evidence(layout, source), evidence(second, source)
    for key in ("runtime_rootfs", "image_rootfs", "elf", "libraries", "apk"):
        if first[key] != other[key]:
            raise ValueError(f"independent builds differ: {key}")
    first["independent_manifest"] = other["manifest"]
    first["layers_identical"] = first["layers"] == other["layers"]
    first["mediamtx"] = mediamtx(media_layout, pinned)
    first["decision"] = "NO-GO"
    return first


def mediamtx(layout, pinned=None):
    """Hash the amd64 MediaMTX binary of the pinned upstream image, without running it.

    ``pinned`` is the registry digest named in the compose files. The top descriptor of the
    layout must be exactly that content-addressed index, so the image cannot be substituted.
    """
    top = open_layout(layout)["manifests"]
    if pinned and [e["digest"] for e in top] != [pinned]:
        raise ValueError("layout is not the pinned MediaMTX image")
    image, manifest, config, model, _ = build_model(layout)
    path = model.resolve("mediamtx")
    entry = model.entries[path]
    info = elf_info(model.read(path))
    if entry.kind != "f" or info["interp"] or info["needed"]:
        raise ValueError("static MediaMTX binary required")
    return dict(
        manifest=image["digest"],
        binary_sha256=entry.content,
        mode=oct(entry.mode & 0o7777),
        static=True,
        version_label=(config["config"].get("Labels") or {}).get(
            "org.opencontainers.image.version"
        ),
    )


def materialize(layout, destination, *, chown=True):
    """Write the derived runtime rootfs, as root in the guest. Returns the expected hash."""
    _, _, _, model, _ = build_model(layout)
    owner = (0, 0) if chown else (os.getuid(), os.getgid())
    derived, _ = derive_runtime(model, owner)
    destination = Path(destination)
    destination.mkdir(mode=0o755)
    order = sorted(derived.entries.items(), key=lambda i: (i[0].count("/"), i[0]))
    for path, entry in order:
        target = destination / path
        if entry.kind == "d":
            target.mkdir(exist_ok=True)
        elif entry.kind == "l":
            os.symlink(entry.content, target)
        else:
            target.write_bytes(model.read(path))
        if chown:
            os.chown(target, entry.uid, entry.gid, follow_symlinks=False)
        if entry.kind != "l":
            os.chmod(target, entry.mode & 0o7777)
        for name, value in entry.attrs.items():
            os.setxattr(target, name, bytes.fromhex(value), follow_symlinks=False)
    return canonical(derived.records())


if __name__ == "__main__":
    print(
        json.dumps(
            candidate(*map(Path, sys.argv[1:4]), *sys.argv[4:6]),
            indent=2,
            sort_keys=True,
        )
    )
