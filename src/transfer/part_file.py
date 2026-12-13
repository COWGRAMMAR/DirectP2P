import os
import time
from pathlib import Path

from src.file_integrity import CHUNK_SIZE
from src.storage.models import CheckpointRecord


class PartFileError(Exception):
    pass


class PartFileValidationError(PartFileError):
    pass


class PartFileStateError(PartFileError):
    pass


class PartFileRecoveryError(PartFileError):
    pass


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


class PartFileWriter:
    def __init__(self, path, expected_size, storage, file_id, now_ns, handle, offset):
        self._path = path
        self._expected_size = expected_size
        self._storage = storage
        self._file_id = file_id
        self._now_ns = now_ns
        self._handle = handle
        self._offset = offset

    @classmethod
    def open(cls, path, *, expected_size, storage, file_id, now_ns=time.time_ns):
        if not _is_int(expected_size) or expected_size < 0:
            raise PartFileValidationError(
                f"expected_size must be a non-negative integer: {expected_size!r}"
            )
        path = Path(path)
        checkpoint = storage.get_latest_checkpoint(file_id)
        offset = checkpoint.offset_bytes
        if offset < 0 or offset > expected_size:
            raise PartFileRecoveryError(
                f"checkpoint offset {offset} is outside [0, {expected_size}]"
            )
        try:
            actual_size = path.stat().st_size
        except FileNotFoundError:
            actual_size = None
            if offset > 0:
                raise PartFileRecoveryError(
                    f"part file {path} is missing but checkpoint is {offset}"
                ) from None
            path.open("xb").close()
        if actual_size is not None and actual_size < offset:
            raise PartFileRecoveryError(
                f"part file size {actual_size} is below checkpoint {offset}; "
                "refusing to resume"
            )
        handle = path.open("r+b")
        if actual_size is not None and actual_size > offset:
            # Bytes past the checkpoint were never acknowledged, so drop them.
            handle.truncate(offset)
            handle.flush()
            os.fsync(handle.fileno())
        handle.seek(offset)
        return cls(path, expected_size, storage, file_id, now_ns, handle, offset)

    @property
    def offset(self):
        return self._offset

    def write_chunk(self, offset, payload) -> CheckpointRecord:
        handle = self._handle
        if handle is None:
            raise PartFileStateError("writer is closed")
        if not _is_int(offset) or offset < 0:
            raise PartFileValidationError(
                f"offset must be a non-negative integer: {offset!r}"
            )
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise PartFileValidationError(
                f"payload must be bytes-like: {type(payload).__name__}"
            )
        if not payload:
            raise PartFileValidationError("payload must not be empty")
        if len(payload) > CHUNK_SIZE:
            raise PartFileValidationError(
                f"payload of {len(payload)} bytes exceeds CHUNK_SIZE {CHUNK_SIZE}"
            )
        if offset != self._offset:
            raise PartFileStateError(
                f"offset {offset} does not match durable offset {self._offset}"
            )
        end = offset + len(payload)
        if end > self._expected_size:
            raise PartFileValidationError(
                f"chunk end {end} exceeds expected_size {self._expected_size}"
            )

        handle.seek(offset)
        view = memoryview(payload)
        written = 0
        while written < len(view):
            count = handle.write(view[written:])
            if not count:
                raise PartFileError(
                    f"write made no progress at offset {offset + written}"
                )
            written += count
        handle.flush()
        os.fsync(handle.fileno())
        record = self._storage.update_file_checkpoint(
            self._file_id,
            new_offset_bytes=end,
            updated_at_ns=self._now_ns(),
            expected_previous_offset_bytes=offset,
        )
        self._offset = end
        return record

    def close(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return None
