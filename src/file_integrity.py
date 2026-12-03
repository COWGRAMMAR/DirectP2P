import hashlib
import os
from dataclasses import dataclass

CHUNK_SIZE = 1_048_576


class FileIntegrityError(Exception):
    pass


class SourceAccessError(FileIntegrityError):
    pass


class SourceNotFoundError(SourceAccessError):
    pass


class SourceUnreadableError(SourceAccessError):
    pass


class SourceValidationError(FileIntegrityError):
    def __init__(self, message="", field=None):
        super().__init__(message)
        self.field = field


class SourceSizeMismatchError(SourceValidationError):
    def __init__(self, message=""):
        super().__init__(message, field="file_size")


class SourceMtimeMismatchError(SourceValidationError):
    def __init__(self, message=""):
        super().__init__(message, field="mtime_ns")


class SourceHashMismatchError(SourceValidationError):
    def __init__(self, message=""):
        super().__init__(message, field="sha256")


class ChunkReadError(FileIntegrityError):
    pass


class ChunkOffsetError(ChunkReadError):
    pass


class ChunkSizeError(ChunkReadError):
    pass


@dataclass(frozen=True)
class SourceFingerprint:
    file_size: int
    mtime_ns: int
    sha256: str


def _stat_source(path):
    try:
        return os.stat(path)
    except FileNotFoundError as exc:
        raise SourceNotFoundError(str(path)) from exc
    except OSError as exc:
        raise SourceUnreadableError(str(path)) from exc


def sha256_file(path):
    try:
        with open(path, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except FileNotFoundError as exc:
        raise SourceNotFoundError(str(path)) from exc
    except OSError as exc:
        raise SourceUnreadableError(str(path)) from exc


def source_fingerprint(path):
    stat = _stat_source(path)
    return SourceFingerprint(
        file_size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        sha256=sha256_file(path),
    )


def validate_source(path, *, expected_size, expected_mtime_ns, expected_sha256):
    stat = _stat_source(path)
    if stat.st_size != expected_size:
        raise SourceSizeMismatchError(
            f"size mismatch: expected {expected_size}, got {stat.st_size}"
        )
    if stat.st_mtime_ns != expected_mtime_ns:
        raise SourceMtimeMismatchError(
            f"mtime_ns mismatch: expected {expected_mtime_ns}, got {stat.st_mtime_ns}"
        )
    actual_sha256 = sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise SourceHashMismatchError(
            f"sha256 mismatch: expected {expected_sha256}, got {actual_sha256}"
        )
    return SourceFingerprint(
        file_size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        sha256=actual_sha256,
    )


def read_chunk(path, offset, chunk_size=CHUNK_SIZE):
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ChunkOffsetError(f"invalid offset: {offset!r}")
    if (
        not isinstance(chunk_size, int)
        or isinstance(chunk_size, bool)
        or chunk_size <= 0
        or chunk_size > CHUNK_SIZE
    ):
        raise ChunkSizeError(f"invalid chunk_size: {chunk_size!r}")

    try:
        with open(path, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            if offset > size:
                raise ChunkOffsetError(f"offset beyond file size: {offset} > {size}")
            if offset == size:
                return b""
            handle.seek(offset)
            remaining = min(chunk_size, CHUNK_SIZE, size - offset)
            buf = bytearray()
            while len(buf) < remaining:
                part = handle.read(remaining - len(buf))
                if not part:
                    raise ChunkReadError(f"unexpected EOF while reading {path}")
                buf.extend(part)
            return bytes(buf)
    except ChunkReadError:
        raise
    except FileNotFoundError as exc:
        raise ChunkReadError(str(path)) from exc
    except OSError as exc:
        raise ChunkReadError(str(path)) from exc
