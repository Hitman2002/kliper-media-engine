"""Generate and validate ten sources sequentially; save machine-readable evidence."""
import argparse
import json
from pathlib import Path
import subprocess

from dev.qa_media.generate import encode
from dev.qa_media.validate import digest, validate
from dev.soak.media import require

MANIFEST = Path(__file__).with_name("sources.json")


def inspect(folder, generate=False):
    manifest = json.loads(MANIFEST.read_text())
    if generate:
        folder.mkdir(parents=True, exist_ok=False)
    records = []
    for source in manifest["sources"]:
        path = folder / source["file"]
        if generate:
            encode(path, source)
        records.append({"channel": source["channel"], **validate(path, source)})
    result = {"manifest": manifest, "tools": {
        tool: subprocess.check_output([tool, "-version"], text=True).splitlines()[0]
        for tool in ("ffmpeg", "ffprobe")
    }, "results": records}
    return result


def run(out):
    result = inspect(out, generate=True)
    (out / "evidence.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def verify_integrity(folder, reference):
    """Check exact artifact bytes against a previously saved evidence record."""
    expected = {r["channel"]: r["sha256"] for r in reference["results"]}
    for source in json.loads(MANIFEST.read_text())["sources"]:
        require(digest((folder / source["file"]).read_bytes()) == expected[source["channel"]],
                f"{source['channel']}: SHA-256 mismatch")


def compare(first, second):
    """Compare independently validated runs, reporting distinct equivalence levels."""
    require(first["manifest"] == second["manifest"], "different fixture specifications")
    require([r["channel"] for r in first["results"]] ==
            [r["channel"] for r in second["results"]], "different channel lists")
    return [{
        "channel": a["channel"],
        "semantic_match": (a["video"]["markers"] == b["video"]["markers"]
                           and a["timing"] == b["timing"]
                           and [t["samples"] for t in a["audio"]] ==
                               [t["samples"] for t in b["audio"]]),
        "artifact_bit_identical": a["sha256"] == b["sha256"],
        "decoded_video_bit_identical": a["video"]["decoded_sha256"] == b["video"]["decoded_sha256"],
        "decoded_audio_bit_identical": [x["decoded_sha256"] == y["decoded_sha256"]
                                         for x, y in zip(a["audio"], b["audio"])],
    } for a, b in zip(first["results"], second["results"])]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path)
    group.add_argument("--validate", type=Path)
    parser.add_argument("--reference", type=Path, help="optional exact SHA-256 verification")
    args = parser.parse_args()
    if args.out:
        if args.reference:
            parser.error("--reference requires --validate")
        run(args.out)
    else:
        if args.reference:
            verify_integrity(args.validate, json.loads(args.reference.read_text()))
        print(json.dumps(inspect(args.validate), indent=2))
