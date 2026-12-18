"""FFmpeg MPEG-TS subscriber profiles."""
from dataclasses import dataclass
import subprocess


@dataclass(frozen=True)
class Profile:
    height: int = 720
    kbps: int = 3500
    gop: int = 100
    fps: str = "source"
    codec: str = "h264"
    audio: str = "copy"
    backend: str = "auto"
    cpu_preset: str = "veryfast"
    gpu_preset: str = "p4"
    nvdec: bool = False

    def __post_init__(self):
        if not (144 <= self.height <= 1080 and self.height % 2 == 0
                and 128 <= self.kbps <= 8000 and 1 <= self.gop <= 250
                and self.fps in ("source", "half") and self.codec in ("h264", "hevc")
                and self.audio in ("copy", "aac", "none")
                and self.backend in ("cpu", "nvenc", "auto")
                and self.cpu_preset in ("ultrafast", "veryfast", "fast", "medium")
                and self.gpu_preset in {f"p{i}" for i in range(1, 8)}):
            raise ValueError("invalid proxy profile")

    def encoder(self, backend):
        """Return encoder options for a concrete backend."""
        if backend == "nvenc":
            return ["-c:v", self.codec + "_nvenc", "-preset", self.gpu_preset,
                    "-no-scenecut", "1", "-surfaces", "8", "-gpu", "0"]
        if self.codec == "hevc":
            return ["-c:v", "libx265", "-x265-params", "pools=2:frame-threads=1:scenecut=0",
                    "-preset", self.cpu_preset]
        return ["-c:v", "libx264", "-preset", self.cpu_preset, "-sc_threshold", "0"]

    def resolve(self):
        """Probe a real encode, not just the FFmpeg build flags."""
        if self.backend == "cpu":
            return "cpu"
        try:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            f"color=s=1280x{self.height}", "-frames:v", "1",
                            *self.encoder("nvenc"), "-f", "null", "-"],
                           check=True, timeout=6, stderr=subprocess.DEVNULL)
            return "nvenc"
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if self.backend == "nvenc":
                raise RuntimeError("NVENC unavailable") from None
            return "cpu"

    def command(self, backend):
        """Use a private rolling playlist. Publish only after timeline validation."""
        gpu = ["-hwaccel", "cuda", "-hwaccel_device", "0"] if self.nvdec and backend == "nvenc" else []
        audio = [] if self.audio == "none" else ["-map", "0:a?", "-c:a", self.audio]
        filters = "settb=1/90000,showinfo=checksum=0,"
        if self.fps == "half":
            filters += r"select=not(mod(n\,2)),"
        return ["ffmpeg", "-hide_banner", "-nostats", "-copyts", "-xerror",
                "-filter_threads", "2", *gpu, "-threads", "2", "-f", "mpegts",
                "-analyzeduration", "1000000", "-i", "pipe:0", "-map", "0:v:0", *audio,
                "-vf", filters + f"scale=-2:{self.height},format=yuv420p",
                *self.encoder(backend), "-threads:v", "2", "-g", str(self.gop),
                "-b:v", f"{self.kbps}k", "-maxrate", f"{self.kbps}k",
                "-bufsize", f"{2*self.kbps}k", "-fps_mode", "passthrough",
                "-enc_time_base:v", "1:90000", "-avoid_negative_ts", "disabled",
                "-muxdelay", "0", "-f", "hls", "-hls_time", "2", "-hls_list_size", "8",
                "-hls_flags", "temp_file+delete_segments+independent_segments",
                "-hls_segment_filename", "%09d.ts", "private.m3u8"]
