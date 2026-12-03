import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from src.storage import (
    CheckpointRecord,
    StorageConflictError,
    StorageConsistencyError,
    StorageNotFoundError,
    StorageValidationError,
    TransferFileRecord,
    TransferRecord,
    open_storage,
)
from src.transfer.state import FileState, SessionState


def uid():
    return str(uuid.uuid4())


def ns(value=1_000):
    return value


def make_transfer(**overrides):
    values = {
        "transfer_id": uid(),
        "local_device_id": uid(),
        "peer_device_id": uid(),
        "peer_device_name": "peer",
        "direction": "incoming",
        "session_state": SessionState.AwaitingApproval,
        "created_at_ns": ns(100),
        "updated_at_ns": ns(100),
        "completed_at_ns": None,
        "session_dir": "/tmp/session",
        "last_error_code": None,
        "last_error_message": None,
    }
    values.update(overrides)
    return TransferRecord(**values)


def make_file(transfer_id, file_index=0, **overrides):
    size = overrides.pop("size_bytes", 100)
    values = {
        "file_id": uid(),
        "transfer_id": transfer_id,
        "file_index": file_index,
        "original_name": f"file-{file_index}.bin",
        "final_name": None,
        "size_bytes": size,
        "sha256_expected": "a" * 64,
        "sha256_verified": None,
        "file_state": FileState.Pending,
        "offset_bytes": 0,
        "mtime_ns": None,
        "source_path": None,
        "destination_path": None,
        "part_path": None,
        "created_at_ns": ns(100),
        "updated_at_ns": ns(100),
        "completed_at_ns": None,
        "last_error_code": None,
        "last_error_message": None,
    }
    values.update(overrides)
    return TransferFileRecord(**values)


class StorageTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "storage.db"
        self.storage = open_storage(self.db_path)

    def tearDown(self):
        self.storage.close()
        self.tmp.cleanup()

    def create_session(self, **transfer_overrides):
        record = make_transfer(**transfer_overrides)
        created = self.storage.create_transfer_session(record)
        return created

    def create_session_with_files(self, file_count=2, **transfer_overrides):
        transfer = self.create_session(**transfer_overrides)
        files = [make_file(transfer.transfer_id, i) for i in range(file_count)]
        stored = self.storage.add_transfer_files(transfer.transfer_id, files)
        return transfer, stored


class StorageSchemaTests(StorageTestCase):
    def test_schema_and_pragmas_created(self):
        conn = sqlite3.connect(self.db_path)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertIn("app_metadata", tables)
            self.assertIn("transfers", tables)
            self.assertIn("transfer_files", tables)
        finally:
            conn.close()
        fk = self.storage._require_conn().execute("PRAGMA foreign_keys").fetchone()[0]
        self.assertEqual(fk, 1)

    def test_open_storage_creates_parent_dir(self):
        db_path = Path(self.tmp.name) / "nested" / "dir" / "db.sqlite"
        storage = open_storage(db_path)
        try:
            self.assertTrue(db_path.exists())
        finally:
            storage.close()


class StorageCrudTests(StorageTestCase):
    def test_create_and_get_session_with_files(self):
        transfer, files = self.create_session_with_files()
        detail = self.storage.get_transfer_session(transfer.transfer_id)
        self.assertEqual(detail.transfer.transfer_id, transfer.transfer_id)
        self.assertEqual([f.file_index for f in detail.files], [0, 1])
        self.assertEqual(len(files), 2)
        got_file = self.storage.get_transfer_file(files[0].file_id)
        self.assertEqual(got_file.file_id, files[0].file_id)

    def test_add_transfer_files_requires_existing_transfer(self):
        missing = uid()
        with self.assertRaises(StorageNotFoundError):
            self.storage.add_transfer_files(missing, [make_file(missing, 0)])

    def test_get_unknown_session_raises(self):
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(uid())


