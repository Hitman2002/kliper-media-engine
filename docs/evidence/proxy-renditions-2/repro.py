"""PROXY-RENDITION-2 · reprodukcija R1, R2, R3 nad javnim `publish(directory)`. Radi na bilo kom kodu (pre i posle).

    PYTHONPATH=<koren repozitorijuma> python3 repro.py          # ispisuje JSON izveštaj
Samo sintetički tokovi (lavfi), privremeni direktorijumi, bez mreže.
"""

import json
from pathlib import Path
import subprocess
import tempfile

from proxy import renditions

PROFILES = {"25": ("25/1", []), "59.94": ("60000/1001", ["-g", "120"]), "half": ("25/1", ["-vf", "fps=25/2", "-g", "25"])}


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-y", *args], check=True)


def muxed(root, rate, extra, tracks=2, tones=(440, 880), seconds=10):
    inputs = ["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration={seconds}"]
    maps = ["-map", "0:v"]
    for n, tone in enumerate(tones[:tracks]):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"]
        maps += ["-map", f"{n + 1}:a"]
    ffmpeg(*inputs, *maps, "-c:v", "libx264", "-sc_threshold", "0", "-g", "50", *extra, "-c:a", "aac", "-muxdelay", "0",
           "-f", "hls", "-hls_time", "2", "-hls_list_size", "0", "-hls_flags", "independent_segments",
           "-hls_segment_filename", str(Path(root) / "%09d.ts"), str(Path(root) / "index.m3u8"))


def strict(path):
    done = subprocess.run(["ffmpeg", "-v", "warning", "-xerror", "-i", str(path), "-map", "0", "-f", "null", "-"],
                          capture_output=True, text=True)
    return done.returncode


def breaks(files):
    state, found = {}, 0
    for name in files:
        data = Path(name).read_bytes()
        for i in range(0, len(data), 188):
            p = data[i : i + 188]
            pid = ((p[1] & 0x1F) << 8) | p[2]
            control, cc = (p[3] >> 4) & 3, p[3] & 15
            if pid == 0x1FFF:
                continue
            flagged = control & 2 and p[4] > 0 and p[5] & 0x80
            if pid in state and not flagged and cc != (state[pid] + (1 if control & 1 else 0)) & 15:
                found += 1
            state[pid] = cc
    return found


def peak(root, folder):
    durations = [float(x[8:].rstrip(",")) for x in (root / "index.m3u8").read_text().splitlines() if x.startswith("#EXTINF:")]
    sizes = [(root / folder / s.name).stat().st_size for s in sorted(root.glob("0*.ts"))]
    return max(b * 8 / d for b, d in zip(sizes, durations))


def bandwidth(root):
    return int((root / "master.m3u8").read_text().split("BANDWIDTH=")[1].split(",")[0].split("\n")[0])


report = {"R1": {}, "R2": {}, "R3": {}}
for label, (rate, extra) in PROFILES.items():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        muxed(root, rate, extra)
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.glob("0*.ts")}
        index = (root / "index.m3u8").read_bytes()
        report["R1"][label] = {
            "tracks": renditions.publish(root),
            "strict_rc": {n: strict(root / f"{n}.m3u8") for n in ("index", "v", "a0", "a1", "master")},
            "counter_breaks": {f: breaks(sorted((root / f).glob("*.ts"))) for f in ("v", "a0", "a1")},
            "originals_untouched": before == {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.glob("0*.ts")}
            and index == (root / "index.m3u8").read_bytes(),
        }
        if label == "25":
            needed = peak(root, "v") + max(peak(root, "a0"), peak(root, "a1"))
            report["R2"] = {"master_bandwidth": bandwidth(root), "measured_peak_video_plus_heaviest_audio": round(needed),
                            "bandwidth_covers_peak": bandwidth(root) >= needed - 1}

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    muxed(root, "25/1", [])
    renditions.publish(root)
    for s in root.glob("0*.ts"):
        s.unlink()
    muxed(root, "25/1", [], tracks=1)
    result = renditions.publish(root)
    report["R3"]["after_two_to_one_track"] = {"publish_returned": result, "master_still_served": (root / "master.m3u8").exists(),
                                              "stale_playlists": sorted(p.name for p in root.glob("[va]*.m3u8"))}
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    muxed(root, "25/1", [], tones=(440, 880))
    renditions.publish(root)
    for s in root.glob("0*.ts"):
        s.unlink()
    muxed(root, "25/1", [], tones=(880, 440))
    renditions.publish(root)

    def tone(path):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-ac", "1", "-ar", "8000", "-t", "1",
                              "-f", "s16le", "-"], capture_output=True, check=True).stdout
        v = [int.from_bytes(raw[i : i + 2], "little", signed=True) for i in range(0, len(raw) - 1, 2)]
        return round(sum(1 for a, b in zip(v, v[1:]) if a < 0 <= b) * 8000 / len(v))

    first = sorted((root / "a0").glob("*.ts"))[0]
    report["R3"]["swapped_tracks_same_names"] = {"a0_tone_hz_after_swap": tone(first), "expected_hz": 880}
    first.write_bytes(b"")
    renditions.publish(root)
    report["R3"]["empty_derived_file_after_republish_bytes"] = first.stat().st_size
print(json.dumps(report, indent=1))
