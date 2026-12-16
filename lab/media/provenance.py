"""Audit the frozen dependency disc against Ubuntu, PGDG and the reviewed wheel lock."""

from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify(root):
    """Require every index hash in the signed SHA256 section and every deb in an index."""
    indices = root / "indices"
    packages = {}
    ubuntu = "/usr/share/keyrings/ubuntu-archive-keyring.gpg"
    for release in sorted(indices.glob("*InRelease")):
        pg = release.name.startswith("apt.postgresql.org_")
        key = indices / "pgdg.gpg" if pg else ubuntu
        verified = subprocess.check_output(
            ["gpgv", "--status-fd=1", "--keyring", key, release], text=True
        )
        if pg and "B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8" not in verified:
            raise ValueError("PGDG fingerprint")
        prefix = release.name.removesuffix("InRelease")
        signed = release.read_text().split("\nSHA256:\n")[1].split("\n-----")[0]
        for index in indices.glob(prefix + "*amd64_Packages"):
            name = index.name[len(prefix) :].replace("_", "/")
            if not re.search(
                rf"^ *{digest(index)} +{index.stat().st_size} +{name}$", signed, re.M
            ):
                raise ValueError(name)
            for para in index.read_text().split("\n\n"):
                if "\nSHA256:" in para:
                    fields = dict(
                        re.findall(
                            r"^(SHA256|Filename|Version|Package): (.+)$", para, re.M
                        )
                    )
                    packages[fields["SHA256"]] = (
                        release.name,
                        fields["Filename"],
                        fields["Package"],
                        fields["Version"],
                    )
    for deb in sorted((root / "debs").glob("*.deb")):
        sha = digest(deb)
        print(deb.name, sha, *packages[sha], sep="\t")
    lock = (root / "requirements-runtime.lock").read_text()
    wheels = {digest(p) for p in (root / "wheels").glob("*.whl")}
    if not wheels or wheels != set(re.findall("sha256:([a-f0-9]{64})", lock)):
        raise ValueError("wheel set differs from lock")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
