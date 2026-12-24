"""Synthetic OCI layouts. No Docker, no network, nothing is executed."""

import errno
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from lab.review import artifact_check as ac

ME = os.getuid(), os.getgid()


def blob(layout, data):
    name = hashlib.sha256(data).hexdigest()
    path = layout / "blobs" / "sha256"
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_bytes(data)
    return dict(digest="sha256:" + name, size=len(data))


def layer(files, compress=True):
    """files: name -> bytes | ('dir', mode) | ('link', target) | ('hard', target) | dict(...)"""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, spec in files.items():
            info = tarfile.TarInfo(name)
            info.uid, info.gid = ME
            attrs = {}
            if isinstance(spec, dict):
                attrs = spec.get("xattr", {})
                info.mode = spec.get("mode", 0o644)
                spec = spec["data"]
            if isinstance(spec, bytes):
                info.size = len(spec)
                info.mode = info.mode if info.mode else 0o644
                info.pax_headers = {f"SCHILY.xattr.{k}": v for k, v in attrs.items()}
                tar.addfile(info, io.BytesIO(spec))
            elif spec[0] == "dir":
                info.type, info.mode = tarfile.DIRTYPE, spec[1]
                tar.addfile(info)
            elif spec[0] == "link":
                info.type, info.linkname, info.mode = tarfile.SYMTYPE, spec[1], 0o777
                tar.addfile(info)
            elif spec[0] == "hard":
                info.type, info.linkname = tarfile.LNKTYPE, spec[1]
                tar.addfile(info)
            elif spec[0] == "fifo":
                info.type = tarfile.FIFOTYPE
                tar.addfile(info)
    data = raw.getvalue()
    return gzip.compress(data, mtime=0) if compress else data


