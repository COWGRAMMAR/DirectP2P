import os
import sqlite3
import time
import uuid
from pathlib import Path

from src.transfer.state import (
    FileState,
    SessionState,
    file_transition_allowed,
    session_transition_allowed,
)

from .errors import (
    StorageConflictError,
    StorageConsistencyError,
    StorageError,
    StorageNotFoundError,
    StorageTransactionError,
    StorageValidationError,
)
from .models import (
    CheckpointRecord,
    HistoryRecord,
    TransferFileRecord,
    TransferRecord,
    TransferSessionDetail,
)

# D7 defaults: chosen for checkpoint durability and simple concurrent read/write.
_PRAGMAS = (
    "PRAGMA foreign_keys = ON",
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = FULL",
    "PRAGMA busy_timeout = 5000",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns >= 0)
);

CREATE TABLE IF NOT EXISTS transfers (
    transfer_id TEXT PRIMARY KEY,
    local_device_id TEXT NOT NULL,
    peer_device_id TEXT NOT NULL,
    peer_device_name TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN ('outgoing', 'incoming')),
    session_state TEXT NOT NULL CHECK (
        session_state IN (
            'AwaitingApproval', 'Transferring', 'Paused', 'Interrupted',
            'Failed', 'Completed', 'Cancelled', 'Rejected'
        )
    ),
    created_at_ns INTEGER NOT NULL CHECK (created_at_ns >= 0),
    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns >= 0),
    completed_at_ns INTEGER NULL CHECK (completed_at_ns IS NULL OR completed_at_ns >= 0),
    session_dir TEXT NULL,
    last_error_code TEXT NULL,
    last_error_message TEXT NULL
);

CREATE TABLE IF NOT EXISTS transfer_files (
    file_id TEXT PRIMARY KEY,
    transfer_id TEXT NOT NULL REFERENCES transfers(transfer_id) ON DELETE RESTRICT,
    file_index INTEGER NOT NULL CHECK (file_index >= 0),
    original_name TEXT NOT NULL,
    final_name TEXT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    sha256_expected TEXT NOT NULL CHECK (length(sha256_expected) = 64),
    sha256_verified TEXT NULL CHECK (sha256_verified IS NULL OR length(sha256_verified) = 64),
    file_state TEXT NOT NULL CHECK (
        file_state IN (
            'Pending', 'Transferring', 'Paused', 'Interrupted',
            'Verifying', 'Completed', 'Failed', 'Cancelled', 'Skipped'
        )
    ),
    offset_bytes INTEGER NOT NULL DEFAULT 0 CHECK (offset_bytes >= 0),
    mtime_ns INTEGER NULL CHECK (mtime_ns IS NULL OR mtime_ns >= 0),
    source_path TEXT NULL,
    destination_path TEXT NULL,
    part_path TEXT NULL,
    created_at_ns INTEGER NOT NULL CHECK (created_at_ns >= 0),
    updated_at_ns INTEGER NOT NULL CHECK (updated_at_ns >= 0),
    completed_at_ns INTEGER NULL CHECK (completed_at_ns IS NULL OR completed_at_ns >= 0),
    last_error_code TEXT NULL,
    last_error_message TEXT NULL,
    CHECK (offset_bytes <= size_bytes),
    UNIQUE (transfer_id, file_index)
);

CREATE INDEX IF NOT EXISTS idx_transfers_state_updated
    ON transfers(session_state, updated_at_ns DESC);

CREATE INDEX IF NOT EXISTS idx_transfers_history
    ON transfers(direction, completed_at_ns DESC, updated_at_ns DESC);

CREATE INDEX IF NOT EXISTS idx_transfers_peer
    ON transfers(peer_device_id, updated_at_ns DESC);

CREATE INDEX IF NOT EXISTS idx_transfer_files_transfer_state
    ON transfer_files(transfer_id, file_state, file_index);

CREATE INDEX IF NOT EXISTS idx_transfer_files_transfer_offset
    ON transfer_files(transfer_id, file_id, offset_bytes);
