"""Publish reviewed UTF-8 edits without replacing a competing writer's file."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import os
from pathlib import Path
import stat
import tempfile


_prepared_files = ContextVar("reviewed_staged_files", default=None)


@contextmanager
def _use_prepared_files(files):
    """Keep pre-recorded file identities when a group of exclusive creates is committed."""
    token = _prepared_files.set(files)
    try:
        yield
    finally:
        _prepared_files.reset(token)


class RecoveryRequired(OSError):
    """An external writer owns the destination and the captured copy needs review."""


class PublishedWriteError(OSError):
    """The new version reached its destination, but local cleanup failed."""


@contextmanager
def _hold_source(path: Path, *, binary: bool = False):
    """Keep an identity handle until publication, including across a rename."""
    if os.name == "nt":
        import _winapi
        import msvcrt

        # Allow readers and renames but exclude writable handles, including other
        # editors and processes. A renamed replacement is checked by file ID below.
        handle = _winapi.CreateFile(str(path), 0x80000000, 1 | 4, 0, 3, 0x00200000, 0)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _winapi.CloseHandle(handle)
            raise
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb" if binary else "r", encoding=None if binary else "utf-8") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & (
            stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_READONLY
        ):
            raise OSError("The reviewed target must be a writable regular file.")
        if os.name != "nt":
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield stream


def _publish_if_vacant(source: Path, path: Path) -> None:
    """No check-then-replace. The filesystem itself must reject a competing name."""
    if os.name == "nt":
        os.rename(source, path)
    else:
        os.link(source, path, follow_symlinks=False)
        try:
            source.unlink()
        except OSError as exc:
            raise PublishedWriteError(f"Published {path} but could not remove {source}") from exc


def publish_reviewed_archive(path: Path, staged: Path, expected_sha256: str) -> None:
    """Publish an already staged archive without copying either version into RAM."""
    if (not expected_sha256 or not staged.is_file() or staged.is_symlink()
            or path.is_symlink() or path.resolve() != path.absolute()):
        raise OSError("Missing revision or redirected archive")
    _commit_existing(path, staged, expected_sha256, compare_sha256=True)


def _commit_existing(path: Path, staged: Path | None, before: str | bytes, *,
                     compare_sha256: bool = False) -> None:
    """Claim the actual directory entry, then publish only if the name is still vacant."""
    with _hold_source(path, binary=compare_sha256 or isinstance(before, bytes)) as stream:
        original = os.fstat(stream.fileno())
        if compare_sha256:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
            same = digest.hexdigest() == before
        elif isinstance(before, bytes):
            # Native asset snapshots can be large. Compare without duplicating the whole payload.
            view = memoryview(before)
            same = original.st_size == len(view) and all(
                stream.read(1 << 20) == view[start:start + (1 << 20)]
                for start in range(0, len(view), 1 << 20)
            )
        else:
            same = stream.read() == before
        if not same:
            raise OSError("Source changed while staging the edit")
        folder = Path(tempfile.mkdtemp(prefix=f".{path.name}.tc-recovery-", dir=path.parent))
        captured = folder / "original"
        try:
            os.rename(path, captured)
            try:
                claimed = captured.lstat()
                if (not os.path.samestat(original, claimed)
                        or claimed.st_size != original.st_size
                        or claimed.st_mtime_ns != original.st_mtime_ns):
                    raise OSError("Source changed during publication")
                if staged is not None:
                    _publish_if_vacant(staged, path)
            except PublishedWriteError:
                raise
            except BaseException as exc:
                try:
                    _publish_if_vacant(captured, path)
                except OSError as restore:
                    raise RecoveryRequired(
                        f"{exc}. Could not restore {path} without risking another edit. "
                        f"Original retained at {captured} ({restore})."
                    ) from exc
                raise
        finally:
            if not os.path.lexists(captured):
                folder.rmdir()
    try:
        captured.unlink()
        folder.rmdir()
    except OSError as exc:
        raise PublishedWriteError(f"Change applied. Check recovery directory {folder}: {exc}") from exc


def write_reviewed_file(path: Path, before: str | bytes | None, after: str | bytes | None) -> None:
    """Guard text edits or byte-exact asset edits. Only None denotes an absent file."""
    if any(value is not None and not isinstance(value, (str, bytes)) for value in (before, after)):
        raise TypeError("Provide text or a binary snapshot.")
    if before is not None and after is not None and isinstance(before, bytes) != isinstance(after, bytes):
        raise TypeError("The reviewed and proposed versions must use the same representation.")
    path = path.absolute()
    if path.is_symlink() or path.resolve() != path:
        raise OSError("Edit target was redirected during apply")
    if after is None:
        if before is None:
            raise ValueError("Deletion requires a reviewed source.")
        _commit_existing(path, None, before)
        return

    if before is None:
        prepared = _prepared_files.get()
        if prepared is not None and path in prepared:
            staged, expected = prepared[path]
            with _hold_source(staged, binary=True) as handle:
                info = os.fstat(handle.fileno())
                if ((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != expected
                        or staged.is_symlink() or staged.resolve() != staged
                        or handle.read() != after or not os.path.samestat(info, staged.lstat())):
                    raise RecoveryRequired("A staged asset changed before publication.")
                _publish_if_vacant(staged, path)
                if not os.path.samestat(info, path.lstat()):
                    raise RecoveryRequired("The published asset was replaced.")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.tech-connector-", suffix=".tmp", dir=path.parent)
    staged = Path(name)
    try:
        binary = isinstance(after, bytes)
        with os.fdopen(descriptor, "wb" if binary else "w", encoding=None if binary else "utf-8") as stream:
            descriptor = None
            stream.write(after)
            stream.flush()
            os.fsync(stream.fileno())
        if path.is_symlink() or path.resolve() != path:
            raise OSError("Edit target was redirected during apply")
        if before is None:
            _publish_if_vacant(staged, path)
        else:
            _commit_existing(path, staged, before)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        staged.unlink(missing_ok=True)
