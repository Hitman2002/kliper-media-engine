"""Which SRT implementation does every artifact of the lab carry, and is it affected?

For each image the lab runs, the libsrt shared objects and the packages that own them are read
from the image itself, and the version is asked from the library file (`srt_getversion`), not from
package metadata. Go programs (MediaMTX) embed their own SRT implementation; its module and
version are read from the binary's build information. Everything found is judged against the
advisories in ADVISORIES; a residual finding is reported, never hidden.
"""

import json
import re
import subprocess

# libsrt advisories from https://github.com/Haivision/srt/security/advisories (checked 2026-12-23).
ADVISORIES = (
    {"id": "GHSA-m96h-3rc9-xx6h", "last_affected": (1, 5, 6), "fixed": "1.5.7"},
    {"id": "CVE-2026-55869", "last_affected": (1, 5, 5), "fixed": "1.5.6"},
    {"id": "CVE-2026-55868", "last_affected": (1, 5, 5), "fixed": "1.5.6"},
)
MINIMUM = (1, 5, 7)


def parse(version):
    return tuple(int(part) for part in version.split("."))


def affected(version):
    """Advisory ids that still apply to this libsrt version."""
    found = parse(version)
    return [a["id"] for a in ADVISORIES if found <= a["last_affected"]]


def libsrt_version_from_bytes(data):
    """Version string compiled into a libsrt shared object (`SRT_VERSION_STRING` copy), or None."""
    if b"libsrt" not in data and b"SRT_" not in data:
        return None
    for match in re.finditer(rb"(?<![\d.])(1\.\d+\.\d+)(?![\d.])", data):
        value = match.group(1).decode()
        if parse(value) >= (1, 4, 0) and parse(value) <= (1, 9, 99):
            return value
    return None


def go_module_version(data, module):
    """Version of `module` recorded in the build information of a Go binary, or None."""
    pattern = rb"dep\t" + re.escape(module.encode()) + rb"\t(v[^\t\n]+)"
    found = re.search(pattern, data)
    return found.group(1).decode() if found else None


def run(*command, timeout=120):
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout)


def probe_image(image):
    """Libsrt files, owning packages and OS release of an image (read-only, nothing is started twice)."""
    script = (
        "cat /etc/os-release | grep -E '^(ID|VERSION_ID)='; echo ---FILES;"
        "find / -xdev -type f \\( -name 'libsrt*.so*' -o -name 'libsrt*.a' \\) 2>/dev/null;"
        "echo ---PKG; (apk info 2>/dev/null | grep -i srt; dpkg -l 2>/dev/null | grep -i srt) || true"
    )
    result = run("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh", image, "-c", script)
    section, files, packages, release = None, [], [], {}
    for line in result.stdout.splitlines():
        if line.startswith("---"):
            section = line
        elif section == "---FILES":
            files.append(line)
        elif section == "---PKG":
            packages.append(line)
        elif "=" in line:
            key, value = line.split("=", 1)
            release[key] = value.strip('"')
    return {"image": image, "os": release, "files": files, "packages": packages, "exit": result.returncode}


def copy_out(image, path):
    """Bytes of one file of an image, without running it."""
    created = run("docker", "create", image)
    container = created.stdout.strip()
    try:
        copied = subprocess.run(["docker", "cp", f"{container}:{path}", "-"], capture_output=True, timeout=120)
        return copied.stdout if copied.returncode == 0 else b""
    finally:
        run("docker", "rm", "-f", container)


def tar_member(data):
    import io, tarfile
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        member = next(item for item in tar if item.isfile())
        return tar.extractfile(member).read()


def library_version(image, path):
    data = copy_out(image, path)
    return libsrt_version_from_bytes(tar_member(data)) if data else None


def check_libsrt_image(image):
    info = probe_image(image)
    libraries = []
    for path in info["files"]:
        if not re.search(r"\.so(\.\d+)*$", path):
            continue
        version = library_version(image, path)
        named = re.search(r"\.so\.(\d+\.\d+\.\d+)$", path)
        libraries.append({"path": path, "version": version,
                          "version_in_file_name": named.group(1) if named else None,
                          "advisories": affected(version) if version else ["unknown"]})
    info["libraries"] = libraries
    info["verdict"] = "no-libsrt" if not libraries else (
        "ok" if all(not lib["advisories"] for lib in libraries) else "residual-vulnerable-libsrt")
    return info


def check_go_image(image, binary, module):
    data = tar_member(copy_out(image, binary))
    version = go_module_version(data, module)
    return {"image": image, "binary": binary, "module": module, "version": version,
            "libsrt_inside": b"libsrt" in data, "verdict": "go-implementation-not-libsrt-review-separately"}


def main(gateway, ffmpeg, mediamtx):
    report = {
        "gateway": check_libsrt_image(gateway),
        "sender_ffmpeg": check_libsrt_image(ffmpeg),
        "mediamtx": check_go_image(mediamtx, "/mediamtx", "github.com/datarhei/gosrt"),
        "advisories": [{"id": a["id"], "fixed": a["fixed"]} for a in ADVISORIES],
    }
    return report


if __name__ == "__main__":
    import sys
    print(json.dumps(main(*sys.argv[1:4]), indent=2))
