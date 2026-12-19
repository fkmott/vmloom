"""Cross-process exclusive locks for VM change plans."""
from __future__ import annotations

import errno
import os
import threading
from pathlib import Path

_LOCAL_PATHS: set[str] = set()
_LOCAL_GUARD = threading.Lock()


class FileLock:
    def __init__(self, path: Path):
        self.path = path
        self._fd: int | None = None
        self._key = str(path.resolve())

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with _LOCAL_GUARD:
            if self._key in _LOCAL_PATHS:
                raise BlockingIOError(errno.EACCES, "VM plan lock is already held", str(self.path))
            _LOCAL_PATHS.add(self._key)
        fd = None
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN) or getattr(exc, "winerror", None) == 33:
                        raise BlockingIOError(errno.EACCES, "VM plan lock is already held", str(self.path)) from exc
                    raise
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fd = fd
        except Exception:
            if fd is not None:
                os.close(fd)
            with _LOCAL_GUARD:
                _LOCAL_PATHS.discard(self._key)
            raise

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            os.close(fd)
        finally:
            with _LOCAL_GUARD:
                _LOCAL_PATHS.discard(self._key)