class StorageConstraintTests(StorageTestCase):
    def test_duplicate_transfer_rejected(self):
        transfer = make_transfer(transfer_id=uid())
        self.storage.create_transfer_session(transfer)
        with self.assertRaises(StorageConflictError):
            self.storage.create_transfer_session(transfer)

    def test_duplicate_file_id_rejected(self):
        transfer = self.create_session()
        file_id = uid()
        self.storage.add_transfer_files(transfer.transfer_id, [make_file(transfer.transfer_id, 0, file_id=file_id)])
        with self.assertRaises(StorageConflictError):
            self.storage.add_transfer_files(transfer.transfer_id, [make_file(transfer.transfer_id, 1, file_id=file_id)])

    def test_duplicate_file_index_rejected(self):
        transfer = self.create_session()
        self.storage.add_transfer_files(transfer.transfer_id, [make_file(transfer.transfer_id, 0)])
        with self.assertRaises(StorageConflictError):
            self.storage.add_transfer_files(transfer.transfer_id, [make_file(transfer.transfer_id, 0)])

    def test_foreign_key_rejects_orphan_file(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO transfer_files(
                        file_id, transfer_id, file_index, original_name, final_name,
                        size_bytes, sha256_expected, sha256_verified, file_state,
                        offset_bytes, mtime_ns, source_path, destination_path, part_path,
                        created_at_ns, updated_at_ns, completed_at_ns, last_error_code, last_error_message
                    ) VALUES (?, ?, 0, 'n', NULL, 1, ?, NULL, 'Pending', 0, NULL, NULL, NULL, NULL, 1, 1, NULL, NULL, NULL)
                    """,
                    (uid(), uid(), "a" * 64),
                )
        finally:
            conn.close()


class StorageCheckpointTests(StorageTestCase):
    def test_checkpoint_update_and_get(self):
        transfer, files = self.create_session_with_files(file_count=1)
        rec = self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=40, updated_at_ns=ns(200))
        self.assertIsInstance(rec, CheckpointRecord)
        self.assertEqual(rec.offset_bytes, 40)
        latest = self.storage.get_latest_checkpoint(files[0].file_id)
        self.assertEqual(latest.offset_bytes, 40)
        self.assertEqual(latest.updated_at_ns, ns(200))

    def test_checkpoint_same_offset_is_idempotent(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200))
        rec = self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(300))
        self.assertEqual(rec.offset_bytes, 10)
        self.assertEqual(rec.updated_at_ns, ns(200))

    def test_checkpoint_rejects_backward(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=9, updated_at_ns=ns(300))

    def test_checkpoint_rejects_beyond_size(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=101, updated_at_ns=ns(200))

    def test_checkpoint_rejects_negative_or_bool(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=-1, updated_at_ns=ns(200))
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=True, updated_at_ns=ns(200))

    def test_checkpoint_expected_previous_offset(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=20, updated_at_ns=ns(300), expected_previous_offset_bytes=0
            )
        rec = self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=20, updated_at_ns=ns(300), expected_previous_offset_bytes=10
        )
        self.assertEqual(rec.offset_bytes, 20)


class StorageTransactionTests(StorageTestCase):
    def test_add_transfer_files_rolls_back_on_failure(self):
        transfer = self.create_session()
        f1 = make_file(transfer.transfer_id, 0, file_id=uid())
        f2 = make_file(transfer.transfer_id, 0, file_id=uid())  # duplicate index
        with self.assertRaises(StorageConflictError):
            self.storage.add_transfer_files(transfer.transfer_id, [f1, f2])
        files = self.storage.get_files_by_transfer(transfer.transfer_id)
        self.assertEqual(files, [])

    def test_checkpoint_commit_failure_not_persisted(self):
        _, files = self.create_session_with_files(file_count=1)
        original_commit = self.storage._commit

        def fail_commit():
            self.storage._rollback_quietly()
            raise StorageConflictError("simulated commit failure")

        self.storage._commit = fail_commit
        try:
            with self.assertRaises(StorageConflictError):
                self.storage.update_file_checkpoint(files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200))
        finally:
            self.storage._commit = original_commit
        latest = self.storage.get_latest_checkpoint(files[0].file_id)
        self.assertEqual(latest.offset_bytes, 0)


class StorageStateUpdateTests(StorageTestCase):
    def test_update_session_state(self):
        transfer = self.create_session()
        updated = self.storage.update_session_state(
            transfer.transfer_id, SessionState.Transferring, updated_at_ns=ns(200)
        )
        self.assertEqual(updated.session_state, SessionState.Transferring)

    def test_update_file_state_rejects_completed_with_partial_offset(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(files[0].file_id, FileState.Completed, updated_at_ns=ns(200))

    def test_mark_file_completed_happy_path(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.storage.update_file_checkpoint(fid, new_offset_bytes=100, updated_at_ns=ns(200))
        done = self.storage.mark_file_completed(
            fid,
            final_name="final.bin",
            destination_path="/dst/final.bin",
            sha256_verified="a" * 64,
            size_bytes=100,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )
        self.assertEqual(done.file_state, FileState.Completed)
        self.assertEqual(done.final_name, "final.bin")
        self.assertEqual(done.offset_bytes, 100)

    def test_mark_file_completed_hash_mismatch(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.storage.update_file_checkpoint(fid, new_offset_bytes=100, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.mark_file_completed(
                fid,
                final_name="final.bin",
                destination_path="/dst/final.bin",
                sha256_verified="b" * 64,
                size_bytes=100,
                updated_at_ns=ns(300),
                completed_at_ns=ns(300),
            )

    def test_mark_file_completed_rejects_partial_offset(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageConflictError):
            self.storage.mark_file_completed(
                files[0].file_id,
                final_name="final.bin",
                destination_path="/dst/final.bin",
                sha256_verified="a" * 64,
                size_bytes=100,
                updated_at_ns=ns(300),
                completed_at_ns=ns(300),
            )

    def test_reset_file_for_retry(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.storage.update_file_checkpoint(fid, new_offset_bytes=50, updated_at_ns=ns(200))
        reset = self.storage.reset_file_for_retry(fid, updated_at_ns=ns(300), reset_offset_bytes=0)
        self.assertEqual(reset.offset_bytes, 0)
        self.assertIsNone(reset.completed_at_ns)


class StorageResumableTests(StorageTestCase):
    def test_get_resumable_sessions_filters_and_returns(self):
        local = uid()
        t1, files1 = self.create_session_with_files(file_count=1, local_device_id=local, session_state=SessionState.Interrupted)
        self.storage.update_file_state(files1[0].file_id, FileState.Interrupted, updated_at_ns=ns(200))
        self.storage.update_session_state(t1.transfer_id, SessionState.Interrupted, updated_at_ns=ns(200))

        t2, files2 = self.create_session_with_files(file_count=1, local_device_id=local, session_state=SessionState.Completed)
        self.storage.update_file_checkpoint(files2[0].file_id, new_offset_bytes=100, updated_at_ns=ns(200))
        self.storage.mark_file_completed(files2[0].file_id, final_name="f", destination_path="/d/f", sha256_verified="a"*64, size_bytes=100, updated_at_ns=ns(300), completed_at_ns=ns(300))
        self.storage.update_session_state(t2.transfer_id, SessionState.Completed, updated_at_ns=ns(300), completed_at_ns=ns(300))

        t3, files3 = self.create_session_with_files(file_count=1, local_device_id=uid(), session_state=SessionState.Paused)
        self.storage.update_file_state(files3[0].file_id, FileState.Paused, updated_at_ns=ns(200))
        self.storage.update_session_state(t3.transfer_id, SessionState.Paused, updated_at_ns=ns(200))

        resumable = self.storage.get_resumable_sessions(local_device_id=local)
        ids = {d.transfer.transfer_id for d in resumable}
        self.assertIn(t1.transfer_id, ids)
        self.assertNotIn(t2.transfer_id, ids)
        self.assertNotIn(t3.transfer_id, ids)


class StorageDeviceIdentityTests(StorageTestCase):
    def test_initialize_device_id_persists_across_reopen(self):
        device_id = self.storage.initialize_device_id()
        self.assertEqual(len(device_id), 36)
        self.storage.close()
        self.storage = open_storage(self.db_path)
        self.assertEqual(self.storage.get_device_id(), device_id)
        self.assertEqual(self.storage.initialize_device_id(), device_id)

    def test_initialize_existing_device_id_ignores_new_value(self):
        first = self.storage.initialize_device_id()
        other = uid()
        self.assertEqual(self.storage.initialize_device_id(other), first)
        self.assertEqual(self.storage.get_device_id(), first)


class StorageHistoryCleanupTests(StorageTestCase):
    def test_list_transfer_history_and_filters(self):
        t, files = self.create_session_with_files(file_count=1, direction="incoming")
        fid = files[0].file_id
        self.storage.update_file_checkpoint(fid, new_offset_bytes=100, updated_at_ns=ns(200))
        self.storage.mark_file_completed(fid, final_name="done.bin", destination_path="/d/done.bin", sha256_verified="a"*64, size_bytes=100, updated_at_ns=ns(300), completed_at_ns=ns(300))

        records = self.storage.list_transfer_history()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].status, FileState.Completed.value)
        self.assertEqual(records[0].direction, "incoming")
        self.assertEqual(records[0].extension, "bin")
        self.assertEqual(self.storage.list_transfer_history(direction="outgoing"), [])

        with self.assertRaises(StorageValidationError):
            self.storage.list_transfer_history(direction="sideways")
        with self.assertRaises(StorageValidationError):
            self.storage.list_transfer_history(limit=-1)
        with self.assertRaises(StorageValidationError):
            self.storage.list_transfer_history(offset=-1)

    def test_delete_history_records_rejects_active_and_failed(self):
        t1, files1 = self.create_session_with_files(file_count=1, session_state=SessionState.Interrupted)
        self.storage.update_file_state(files1[0].file_id, FileState.Interrupted, updated_at_ns=ns(200))
        self.storage.update_session_state(t1.transfer_id, SessionState.Interrupted, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.delete_history_records([t1.transfer_id])

        t2, files2 = self.create_session_with_files(file_count=1, session_state=SessionState.Failed)
        self.storage.update_file_state(files2[0].file_id, FileState.Failed, updated_at_ns=ns(200), error_code="x", error_message="y")
        self.storage.update_session_state(t2.transfer_id, SessionState.Failed, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.delete_history_records([t2.transfer_id])

    def test_cleanup_rejected_cancelled_and_retire_unresumable(self):
        t, _ = self.create_session_with_files(file_count=1, session_state=SessionState.Rejected)
        self.storage.update_session_state(t.transfer_id, SessionState.Rejected, updated_at_ns=ns(200))
        self.storage.cleanup_transfer_metadata(t.transfer_id, mode="rejected_session")
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(t.transfer_id)

        tc, filesc = self.create_session_with_files(file_count=1, session_state=SessionState.Cancelled)
        self.storage.update_file_state(filesc[0].file_id, FileState.Cancelled, updated_at_ns=ns(200))
        self.storage.update_session_state(tc.transfer_id, SessionState.Cancelled, updated_at_ns=ns(200))
        self.storage.cleanup_transfer_metadata(tc.transfer_id, mode="cancelled_session")
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(tc.transfer_id)

        t2, files2 = self.create_session_with_files(file_count=1, session_state=SessionState.Failed)
        self.storage.update_file_state(files2[0].file_id, FileState.Failed, updated_at_ns=ns(200))
        self.storage.update_session_state(t2.transfer_id, SessionState.Failed, updated_at_ns=ns(200))
        self.storage.cleanup_transfer_metadata(t2.transfer_id, mode="retire_unresumable")
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(t2.transfer_id)

    def test_cleanup_does_not_touch_final_file(self):
        t, files = self.create_session_with_files(file_count=1, session_state=SessionState.Completed)
        fid = files[0].file_id
        self.storage.update_file_checkpoint(fid, new_offset_bytes=100, updated_at_ns=ns(200))
        self.storage.mark_file_completed(fid, final_name="done.bin", destination_path="/d/done.bin", sha256_verified="a"*64, size_bytes=100, updated_at_ns=ns(300), completed_at_ns=ns(300))
        self.storage.update_session_state(t.transfer_id, SessionState.Completed, updated_at_ns=ns(300), completed_at_ns=ns(300))

        final_file = Path(self.tmp.name) / "final.bin"
        final_file.write_bytes(b"payload")
        deleted = self.storage.delete_history_records([t.transfer_id])
        self.assertEqual(deleted, 1)
        self.assertTrue(final_file.exists())


if __name__ == "__main__":
    unittest.main()
