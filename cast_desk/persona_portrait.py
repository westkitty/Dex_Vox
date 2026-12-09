"""Exact owner-provisioned portrait; no network, path input or public assets."""
import hashlib
import os
import stat
from pathlib import Path

FILENAME = "dexgpt-e-ink-magistrate.png"
SIZE = 2_521_806
SHA256 = "2f49c2ed11a212d3c4def07b3c7fcc288d41c54418bfe27fa91f4f162cb6ca71"

def magistrate(root: Path) -> bytes | None:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with os.fdopen(os.open(root / FILENAME, flags), "rb") as portrait:
            info = os.fstat(portrait.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size != SIZE:
                return None
            payload = portrait.read(SIZE + 1)
    except OSError:
        return None
    if len(payload) != SIZE or not payload.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(payload).hexdigest() != SHA256:
        return None
    return payload
