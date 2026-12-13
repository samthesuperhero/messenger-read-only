"""Nonblocking process exclusion for session maintenance and singleton service ownership."""

import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive(path: Path):
    """Hold an OS-released lock until the caller leaves the protected operation.

    :param path: Stable private lock file; do not unlink while the service is installed.
    :raises OSError: Another process owns the resource.
    """
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
