"""Build a numeric-owner SquashFS input stream from a validated, pinned OCI layout."""

import io
import json
from pathlib import Path
import sys
import tarfile

from lab.review.artifact_check import build_model, derive_runtime, canonical


def emit(layout, candidate, manifest, stream):
    """Encode only validated directories, links and files. Preserve original uid/gid."""
    model = build_model(layout)[3]
    runtime, _ = derive_runtime(model)
    records = runtime.records()
    if canonical(records) != candidate["runtime_rootfs"]:
        raise ValueError("wrong runtime")
    manifest.write_text(json.dumps(records, sort_keys=True))
    with tarfile.open(fileobj=stream, mode="w|") as tar:
        for name, entry in sorted(runtime.entries.items()):
            if entry.attrs:
                raise ValueError("unsupported xattrs")
            info = tarfile.TarInfo(name)
            info.uid, info.gid, info.mode = entry.uid, entry.gid, entry.mode & 0o7777
            if entry.kind == "d":
                info.type = tarfile.DIRTYPE
            elif entry.kind == "l":
                info.type = tarfile.SYMTYPE
                info.linkname = entry.content
            else:
                data = model.read(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
                continue
            tar.addfile(info)


if __name__ == "__main__":
    emit(
        Path(sys.argv[1]),
        json.loads(Path(sys.argv[2]).read_text()),
        Path(sys.argv[3]),
        sys.stdout.buffer,
    )