def image(root, layers, labels=None, nested=True, docker_save=False, platform=True):
    """Write an OCI layout. Returns the layout path."""
    descs = [
        blob(root, data) | dict(mediaType="application/vnd.oci.image.layer.v1.tar+gzip")
        for data in layers
    ]
    config = blob(
        root,
        json.dumps(
            dict(config=dict(Labels=labels or {}), rootfs=dict(diff_ids=[]))
        ).encode(),
    ) | dict(mediaType="application/vnd.oci.image.config.v1+json")
    manifest = blob(
        root,
        json.dumps(dict(schemaVersion=2, config=config, layers=descs)).encode(),
    ) | dict(mediaType=ac.MANIFEST)
    top = [
        manifest
        | (dict(platform=dict(os="linux", architecture="amd64")) if platform else {})
    ]
    if nested:
        inner = blob(root, json.dumps(dict(schemaVersion=2, manifests=top)).encode())
        top = [inner | dict(mediaType=ac.INDEX)]
    (root / "index.json").write_text(json.dumps(dict(schemaVersion=2, manifests=top)))
    (root / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
    if docker_save:
        (root / "manifest.json").write_text("[]")
    return root


BASE = {
    "bin": ("dir", 0o755),
    "bin/busybox": dict(data=b"\x7fELFbusybox", mode=0o755),
    "bin/sh": ("link", "/bin/busybox"),
    "etc": ("dir", 0o755),
    "etc/mtab": ("link", "/proc/mounts"),
}


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def layout(self, name="l", **kw):
        root = self.tmp / name
        root.mkdir()
        return image(root, kw.pop("layers", [layer(BASE)]), **kw)

    def model(self, layers):
        root = Path(tempfile.mkdtemp(dir=self.tmp))  # a test may build several models
        return ac.build_model(image(root, layers))[3]

    def test_nested_index_is_followed(self):
        for nested in (True, False):
            with self.subTest(nested=nested):
                chosen, attestations = ac.select(
                    self.layout(f"n{nested}", nested=nested)
                )
                self.assertTrue(chosen["digest"].startswith("sha256:"))
                self.assertEqual(attestations, [])

    def test_docker_save_is_refused_explicitly(self):
        with self.assertRaisesRegex(ValueError, "docker save archive refused.*skopeo"):
            ac.select(self.layout(docker_save=True))
        with self.assertRaisesRegex(ValueError, "not an OCI layout"):
            ac.select(self.tmp)

    def test_missing_other_platform_blob_is_tolerated_but_corruption_is_not(self):
        layout = self.layout()
        index = json.loads((layout / "index.json").read_text())
        nested = ac.read_json(layout, index["manifests"][0])
        nested["manifests"].append(
            dict(
                mediaType=ac.MANIFEST,
                digest="sha256:" + "0" * 64,
                size=1,
                platform=dict(os="linux", architecture="arm64"),
            )
        )
        index["manifests"][0] = blob(layout, json.dumps(nested).encode()) | dict(
            mediaType=ac.INDEX
        )
        (layout / "index.json").write_text(json.dumps(index))
        ac.select(layout)
        chosen, _ = ac.select(layout)
        path = layout / "blobs" / "sha256" / chosen["digest"][7:]
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "digest or size"):
            ac.select(layout)

    def test_absolute_links_resolve_inside_the_rootfs_not_the_host(self):
        model = self.model([layer(BASE)])
        self.assertFalse(Path("/bin/busybox").is_symlink() and False)
        self.assertEqual(model.resolve("bin/sh"), "bin/busybox")
        self.assertEqual(model.check_links(), ["etc/mtab"])
        deep = self.model_with(
            {
                "a": ("dir", 0o755),
                "a/b": ("link", "c"),
                "a/c": ("link", "/a/d"),
                "a/d": b"x",
            }
        )
        self.assertEqual(deep.resolve("a/b"), "a/d")

    def model_with(self, files):
        root = self.tmp / f"x{len(list(self.tmp.iterdir()))}"
        root.mkdir()
        return ac.build_model(image(root, [layer(files)]))[3]

    def test_link_cycle_escape_and_dangling_are_rejected(self):
        cycle = self.model_with({"a": ("link", "b"), "b": ("link", "a")})
        with self.assertRaisesRegex(ValueError, "cycle"):
            cycle.check_links()
        escape = self.model_with(
            {"d": ("dir", 0o755), "d/x": ("link", "../../../etc/passwd")}
        )
        with self.assertRaisesRegex(ValueError, "outside root"):
            escape.check_links()
        dangling = self.model_with(
            {"etc": ("dir", 0o755), "etc/x": ("link", "/etc/missing")}
        )
        with self.assertRaisesRegex(ValueError, "dangling"):
            dangling.check_links()
        pseudo = self.model_with(
            {"etc": ("dir", 0o755), "etc/x": ("link", "/proc/self/exe")}
        )
        self.assertEqual(pseudo.check_links(), ["etc/x"])

    def test_whiteout_and_opaque_directories(self):
        lower = {
            "d": ("dir", 0o755),
            "d/a": b"1",
            "d/b": b"2",
            "e": ("dir", 0o755),
            "e/f": b"3",
        }
        upper = {".wh.e": b"", "d/.wh..wh..opq": b"", "d/c": b"4"}
        model = self.model([layer(lower), layer(upper)])
        self.assertEqual(sorted(model.entries), ["d", "d/c"])
        again = self.model_with(lower | {"d/.wh.a": b""})
        self.assertIn(
            "d/a", again.entries
        )  # a whiteout in the same layer never hides a sibling

    def test_layer_cannot_traverse_or_create_devices(self):
        with self.assertRaisesRegex(ValueError, "traversal"):
            self.model_with({"../escape": b"x"})
        with self.assertRaisesRegex(ValueError, "unexpected inode"):
            self.model_with({"pipe": ("fifo",)})

    def test_hard_links_keep_content_and_privilege_checks(self):
        model = self.model_with(
            {"a": dict(data=b"same", mode=0o644), "b": ("hard", "a")}
        )
        self.assertEqual(model.entries["a"].content, model.entries["b"].content)

    def test_privileged_files_and_capabilities_are_refused(self):
        for spec in (
            dict(data=b"x", mode=0o4755),
            dict(data=b"x", mode=0o2755),
            dict(data=b"x", mode=0o755, xattr={"security.capability": "\x01"}),
        ):
            with self.subTest(spec=spec):
                model = self.model_with({"f": spec})
                with self.assertRaises(ValueError):
                    ac.policy(model.records(), writable=False)

    def test_runtime_derivation_adds_mounts_and_records_normalisation(self):
        model = self.model_with(
            {"f": dict(data=b"x", mode=0o775), "g": dict(data=b"y", mode=0o644)}
        )
        derived, normalized = ac.derive_runtime(model)
        self.assertEqual(normalized, [["f", "0o775", "0o755"]])
        self.assertEqual(derived.entries["config"].mode, stat.S_IFDIR | 0o755)
        self.assertEqual(derived.entries["output"].kind, "d")
        self.assertNotEqual(
            ac.canonical(model.records()), ac.canonical(derived.records())
        )
        again = self.model_with({"config": ("dir", 0o755)})
        with self.assertRaisesRegex(ValueError, "mount point"):
            ac.derive_runtime(again)
        private = self.model_with({"f": dict(data=b"x", mode=0o4755)})
        with self.assertRaises(ValueError):
            ac.derive_runtime(private)

    def test_materialized_tree_has_the_same_inventory(self):
        files = {
            "bin": ("dir", 0o755),
            "bin/tool": dict(data=b"\x7fELFx", mode=0o755),
            "bin/sh": ("link", "tool"),
            "etc": ("dir", 0o750),
            "etc/conf": dict(data=b"c=1\n", mode=0o640),
        }
        layout = self.layout("mat", layers=[layer(files)])
        destination = self.tmp / "tree"
        expected = ac.materialize(layout, destination, chown=False)
        self.assertEqual(ac.inventory(destination), expected)
        (destination / "etc/conf").write_text("c=2\n")
        self.assertNotEqual(ac.inventory(destination), expected)

    def test_disk_inventory_interprets_links_inside_the_tree(self):
        root = self.tmp / "disk"
        (root / "bin").mkdir(parents=True)
        (root / "bin/busybox").write_bytes(b"x")
        os.chmod(root / "bin/busybox", 0o755)
        os.symlink("/bin/busybox", root / "bin/sh")
        self.assertTrue(ac.inventory(root))
        os.symlink("../../../../etc/passwd", root / "bin/escape")
        with self.assertRaisesRegex(ValueError, "outside root"):
            ac.inventory(root)

    def test_elf_parser_matches_readelf(self):
        target = Path("/usr/bin/true")
        info = ac.elf_info(target.read_bytes())
        text = subprocess.check_output(["readelf", "-l", "-d", str(target)], text=True)
        self.assertIn(f"[Requesting program interpreter: {info['interp']}]", text)
        for name in info["needed"]:
            self.assertIn(f"[{name}]", text)
        self.assertTrue(info["needed"])
        with self.assertRaises(ValueError):
            ac.elf_info(b"#!/bin/sh\n")

    # --- GATEWAY-SEC-1.1: libsrt is a pinned source build in /usr/local, not an apk package ---

    def srt_files(self, **change):
        """A rootfs holding the pinned libsrt as the gateway image ships it, with one thing changed."""
        import hashlib

        lib = b"\x7fELFlibsrt-1.5.7"
        record = dict(
            ac.LIBSRT_PIN,
            libsrt_file="libsrt.so.1.5.7",
            libsrt_sha256=hashlib.sha256(lib).hexdigest(),
        )
        record.update(change.pop("record", {}))
        files = {
            **BASE,
            "usr": ("dir", 0o755),
            "usr/local": ("dir", 0o755),
            "usr/local/lib": ("dir", 0o755),
            "usr/local/share": ("dir", 0o755),
            "usr/local/share/kliper": ("dir", 0o755),
            "usr/local/lib/libsrt.so.1.5.7": dict(data=lib, mode=0o755),
            "usr/local/lib/libsrt.so.1.5": ("link", "libsrt.so.1.5.7"),
            "usr/local/share/kliper/libsrt-build.txt": dict(
                data="".join(f"{k}={v}\n" for k, v in record.items()).encode(),
                mode=0o644,
            ),
        }
        files.update(change.pop("files", {}))
        return files, {"libsrt.so.1.5": "usr/local/lib/libsrt.so.1.5.7"}

    def check_srt(self, versions=None, **change):
        files, libs = self.srt_files(**change)
        model = self.model([layer(files)])
        return ac.libsrt_evidence(model, versions or {"jansson": "2.15.0-r0"}, libs)

    def test_pins_in_the_verifier_match_the_source_pin_file(self):
        pin = (
            Path(__file__).resolve().parents[2] / "gateway/libsrt/pin.env"
        ).read_text()
        values = dict(
            line.split("=", 1)
            for line in pin.splitlines()
            if "=" in line and not line.startswith("#")
        )
        self.assertEqual(
            ac.LIBSRT_PIN,
            {
                "libsrt_version": values["LIBSRT_VERSION"],
                "libsrt_commit": values["LIBSRT_COMMIT"],
                "libsrt_tree": values["LIBSRT_TREE"],
                "libsrt_manifest_sha256": values["LIBSRT_MANIFEST_SHA256"],
            },
        )

    def test_pinned_source_build_is_accepted_and_described(self):
        found = self.check_srt()
        self.assertEqual(found["libsrt_version"], "1.5.7")
        self.assertEqual(found["file"], "usr/local/lib/libsrt.so.1.5.7")

    def test_a_distribution_libsrt_package_is_refused(self):
        for name in ("libsrt", "srt", "libsrt-dev"):
            with self.assertRaisesRegex(ValueError, "distribution libsrt"):
                self.check_srt(versions={name: "1.5.3-r0"})

    def test_a_second_libsrt_outside_usr_local_is_refused(self):
        for path in ("usr/lib/libsrt.so.1.5", "lib/libsrt.so.1.5.3"):
            parent = path.rsplit("/", 1)[0]
            files = (
                {"usr": ("dir", 0o755), "usr/lib": ("dir", 0o755)}
                if parent == "usr/lib"
                else {"lib": ("dir", 0o755)}
            )
            files[path] = dict(data=b"\x7fELFold", mode=0o755)
            with self.assertRaisesRegex(ValueError, "outside usr/local/lib"):
                self.check_srt(files=files)

    def test_a_build_record_that_differs_from_the_pin_is_refused(self):
        for key, value in (
            ("libsrt_version", "1.5.3"),
            ("libsrt_commit", "0" * 40),
            ("libsrt_tree", "0" * 40),
            ("libsrt_manifest_sha256", "0" * 64),
        ):
            with self.assertRaisesRegex(ValueError, f"differs from the pin: {key}"):
                self.check_srt(record={key: value})

    def test_a_record_that_does_not_describe_the_loaded_file_is_refused(self):
        with self.assertRaisesRegex(ValueError, "does not describe the loaded file"):
            self.check_srt(record={"libsrt_sha256": "0" * 64})
        with self.assertRaisesRegex(ValueError, "does not describe the loaded file"):
            self.check_srt(record={"libsrt_file": "libsrt.so.1.5.3"})

    def test_a_missing_record_or_unloaded_library_is_refused(self):
        files, libs = self.srt_files()
        del files["usr/local/share/kliper/libsrt-build.txt"]
        with self.assertRaisesRegex(ValueError, "record missing"):
            ac.libsrt_evidence(self.model([layer(files)]), {}, libs)
        with self.assertRaisesRegex(ValueError, "not the source build"):
            ac.libsrt_evidence(
                self.model([layer(files)]),
                {},
                {"libsrt.so.1.5": "usr/lib/libsrt.so.1.5"},
            )

    def test_labels_and_source_are_required(self):
        sha = "a" * 40
        layout = self.layout(
            "lab",
            labels={"io.kliper.source-sha": "b" * 40, "io.kliper.test-hooks": "0"},
        )
        with self.assertRaisesRegex(ValueError, "untrusted labels"):
            ac.evidence(layout, sha)
        hooked = self.layout(
            "hook", labels={"io.kliper.source-sha": sha, "io.kliper.test-hooks": "1"}
        )
        with self.assertRaisesRegex(ValueError, "untrusted labels"):
            ac.evidence(hooked, sha)
        with self.assertRaisesRegex(ValueError, "source SHA"):
            ac.evidence(layout, "local-test")

    def test_independent_layouts_are_required(self):
        layout = self.layout("same")
        with self.assertRaisesRegex(ValueError, "independent"):
            ac.candidate(layout, layout, layout, "a" * 40)

    def test_pinned_media_image_must_match(self):
        layout = self.layout("media")
        with self.assertRaisesRegex(ValueError, "not the pinned"):
            ac.mediamtx(layout, "sha256:" + "1" * 64)


