from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def importer_fingerprint() -> str:
    """Hash the add-on's own source, so an update rebuilds what it made.

    Cached files and materials store decoded output. Without this, a new
    version would keep everything the old code wrote.
    """

    package = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted(
        package.rglob("*.py"),
        key=lambda item: item.relative_to(package).as_posix(),
    ):
        digest.update(path.relative_to(package).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return digest.hexdigest()
