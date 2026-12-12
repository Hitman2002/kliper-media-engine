"""Render staging-only MediaMTX config with hashed credentials outside Git."""

import base64
import hashlib
import ipaddress
import os
import secrets
import stat
import subprocess
from pathlib import Path

ROOT = Path('/srv/kliper-engine-staging')
SOURCE = ROOT / 'source' / 'mediamtx.auth.template.yml'
SECRETS = ROOT / 'config' / 'secrets'
OUTPUT = ROOT / 'config' / 'mediamtx.yml'


def secret(name: str) -> str:
    path = SECRETS / name
    if not path.exists():
        value = secrets.token_hex(24).encode('ascii')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        try:
            os.write(fd, value)
        finally:
            os.close(fd)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o400:
        raise RuntimeError(f'Unsafe secret file: {path.name}')
    value = path.read_text(encoding='ascii').strip()
    if len(value) != 48 or any(c not in '0123456789abcdef' for c in value):
        raise RuntimeError(f'Invalid staging secret: {path.name}')
    return value


def hashed(value: str) -> str:
    return 'sha256:' + base64.b64encode(hashlib.sha256(value.encode('ascii')).digest()).decode('ascii')


def main() -> None:
    if os.geteuid() != 0 or ROOT.resolve() != ROOT or SOURCE.is_symlink() or OUTPUT.is_symlink():
        raise RuntimeError('Unsafe staging identity or path')
    if not SECRETS.is_dir() or SECRETS.stat().st_uid != 0:
        raise RuntimeError('Secret directory is not root-owned')
    subnet = subprocess.check_output(
        ['docker', 'network', 'inspect', '-f', '{{range .IPAM.Config}}{{.Subnet}}{{end}}',
         'kliper-engine-staging_media'], text=True,
    ).strip()
    network = ipaddress.ip_network(subnet, strict=True)
    if network.version != 4 or not network.is_private:
        raise RuntimeError('Media network must be private IPv4')
    template = SOURCE.read_text(encoding='utf-8')
    expected = {'__PUBLISH_HASH__': 1, '__READ_HASH__': 1, '__MEDIA_SUBNET__': 2}
    if any(template.count(item) != count for item, count in expected.items()):
        raise RuntimeError('Invalid MediaMTX template')
    rendered = (template.replace('__PUBLISH_HASH__', hashed(secret('gateway_publish_password')))
                .replace('__READ_HASH__', hashed(secret('preview_read_password')))
                .replace('__MEDIA_SUBNET__', str(network)))
    temp = OUTPUT.with_name('mediamtx.yml.tmp')
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440)
    try:
        os.fchown(fd, 0, 20050)
        os.write(fd, rendered.encode('utf-8'))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(temp, OUTPUT)
    print('Rendered staging MediaMTX authentication config; credentials and hashes omitted.')


if __name__ == '__main__':
    main()