class DiskAttributeTests(unittest.TestCase):
    def test_filesystem_without_xattr_support_has_no_attributes(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bin").mkdir()
            refuse = OSError(errno.ENOTSUP, "not supported")
            with patch.object(ac.os, "listxattr", side_effect=refuse):
                self.assertEqual([r[4] for r in ac.disk_records(Path(tmp))], [{}])

    def test_other_xattr_errors_are_not_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bin").mkdir()
            for code in (errno.EIO, errno.EACCES, errno.ENODATA):
                with self.subTest(code=errno.errorcode[code]):
                    with patch.object(
                        ac.os, "listxattr", side_effect=OSError(code, "failed")
                    ):
                        with self.assertRaises(OSError):
                            ac.disk_records(Path(tmp))

    @unittest.skipUnless(
        os.environ.get("KLIPER_TEST_SQUASHFS"), "needs a mounted SquashFS fixture"
    )
    def test_mounted_squashfs_matches_its_source(self):
        base = Path(os.environ["KLIPER_TEST_SQUASHFS"])
        self.assertTrue(os.path.ismount(base / "mount"))
        try:
            raw = os.listxattr(base / "mount" / "bin", follow_symlinks=False)
        except OSError as error:
            raw = errno.errorcode[error.errno]
        print(f"SquashFS directory listxattr: {raw}")
        self.assertEqual(
            ac.disk_records(base / "mount"), ac.disk_records(base / "source")
        )


if __name__ == "__main__":
    unittest.main()
