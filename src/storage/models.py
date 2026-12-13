from dataclasses import dataclass

from src.transfer.state import FileState, SessionState


@dataclass(frozen=True)
class TransferRecord:
    transfer_id: str
    local_device_id: str
    peer_device_id: str
    peer_device_name: str
    direction: str
    session_state: SessionState
    created_at_ns: int
    updated_at_ns: int
    completed_at_ns: int | None = None
    session_dir: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None


@dataclass(frozen=True)
class TransferFileRecord:
    file_id: str
    transfer_id: str
    file_index: int
    original_name: str
    final_name: str | None
    size_bytes: int
    sha256_expected: str
    sha256_verified: str | None
    file_state: FileState
    offset_bytes: int
    mtime_ns: int | None
    source_path: str | None
    destination_path: str | None
    part_path: str | None
    created_at_ns: int
    updated_at_ns: int
    completed_at_ns: int | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None


@dataclass(frozen=True)
class TransferSessionDetail:
    transfer: TransferRecord
    files: list[TransferFileRecord]


@dataclass(frozen=True)
class CheckpointRecord:
    transfer_id: str
    file_id: str
    offset_bytes: int
    file_state: FileState
    updated_at_ns: int


@dataclass(frozen=True)
class HistoryRecord:
    transfer_id: str
    file_id: str
    name: str
    extension: str
    size_bytes: int
    transfer_time_ns: int
    peer_device_name: str
    direction: str
    status: str
    # file_id == "" marks a session-level row (e.g. a Rejected session).