"""

_SESSION_COLUMNS = (
    "transfer_id, local_device_id, peer_device_id, peer_device_name, direction, "
    "session_state, created_at_ns, updated_at_ns, completed_at_ns, session_dir, "
    "last_error_code, last_error_message"
)
_FILE_COLUMNS = (
    "file_id, transfer_id, file_index, original_name, final_name, size_bytes, "
    "sha256_expected, sha256_verified, file_state, offset_bytes, mtime_ns, "
    "source_path, destination_path, part_path, created_at_ns, updated_at_ns, "
    "completed_at_ns, last_error_code, last_error_message"
)
_RESUMABLE_FILE_STATES = {
    FileState.Pending.value,
    FileState.Transferring.value,
    FileState.Paused.value,
    FileState.Interrupted.value,
    FileState.Verifying.value,
    FileState.Failed.value,
}
_ACTIVE_FILE_STATES = {
    FileState.Pending.value,
    FileState.Transferring.value,
    FileState.Paused.value,
    FileState.Interrupted.value,
    FileState.Verifying.value,
}
_HISTORY_FILE_STATES = {
    FileState.Completed.value,
    FileState.Failed.value,
    FileState.Cancelled.value,
    FileState.Skipped.value,
}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _require_text(value, field):
    if not isinstance(value, str) or not value:
        raise StorageValidationError(f"{field} must be a non-empty string")
    return value


def _require_uuid(value, field):
    text = _require_text(value, field)
    try:
        parsed = uuid.UUID(text)
    except (ValueError, AttributeError, TypeError) as exc:
        raise StorageValidationError(f"{field} must be a valid UUID") from exc
    return str(parsed)


def _require_ns(value, field):
    if not _is_int(value) or value < 0:
        raise StorageValidationError(f"{field} must be a non-negative integer")
    return value


def _require_offset(value, field="offset_bytes"):
    if not _is_int(value) or value < 0:
        raise StorageValidationError(f"{field} must be a non-negative integer")
    return value


def _require_size(value, field="size_bytes"):
    if not _is_int(value) or value < 0:
        raise StorageValidationError(f"{field} must be a non-negative integer")
    return value


def _require_sha256(value, field):
    text = _require_text(value, field)
    if len(text) != 64:
        raise StorageValidationError(f"{field} must be 64 hex characters")
    try:
        int(text, 16)
    except ValueError as exc:
        raise StorageValidationError(f"{field} must be 64 hex characters") from exc
    return text.lower()


def _require_direction(value):
    text = _require_text(value, "direction")
    if text not in {"outgoing", "incoming"}:
        raise StorageValidationError("direction must be 'outgoing' or 'incoming'")
    return text


def _require_session_state(value):
    if isinstance(value, SessionState):
        return value
    if isinstance(value, str):
        try:
            return SessionState(value)
        except ValueError as exc:
            raise StorageValidationError(f"unknown session_state: {value}") from exc
    raise StorageValidationError("session_state must be SessionState or str")


def _require_file_state(value):
    if isinstance(value, FileState):
        return value
    if isinstance(value, str):
        try:
            return FileState(value)
        except ValueError as exc:
            raise StorageValidationError(f"unknown file_state: {value}") from exc
    raise StorageValidationError("file_state must be FileState or str")


def _normalize_error_message(message):
    if message is None:
        return None
    if not isinstance(message, str):
        raise StorageValidationError("error_message must be a string or None")
    # D9: keep messages bounded and avoid storing oversized payloads.
    return message[:1024]


def _normalize_error_code(code):
    if code is None:
        return None
    if not isinstance(code, str) or not code:
        raise StorageValidationError("error_code must be a non-empty string or None")
    return code


def _row_session(row):
    try:
        return TransferRecord(
            transfer_id=row["transfer_id"],
            local_device_id=row["local_device_id"],
            peer_device_id=row["peer_device_id"],
            peer_device_name=row["peer_device_name"],
            direction=row["direction"],
            session_state=SessionState(row["session_state"]),
            created_at_ns=row["created_at_ns"],
            updated_at_ns=row["updated_at_ns"],
            completed_at_ns=row["completed_at_ns"],
            session_dir=row["session_dir"],
            last_error_code=row["last_error_code"],
            last_error_message=row["last_error_message"],
        )
    except Exception as exc:
        raise StorageConsistencyError(f"invalid transfer row: {exc}") from exc


def _row_file(row):
    try:
        record = TransferFileRecord(
            file_id=row["file_id"],
            transfer_id=row["transfer_id"],
            file_index=row["file_index"],
            original_name=row["original_name"],
            final_name=row["final_name"],
            size_bytes=row["size_bytes"],
            sha256_expected=row["sha256_expected"],
            sha256_verified=row["sha256_verified"],
            file_state=FileState(row["file_state"]),
            offset_bytes=row["offset_bytes"],
            mtime_ns=row["mtime_ns"],
            source_path=row["source_path"],
            destination_path=row["destination_path"],
            part_path=row["part_path"],
            created_at_ns=row["created_at_ns"],
            updated_at_ns=row["updated_at_ns"],
            completed_at_ns=row["completed_at_ns"],
            last_error_code=row["last_error_code"],
            last_error_message=row["last_error_message"],
        )
    except Exception as exc:
        raise StorageConsistencyError(f"invalid transfer_files row: {exc}") from exc
    if record.offset_bytes > record.size_bytes:
        raise StorageConsistencyError(
            f"offset_bytes > size_bytes for file_id={record.file_id}"
        )
    return record


class Storage:
    def __init__(self, conn, db_path):
        self._conn = conn
        self._db_path = str(db_path)

    @property
    def db_path(self):
        return self._db_path

    def close(self):
        conn = self._conn
        if conn is None:
            return
        try:
            conn.close()
        except sqlite3.Error as exc:
            raise StorageError(f"failed to close storage: {exc}") from exc
        finally:
            self._conn = None

    def _require_conn(self):
        if self._conn is None:
            raise StorageError("storage is closed")
        return self._conn

    def _begin(self, immediate=False):
        conn = self._require_conn()
        stmt = "BEGIN IMMEDIATE" if immediate else "BEGIN"
        try:
            conn.execute(stmt)
        except sqlite3.Error as exc:
            raise StorageTransactionError(
                f"failed to begin transaction: {exc}"
            ) from exc

    def _commit(self):
        try:
            self._require_conn().execute("COMMIT")
        except sqlite3.Error as exc:
            self._rollback_quietly()
            raise StorageTransactionError(
                f"failed to commit transaction: {exc}"
            ) from exc

    def _rollback_quietly(self):
        conn = self._conn
        if conn is None:
            return
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def _rollback(self):
        try:
            self._require_conn().execute("ROLLBACK")
        except sqlite3.Error as exc:
            raise StorageTransactionError(
                f"failed to rollback transaction: {exc}"
            ) from exc

    def _map_db_error(self, exc):
        if isinstance(exc, sqlite3.IntegrityError):
            raise StorageConflictError(str(exc)) from exc
        if isinstance(exc, sqlite3.OperationalError):
            msg = str(exc).lower()
            if "locked" in msg or "busy" in msg or "i/o" in msg:
                raise StorageTransactionError(str(exc)) from exc
            raise StorageError(str(exc)) from exc
        if isinstance(exc, sqlite3.DatabaseError):
            raise StorageTransactionError(str(exc)) from exc
        raise StorageError(str(exc)) from exc

    def _exec(self, sql, params=()):
        try:
            return self._require_conn().execute(sql, params)
        except sqlite3.Error as exc:
            self._map_db_error(exc)

    def _executemany(self, sql, seq):
        try:
            return self._require_conn().executemany(sql, seq)
        except sqlite3.Error as exc:
            self._map_db_error(exc)

    def _query_one(self, sql, params=()):
        cur = self._exec(sql, params)
        row = cur.fetchone()
        return row

    def _query_all(self, sql, params=()):
        cur = self._exec(sql, params)
        return cur.fetchall()

    # Device identity

    def get_device_id(self):
        row = self._query_one(
            "SELECT value FROM app_metadata WHERE key = ?", ("device_id",)
        )
        if row is None:
            raise StorageNotFoundError("device_id is not initialized")
        value = row["value"]
        try:
            return _require_uuid(value, "device_id")
        except StorageValidationError as exc:
            raise StorageValidationError(f"stored device_id is invalid: {exc}") from exc

    def initialize_device_id(self, device_id=None):
        if device_id is not None:
            device_id = _require_uuid(device_id, "device_id")
        self._begin(immediate=True)
        try:
            row = self._query_one(
                "SELECT value FROM app_metadata WHERE key = ?", ("device_id",)
            )
            if row is not None:
                existing = _require_uuid(row["value"], "device_id")
                self._commit()
                return existing
            value = device_id if device_id is not None else str(uuid.uuid4())
            now = time.time_ns()
            self._exec(
                "INSERT INTO app_metadata(key, value, updated_at_ns) VALUES (?, ?, ?)",
                ("device_id", value, now),
            )
            self._commit()
            return value
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)

    # Session / file CRUD

    def _validated_transfer_values(self, record):
        if not isinstance(record, TransferRecord):
            raise StorageValidationError("record must be TransferRecord")
        transfer_id = _require_uuid(record.transfer_id, "transfer_id")
        local_device_id = _require_uuid(record.local_device_id, "local_device_id")
        peer_device_id = _require_uuid(record.peer_device_id, "peer_device_id")
        peer_device_name = _require_text(record.peer_device_name, "peer_device_name")
        direction = _require_direction(record.direction)
        session_state = _require_session_state(record.session_state)
        created_at_ns = _require_ns(record.created_at_ns, "created_at_ns")
        updated_at_ns = _require_ns(record.updated_at_ns, "updated_at_ns")
        completed_at_ns = (
            _require_ns(record.completed_at_ns, "completed_at_ns")
            if record.completed_at_ns is not None
            else None
        )
        session_dir = record.session_dir
        if session_dir is not None:
            session_dir = _require_text(session_dir, "session_dir")
        last_error_code = _normalize_error_code(record.last_error_code)
        last_error_message = _normalize_error_message(record.last_error_message)
        return (
            transfer_id,
            local_device_id,
            peer_device_id,
            peer_device_name,
            direction,
            session_state.value,
            created_at_ns,
            updated_at_ns,
            completed_at_ns,
            session_dir,
            last_error_code,
            last_error_message,
        )

    def _insert_transfer_row(self, values):
        self._exec(
            """
            INSERT INTO transfers(
                transfer_id, local_device_id, peer_device_id, peer_device_name,
                direction, session_state, created_at_ns, updated_at_ns,
                completed_at_ns, session_dir, last_error_code, last_error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )

    def create_transfer_session(self, record):
        values = self._validated_transfer_values(record)
        transfer_id = values[0]

        self._begin(immediate=True)
        try:
            self._insert_transfer_row(values)
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_session(transfer_id).transfer

    def _validated_file_rows(self, transfer_id, files):
        if not isinstance(files, list):
            raise StorageValidationError("files must be a list")
        normalized = []
        for f in files:
            if not isinstance(f, TransferFileRecord):
                raise StorageValidationError("files must contain TransferFileRecord")
            if _require_uuid(f.transfer_id, "file.transfer_id") != transfer_id:
                raise StorageValidationError("file.transfer_id must match transfer_id")
            file_id = _require_uuid(f.file_id, "file_id")
            file_index = f.file_index
            if not _is_int(file_index) or file_index < 0:
                raise StorageValidationError(
                    "file_index must be a non-negative integer"
                )
            original_name = _require_text(f.original_name, "original_name")
            final_name = (
                _require_text(f.final_name, "final_name")
                if f.final_name is not None
                else None
            )
            size_bytes = _require_size(f.size_bytes, "size_bytes")
            sha256_expected = _require_sha256(f.sha256_expected, "sha256_expected")
            sha256_verified = (
                _require_sha256(f.sha256_verified, "sha256_verified")
                if f.sha256_verified is not None
                else None
            )
            file_state = _require_file_state(f.file_state)
            if file_state != FileState.Pending:
                raise StorageValidationError("new file state must be Pending")
            offset_bytes = _require_offset(f.offset_bytes, "offset_bytes")
            if offset_bytes != 0:
                raise StorageValidationError("new file offset_bytes must be 0")
            if offset_bytes > size_bytes:
                raise StorageValidationError("offset_bytes must be <= size_bytes")
            mtime_ns = (
                _require_ns(f.mtime_ns, "mtime_ns") if f.mtime_ns is not None else None
            )
            source_path = (
                _require_text(f.source_path, "source_path")
                if f.source_path is not None
                else None
            )
            destination_path = (
                _require_text(f.destination_path, "destination_path")
                if f.destination_path is not None
                else None
            )
            part_path = (
                _require_text(f.part_path, "part_path")
                if f.part_path is not None
                else None
            )
            created_at_ns = _require_ns(f.created_at_ns, "created_at_ns")
            updated_at_ns = _require_ns(f.updated_at_ns, "updated_at_ns")
            completed_at_ns = (
                _require_ns(f.completed_at_ns, "completed_at_ns")
                if f.completed_at_ns is not None
                else None
            )
            error_code = _normalize_error_code(f.last_error_code)
            error_message = _normalize_error_message(f.last_error_message)
            normalized.append(
                (
                    file_id,
                    transfer_id,
                    file_index,
                    original_name,
                    final_name,
                    size_bytes,
                    sha256_expected,
                    sha256_verified,
                    file_state.value,
                    offset_bytes,
                    mtime_ns,
                    source_path,
                    destination_path,
                    part_path,
                    created_at_ns,
                    updated_at_ns,
                    completed_at_ns,
                    error_code,
                    error_message,
                )
            )
        return normalized

    def _insert_file_rows(self, normalized):
        self._executemany(
            """
            INSERT INTO transfer_files(
                file_id, transfer_id, file_index, original_name, final_name,
                size_bytes, sha256_expected, sha256_verified, file_state,
                offset_bytes, mtime_ns, source_path, destination_path, part_path,
                created_at_ns, updated_at_ns, completed_at_ns, last_error_code,
                last_error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            normalized,
        )

    def add_transfer_files(self, transfer_id, files):
        transfer_id = _require_uuid(transfer_id, "transfer_id")
        normalized = self._validated_file_rows(transfer_id, files)

        self._begin(immediate=True)
        try:
            row = self._query_one(
                "SELECT transfer_id FROM transfers WHERE transfer_id = ?",
                (transfer_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"transfer not found: {transfer_id}")
            self._insert_file_rows(normalized)
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_files_by_transfer(transfer_id)

    def create_transfer_with_files(self, record, files):
        values = self._validated_transfer_values(record)
        transfer_id = values[0]
        normalized = self._validated_file_rows(transfer_id, files)

        self._begin(immediate=True)
        try:
            self._insert_transfer_row(values)
            self._insert_file_rows(normalized)
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_session(transfer_id)

    def get_transfer_session(self, transfer_id):
        transfer_id = _require_uuid(transfer_id, "transfer_id")
        row = self._query_one(
            f"SELECT {_SESSION_COLUMNS} FROM transfers WHERE transfer_id = ?",
            (transfer_id,),
        )
        if row is None:
            raise StorageNotFoundError(f"transfer not found: {transfer_id}")
        transfer = _row_session(row)
        files = self.get_files_by_transfer(transfer_id)
        return TransferSessionDetail(transfer=transfer, files=files)

    def get_transfer_file(self, file_id):
        file_id = _require_uuid(file_id, "file_id")
        row = self._query_one(
            f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
            (file_id,),
        )
        if row is None:
            raise StorageNotFoundError(f"file not found: {file_id}")
        return _row_file(row)

    def get_files_by_transfer(self, transfer_id):
        transfer_id = _require_uuid(transfer_id, "transfer_id")
        row = self._query_one(
            "SELECT 1 FROM transfers WHERE transfer_id = ?", (transfer_id,)
        )
        if row is None:
            raise StorageNotFoundError(f"transfer not found: {transfer_id}")
        rows = self._query_all(
            f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE transfer_id = ? ORDER BY file_index ASC",
            (transfer_id,),
        )
        return [_row_file(r) for r in rows]

    def get_resumable_sessions(self, local_device_id=None):
        params = []
        where = "t.session_state IN ('Paused', 'Interrupted', 'Failed')"
        if local_device_id is not None:
            local_device_id = _require_uuid(local_device_id, "local_device_id")
            where += " AND t.local_device_id = ?"
            params.append(local_device_id)
        session_cols = ", ".join("t." + c.strip() for c in _SESSION_COLUMNS.split(","))
        rows = self._query_all(
            f"""
            SELECT {session_cols}
            FROM transfers t
            WHERE {where}
              AND EXISTS (
                SELECT 1 FROM transfer_files f
                WHERE f.transfer_id = t.transfer_id
                  AND f.file_state IN ('Pending','Transferring','Paused','Interrupted','Verifying','Failed')
              )
            ORDER BY t.updated_at_ns DESC
            """,
            tuple(params),
        )
        result = []
        for row in rows:
            transfer = _row_session(row)
            files = self.get_files_by_transfer(transfer.transfer_id)
            result.append(TransferSessionDetail(transfer=transfer, files=files))
        return result

    def get_sessions_by_state(self, session_state, local_device_id=None):
        state = _require_session_state(session_state)
        params = [state.value]
        where = "t.session_state = ?"
        if local_device_id is not None:
            local_device_id = _require_uuid(local_device_id, "local_device_id")
            where += " AND t.local_device_id = ?"
            params.append(local_device_id)
        session_cols = ", ".join("t." + c.strip() for c in _SESSION_COLUMNS.split(","))
        rows = self._query_all(
            f"""
            SELECT {session_cols}
            FROM transfers t
            WHERE {where}
            ORDER BY t.updated_at_ns DESC
            """,
            tuple(params),
        )
        result = []
        for row in rows:
            transfer = _row_session(row)
            files = self.get_files_by_transfer(transfer.transfer_id)
            result.append(TransferSessionDetail(transfer=transfer, files=files))
        return result

    def update_session_state(
        self,
        transfer_id,
        new_state,
        *,
        updated_at_ns,
        completed_at_ns=None,
        error_code=None,
        error_message=None,
    ):
        transfer_id = _require_uuid(transfer_id, "transfer_id")
        state = _require_session_state(new_state)
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")
        completed_at_ns = (
            _require_ns(completed_at_ns, "completed_at_ns")
            if completed_at_ns is not None
            else None
        )
        error_code = _normalize_error_code(error_code)
        error_message = _normalize_error_message(error_message)

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_SESSION_COLUMNS} FROM transfers WHERE transfer_id = ?",
                (transfer_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"transfer not found: {transfer_id}")
            current = _row_session(row)
            if not session_transition_allowed(current.session_state, state):
                raise StorageConflictError(
                    f"illegal session transition: {current.session_state.value} -> {state.value}"
                )
            self._exec(
                """
                UPDATE transfers
                SET session_state = ?, updated_at_ns = ?,
                    completed_at_ns = COALESCE(?, completed_at_ns),
                    last_error_code = ?, last_error_message = ?
                WHERE transfer_id = ?
                """,
                (
                    state.value,
                    updated_at_ns,
                    completed_at_ns,
                    error_code,
                    error_message,
                    transfer_id,
                ),
            )
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_session(transfer_id).transfer

    def update_file_state(
        self,
        file_id,
        new_state,
        *,
        updated_at_ns,
        completed_at_ns=None,
        error_code=None,
        error_message=None,
    ):
        file_id = _require_uuid(file_id, "file_id")
        state = _require_file_state(new_state)
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")
        completed_at_ns = (
            _require_ns(completed_at_ns, "completed_at_ns")
            if completed_at_ns is not None
            else None
        )
        error_code = _normalize_error_code(error_code)
        error_message = _normalize_error_message(error_message)

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
                (file_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"file not found: {file_id}")
            current = _row_file(row)
            if not file_transition_allowed(current.file_state, state):
                raise StorageConflictError(
                    f"illegal file transition: {current.file_state.value} -> {state.value}"
                )
            if (
                state == FileState.Completed
                and current.offset_bytes != current.size_bytes
            ):
                raise StorageConflictError(
                    "cannot mark file Completed when offset_bytes != size_bytes"
                )
            self._exec(
                """
                UPDATE transfer_files
                SET file_state = ?, updated_at_ns = ?,
                    completed_at_ns = COALESCE(?, completed_at_ns),
                    last_error_code = ?, last_error_message = ?
                WHERE file_id = ?
                """,
                (
                    state.value,
                    updated_at_ns,
                    completed_at_ns,
                    error_code,
                    error_message,
                    file_id,
                ),
            )
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_file(file_id)

    def update_file_checkpoint(
        self,
        file_id,
        *,
        new_offset_bytes,
        updated_at_ns,
        expected_previous_offset_bytes=None,
    ):
        file_id = _require_uuid(file_id, "file_id")
        new_offset_bytes = _require_offset(new_offset_bytes, "new_offset_bytes")
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")
        if expected_previous_offset_bytes is not None:
            expected_previous_offset_bytes = _require_offset(
                expected_previous_offset_bytes, "expected_previous_offset_bytes"
            )

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
                (file_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"file not found: {file_id}")
            current = _row_file(row)
            old = current.offset_bytes
            if (
                expected_previous_offset_bytes is not None
                and old != expected_previous_offset_bytes
            ):
                raise StorageConflictError(
                    "expected_previous_offset_bytes does not match current offset"
                )
            if new_offset_bytes > current.size_bytes:
                raise StorageValidationError("new_offset_bytes must be <= size_bytes")
            if new_offset_bytes < old:
                raise StorageConflictError(
                    "checkpoint offset cannot move backwards; use reset_file_for_retry"
                )
            if new_offset_bytes == old:
                self._commit()
                return CheckpointRecord(
                    transfer_id=current.transfer_id,
                    file_id=current.file_id,
                    offset_bytes=current.offset_bytes,
                    file_state=current.file_state,
                    updated_at_ns=current.updated_at_ns,
                )
            self._exec(
                "UPDATE transfer_files SET offset_bytes = ?, updated_at_ns = ? WHERE file_id = ?",
                (new_offset_bytes, updated_at_ns, file_id),
            )
            self._commit()
            return CheckpointRecord(
                transfer_id=current.transfer_id,
                file_id=current.file_id,
                offset_bytes=new_offset_bytes,
                file_state=current.file_state,
                updated_at_ns=updated_at_ns,
            )
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)

    def get_latest_checkpoint(self, file_id):
        file_id = _require_uuid(file_id, "file_id")
        row = self._query_one(
            f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
            (file_id,),
        )
        if row is None:
            raise StorageNotFoundError(f"file not found: {file_id}")
        current = _row_file(row)
        return CheckpointRecord(
            transfer_id=current.transfer_id,
            file_id=current.file_id,
            offset_bytes=current.offset_bytes,
            file_state=current.file_state,
            updated_at_ns=current.updated_at_ns,
        )

    def mark_file_completed(
        self,
        file_id,
        *,
        final_name,
        destination_path,
        sha256_verified,
        size_bytes,
        updated_at_ns,
        completed_at_ns,
    ):
        file_id = _require_uuid(file_id, "file_id")
        final_name = _require_text(final_name, "final_name")
        destination_path = _require_text(destination_path, "destination_path")
        sha256_verified = _require_sha256(sha256_verified, "sha256_verified")
        size_bytes = _require_size(size_bytes, "size_bytes")
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")
        completed_at_ns = _require_ns(completed_at_ns, "completed_at_ns")

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
                (file_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"file not found: {file_id}")
            current = _row_file(row)
            if current.file_state != FileState.Verifying:
                raise StorageConflictError(
                    f"mark_file_completed requires Verifying, got {current.file_state.value}"
                )
            if current.size_bytes != size_bytes:
                raise StorageConflictError("size_bytes does not match file record")
            if current.offset_bytes != current.size_bytes:
                raise StorageConflictError(
                    "file offset_bytes must equal size_bytes before completion"
                )
            if sha256_verified != current.sha256_expected.lower():
                raise StorageConflictError(
                    "sha256_verified does not match sha256_expected"
                )
            self._exec(
                """
                UPDATE transfer_files
                SET file_state = ?, final_name = ?, destination_path = ?, sha256_verified = ?,
                    offset_bytes = ?, updated_at_ns = ?, completed_at_ns = ?,
                    last_error_code = NULL, last_error_message = NULL
                WHERE file_id = ?
                """,
                (
                    FileState.Completed.value,
                    final_name,
                    destination_path,
                    sha256_verified,
                    current.size_bytes,
                    updated_at_ns,
                    completed_at_ns,
                    file_id,
                ),
            )
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_file(file_id)

    def reset_file_for_retry(self, file_id, *, updated_at_ns, reset_offset_bytes):
        file_id = _require_uuid(file_id, "file_id")
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")
        reset_offset_bytes = _require_offset(reset_offset_bytes, "reset_offset_bytes")

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
                (file_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"file not found: {file_id}")
            current = _row_file(row)
            if current.file_state != FileState.Failed:
                raise StorageConflictError(
                    f"reset_file_for_retry requires Failed, got {current.file_state.value}"
                )
            if reset_offset_bytes > current.size_bytes:
                raise StorageValidationError("reset_offset_bytes must be <= size_bytes")
            self._exec(
                """
                UPDATE transfer_files
                SET offset_bytes = ?, updated_at_ns = ?,
                    sha256_verified = NULL, final_name = NULL, destination_path = NULL,
                    completed_at_ns = NULL, last_error_code = NULL, last_error_message = NULL
                WHERE file_id = ?
                """,
                (reset_offset_bytes, updated_at_ns, file_id),
            )
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_file(file_id)

    def discard_file_partial(self, file_id, *, updated_at_ns):
        file_id = _require_uuid(file_id, "file_id")
        updated_at_ns = _require_ns(updated_at_ns, "updated_at_ns")

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_FILE_COLUMNS} FROM transfer_files WHERE file_id = ?",
                (file_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"file not found: {file_id}")
            current = _row_file(row)
            if current.file_state not in (FileState.Cancelled, FileState.Skipped):
                raise StorageConflictError(
                    "discard_file_partial requires Cancelled or Skipped, "
                    f"got {current.file_state.value}"
                )
            self._exec(
                """
                UPDATE transfer_files
                SET offset_bytes = 0, part_path = NULL, updated_at_ns = ?,
                    last_error_code = NULL, last_error_message = NULL
                WHERE file_id = ?
                """,
                (updated_at_ns, file_id),
            )
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)
        return self.get_transfer_file(file_id)

    def list_transfer_history(self, *, direction=None, limit=None, offset=0):
        if direction is not None:
            direction = _require_direction(direction)
        if limit is not None:
            if not _is_int(limit) or limit < 0:
                raise StorageValidationError(
                    "limit must be a non-negative integer or None"
                )
        if not _is_int(offset) or offset < 0:
            raise StorageValidationError("offset must be a non-negative integer")

        params = []
        file_where = "f.file_state IN ('Completed','Failed','Cancelled','Skipped')"
        session_where = "t.session_state = 'Rejected'"
        if direction is not None:
            file_where += " AND t.direction = ?"
            session_where += " AND t.direction = ?"
            params.extend([direction, direction])
        sql = f"""
            SELECT * FROM (
                SELECT
                    t.transfer_id, f.file_id, f.original_name, f.final_name,
                    f.size_bytes, f.completed_at_ns AS file_completed_at_ns,
                    t.completed_at_ns AS session_completed_at_ns,
                    f.updated_at_ns AS file_updated_at_ns,
                    t.peer_device_name, t.direction, f.file_state, f.file_index
                FROM transfer_files f
                JOIN transfers t ON t.transfer_id = f.transfer_id
                WHERE {file_where}
                UNION ALL
                SELECT
                    t.transfer_id, '', '', '',
                    0, NULL,
                    t.completed_at_ns,
                    t.updated_at_ns,
                    t.peer_device_name, t.direction, 'Rejected', 0
                FROM transfers t
                WHERE {session_where}
            )
            ORDER BY COALESCE(file_completed_at_ns, session_completed_at_ns, file_updated_at_ns) DESC,
                     file_index ASC
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(offset)
        rows = self._query_all(sql, tuple(params))
        records = []
        for row in rows:
            name = row["final_name"] or row["original_name"]
            _, ext = os.path.splitext(name)
            transfer_time_ns = row["file_completed_at_ns"]
            if transfer_time_ns is None:
                transfer_time_ns = row["session_completed_at_ns"]
            if transfer_time_ns is None:
                transfer_time_ns = row["file_updated_at_ns"]
            records.append(
                HistoryRecord(
                    transfer_id=row["transfer_id"],
                    file_id=row["file_id"],
                    name=name,
                    extension=ext.lstrip("."),
                    size_bytes=row["size_bytes"],
                    transfer_time_ns=transfer_time_ns,
                    peer_device_name=row["peer_device_name"],
                    direction=row["direction"],
                    status=row["file_state"],
                )
            )
        return records

    def _delete_transfer_rows(self, transfer_id):
        self._exec("DELETE FROM transfer_files WHERE transfer_id = ?", (transfer_id,))
        self._exec("DELETE FROM transfers WHERE transfer_id = ?", (transfer_id,))

    def delete_history_records(self, transfer_ids):
        if not isinstance(transfer_ids, list):
            raise StorageValidationError("transfer_ids must be a list")
        validated = [_require_uuid(tid, "transfer_id") for tid in transfer_ids]
        self._begin(immediate=True)
        try:
            deleted = 0
            for tid in validated:
                row = self._query_one(
                    f"SELECT {_SESSION_COLUMNS} FROM transfers WHERE transfer_id = ?",
                    (tid,),
                )
                if row is None:
                    raise StorageNotFoundError(f"transfer not found: {tid}")
                files = self._query_all(
                    "SELECT file_state FROM transfer_files WHERE transfer_id = ?",
                    (tid,),
                )
                for f in files:
                    state = f["file_state"]
                    if state in _ACTIVE_FILE_STATES:
                        raise StorageConflictError(
                            f"transfer {tid} has active/resumable files"
                        )
                    if state == FileState.Failed.value:
                        raise StorageConflictError(
                            f"transfer {tid} has Failed files; use retire_unresumable cleanup"
                        )
                self._delete_transfer_rows(tid)
                deleted += 1
            self._commit()
            return deleted
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)

    def cleanup_transfer_metadata(self, transfer_id, *, mode):
        transfer_id = _require_uuid(transfer_id, "transfer_id")
        mode = _require_text(mode, "mode")
        if mode not in {"rejected_session", "cancelled_session", "retire_unresumable"}:
            raise StorageValidationError(f"unknown cleanup mode: {mode}")

        self._begin(immediate=True)
        try:
            row = self._query_one(
                f"SELECT {_SESSION_COLUMNS} FROM transfers WHERE transfer_id = ?",
                (transfer_id,),
            )
            if row is None:
                raise StorageNotFoundError(f"transfer not found: {transfer_id}")
            transfer = _row_session(row)
            files = self._query_all(
                "SELECT file_state FROM transfer_files WHERE transfer_id = ?",
                (transfer_id,),
            )
            states = {f["file_state"] for f in files}

            if mode == "rejected_session":
                if transfer.session_state != SessionState.Rejected:
                    raise StorageConflictError(
                        "rejected_session mode requires Rejected session"
                    )
            elif mode == "cancelled_session":
                if transfer.session_state != SessionState.Cancelled:
                    raise StorageConflictError(
                        "cancelled_session mode requires Cancelled session"
                    )
                if states.intersection(_ACTIVE_FILE_STATES):
                    raise StorageConflictError(
                        "cancelled_session has active/resumable files"
                    )
            elif mode == "retire_unresumable":
                if states.intersection(_ACTIVE_FILE_STATES):
                    raise StorageConflictError(
                        "retire_unresumable has active/resumable files"
                    )
                if transfer.session_state in {
                    SessionState.Paused,
                    SessionState.Interrupted,
                    SessionState.Transferring,
                    SessionState.AwaitingApproval,
                }:
                    raise StorageConflictError(
                        "retire_unresumable requires terminal/non-active session"
                    )

            self._delete_transfer_rows(transfer_id)
            self._commit()
        except StorageError:
            self._rollback_quietly()
            raise
        except sqlite3.Error as exc:
            self._rollback_quietly()
            self._map_db_error(exc)


def open_storage(db_path):
    if isinstance(db_path, Path):
        path = db_path
    elif isinstance(db_path, str):
        if not db_path:
            raise StorageValidationError("db_path must be a non-empty string")
        path = Path(db_path)
    else:
        raise StorageValidationError("db_path must be str or Path")
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path), isolation_level=None)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise StorageError(f"failed to open storage: {exc}") from exc

    storage = Storage(conn, str(path))
    try:
        for pragma in _PRAGMAS:
            storage._exec(pragma)
        for statement in _SCHEMA.split(";"):
            if statement.strip():
                storage._exec(statement)
    except StorageError:
        storage.close()
        raise
    except sqlite3.Error as exc:
        storage.close()
        raise StorageTransactionError(f"failed to initialize storage: {exc}") from exc
    return storage
