"""Offline TS mutations through HLS.update. Uses local generated sources only."""
import subprocess
from unittest.mock import patch

import run
import media


def check():
    catalog, _ = media.fixtures(run.SOURCES)
    source = str(run.SOURCES/"ch01.ts")
    other = str(run.SOURCES/"ch02.ts")

    def cut(video="0", audio="0", v=0, a=0):
        return subprocess.check_output([
            "ffmpeg", "-nostdin", "-v", "error", "-i", source, "-i", other,
            "-map", f"{v}:v", "-map", f"{a}:a", "-c", "copy",
            "-bsf:v", f"noise=drop='{video}'", "-bsf:a", f"noise=drop='{audio}'",
            "-t", "2", "-f", "mpegts", "pipe:1"], timeout=15)

    def verdict(label, data, good=False):
        h = media.HLS("unused", "ch01", catalog)
        h.url = "main.m3u8"
        listing = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:2,\nseg.ts"
        with patch.object(h, "get", side_effect=[listing, data]):
            try:
                h.update()
            except ValueError as exc:
                if good:
                    raise
                print(label, "REJECTED", str(exc)[:120])
            else:
                media.require(good, label+" false positive")
                print(label, "ACCEPTED", h.timeline.total)

    verdict("intact", cut(), True)
    verdict("one video lost", cut(r"eq(n\,20)"))
    verdict("two video lost", cut(r"between(n\,20\,21)"))
    verdict("one audio lost", cut(audio=r"eq(n\,20)"))
    verdict("half audio lost", cut(audio=r"mod(n\,2)"))
    verdict("audio truncated", cut(audio=r"gt(n\,10)"))
    verdict("foreign audio", cut(a=1))
    verdict("foreign video", cut(v=1))


if __name__ == "__main__":
    check()
