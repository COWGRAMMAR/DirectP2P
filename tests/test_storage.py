import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from src.storage import (
    CheckpointRecord,
    StorageConflictError,
    StorageConsistencyError,
    StorageNotFoundError,
    StorageTransactionError,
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

    def start_file(self, file_id):
        return self.storage.update_file_state(
            file_id, FileState.Transferring, updated_at_ns=ns(150)
        )

    def verify_file(self, file_id, offset=None):
        if offset is not None:
            self.storage.update_file_checkpoint(
                file_id, new_offset_bytes=offset, updated_at_ns=ns(160)
            )
        return self.storage.update_file_state(
            file_id, FileState.Verifying, updated_at_ns=ns(170)
        )

    def fail_file(self, file_id, **error):
        return self.storage.update_file_state(
            file_id, FileState.Failed, updated_at_ns=ns(180), **error
        )

    def complete_file(self, file_id):
        record = self.storage.get_transfer_file(file_id)
        self.start_file(file_id)
        self.storage.update_file_checkpoint(
            file_id, new_offset_bytes=record.size_bytes, updated_at_ns=ns(160)
        )
        self.verify_file(file_id)
        return self.storage.mark_file_completed(
            file_id,
            final_name=record.original_name,
            destination_path="/dst/" + record.original_name,
            sha256_verified=record.sha256_expected,
            size_bytes=record.size_bytes,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )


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
        self.storage.add_transfer_files(
            transfer.transfer_id, [make_file(transfer.transfer_id, 0, file_id=file_id)]
        )
        with self.assertRaises(StorageConflictError):
            self.storage.add_transfer_files(
                transfer.transfer_id,
                [make_file(transfer.transfer_id, 1, file_id=file_id)],
            )

    def test_duplicate_file_index_rejected(self):
        transfer = self.create_session()
        self.storage.add_transfer_files(
            transfer.transfer_id, [make_file(transfer.transfer_id, 0)]
        )
        with self.assertRaises(StorageConflictError):
            self.storage.add_transfer_files(
                transfer.transfer_id, [make_file(transfer.transfer_id, 0)]
            )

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
        rec = self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=40, updated_at_ns=ns(200)
        )
        self.assertIsInstance(rec, CheckpointRecord)
        self.assertEqual(rec.offset_bytes, 40)
        latest = self.storage.get_latest_checkpoint(files[0].file_id)
        self.assertEqual(latest.offset_bytes, 40)
        self.assertEqual(latest.updated_at_ns, ns(200))

    def test_checkpoint_same_offset_is_idempotent(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200)
        )
        rec = self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(300)
        )
        self.assertEqual(rec.offset_bytes, 10)
        self.assertEqual(rec.updated_at_ns, ns(200))

    def test_checkpoint_rejects_backward(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200)
        )
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=9, updated_at_ns=ns(300)
            )

    def test_checkpoint_rejects_beyond_size(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=101, updated_at_ns=ns(200)
            )

    def test_checkpoint_rejects_negative_or_bool(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=-1, updated_at_ns=ns(200)
            )
        with self.assertRaises(StorageValidationError):
            self.storage.update_file_checkpoint(
                files[0].file_id, new_offset_bytes=True, updated_at_ns=ns(200)
            )

    def test_checkpoint_expected_previous_offset(self):
        _, files = self.create_session_with_files(file_count=1)
        self.storage.update_file_checkpoint(
            files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200)
        )
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_checkpoint(
                files[0].file_id,
                new_offset_bytes=20,
                updated_at_ns=ns(300),
                expected_previous_offset_bytes=0,
            )
        rec = self.storage.update_file_checkpoint(
            files[0].file_id,
            new_offset_bytes=20,
            updated_at_ns=ns(300),
            expected_previous_offset_bytes=10,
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

    def test_create_transfer_with_files_is_atomic(self):
        transfer = make_transfer()
        f1 = make_file(transfer.transfer_id, 0, file_id=uid())
        f2 = make_file(transfer.transfer_id, 0, file_id=uid())  # duplicate index
        with self.assertRaises(StorageConflictError):
            self.storage.create_transfer_with_files(transfer, [f1, f2])
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(transfer.transfer_id)

    def test_storage_transaction_failure_maps_error(self):
        transfer = make_transfer()
        files = [make_file(transfer.transfer_id, 0)]
        with mock.patch.object(
            self.storage,
            "_insert_transfer_row",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            with self.assertRaises(StorageTransactionError):
                self.storage.create_transfer_with_files(transfer, files)
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(transfer.transfer_id)

    def test_checkpoint_commit_failure_not_persisted(self):
        _, files = self.create_session_with_files(file_count=1)
        original_commit = self.storage._commit

        def fail_commit():
            self.storage._rollback_quietly()
            raise StorageConflictError("simulated commit failure")

        self.storage._commit = fail_commit
        try:
            with self.assertRaises(StorageConflictError):
                self.storage.update_file_checkpoint(
                    files[0].file_id, new_offset_bytes=10, updated_at_ns=ns(200)
                )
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
        fid = files[0].file_id
        self.start_file(fid)
        self.verify_file(fid)
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(
                fid, FileState.Completed, updated_at_ns=ns(200)
            )

    def test_mark_file_completed_happy_path(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.start_file(fid)
        self.verify_file(fid, offset=100)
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
        self.start_file(fid)
        self.verify_file(fid, offset=100)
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
        self.start_file(files[0].file_id)
        self.verify_file(files[0].file_id)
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
        self.start_file(fid)
        self.storage.update_file_checkpoint(
            fid, new_offset_bytes=50, updated_at_ns=ns(200)
        )
        self.fail_file(fid)
        reset = self.storage.reset_file_for_retry(
            fid, updated_at_ns=ns(300), reset_offset_bytes=0
        )
        self.assertEqual(reset.offset_bytes, 0)
        self.assertIsNone(reset.completed_at_ns)

    def test_update_file_state_rejects_completed_to_transferring(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.complete_file(fid)
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(
                fid, FileState.Transferring, updated_at_ns=ns(400)
            )

    def test_update_file_state_rejects_skipped_to_failed(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.storage.update_file_state(fid, FileState.Skipped, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(fid, FileState.Failed, updated_at_ns=ns(300))

    def test_update_file_state_rejects_cancelled_to_transferring(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.storage.update_file_state(fid, FileState.Cancelled, updated_at_ns=ns(200))
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(
                fid, FileState.Transferring, updated_at_ns=ns(300)
            )

    def test_update_file_state_rejects_pending_to_failed(self):
        _, files = self.create_session_with_files(file_count=1)
        with self.assertRaises(StorageConflictError):
            self.storage.update_file_state(
                files[0].file_id, FileState.Failed, updated_at_ns=ns(200)
            )

    def test_update_file_state_allows_interrupted_self_edge(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.start_file(fid)
        self.storage.update_file_state(
            fid, FileState.Interrupted, updated_at_ns=ns(200)
        )
        updated = self.storage.update_file_state(
            fid, FileState.Interrupted, updated_at_ns=ns(300)
        )
        self.assertEqual(updated.file_state, FileState.Interrupted)

    def test_reset_file_for_retry_rejects_completed(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.complete_file(fid)
        with self.assertRaises(StorageConflictError):
            self.storage.reset_file_for_retry(
                fid, updated_at_ns=ns(400), reset_offset_bytes=0
            )

    def test_reset_file_for_retry_clears_metadata(self):
        transfer = self.create_session()
        seeded = make_file(
            transfer.transfer_id,
            final_name="old.bin",
            sha256_verified="a" * 64,
            destination_path="/old/bin",
        )
        self.storage.add_transfer_files(transfer.transfer_id, [seeded])
        self.start_file(seeded.file_id)
        self.fail_file(seeded.file_id, error_code="E", error_message="bad hash")
        reset = self.storage.reset_file_for_retry(
            seeded.file_id, updated_at_ns=ns(400), reset_offset_bytes=10
        )
        self.assertEqual(reset.offset_bytes, 10)
        self.assertIsNone(reset.sha256_verified)
        self.assertIsNone(reset.final_name)
        self.assertIsNone(reset.destination_path)
        self.assertIsNone(reset.completed_at_ns)
        self.assertIsNone(reset.last_error_code)
        self.assertIsNone(reset.last_error_message)

    def test_mark_file_completed_requires_verifying(self):
        _, files = self.create_session_with_files(file_count=1)
        fid = files[0].file_id
        self.start_file(fid)
        self.storage.update_file_checkpoint(
            fid, new_offset_bytes=100, updated_at_ns=ns(160)
        )
        with self.assertRaises(StorageConflictError):
            self.storage.mark_file_completed(
                fid,
                final_name="final.bin",
                destination_path="/dst/final.bin",
                sha256_verified="a" * 64,
                size_bytes=100,
                updated_at_ns=ns(300),
                completed_at_ns=ns(300),
            )

    def test_add_transfer_files_rejects_non_pending(self):
        transfer = self.create_session()
        with self.assertRaises(StorageValidationError):
            self.storage.add_transfer_files(
                transfer.transfer_id,
                [make_file(transfer.transfer_id, file_state=FileState.Transferring)],
            )

    def test_update_session_state_rejects_terminal_reentry(self):
        transfer = self.create_session(session_state=SessionState.Completed)
        with self.assertRaises(StorageConflictError):
            self.storage.update_session_state(
                transfer.transfer_id, SessionState.Transferring, updated_at_ns=ns(200)
            )

    def test_update_preserves_completed_at_ns(self):
        transfer = self.create_session(
            session_state=SessionState.Interrupted, completed_at_ns=ns(500)
        )
        updated = self.storage.update_session_state(
            transfer.transfer_id, SessionState.Interrupted, updated_at_ns=ns(600)
        )
        self.assertEqual(updated.completed_at_ns, ns(500))

    def test_update_provided_completed_at_ns_overwrites(self):
        transfer = self.create_session(completed_at_ns=ns(500))
        updated = self.storage.update_session_state(
            transfer.transfer_id,
            SessionState.Transferring,
            updated_at_ns=ns(600),
            completed_at_ns=ns(700),
        )
        self.assertEqual(updated.completed_at_ns, ns(700))


class StorageDiscardPartialTests(StorageTestCase):
    def seed_file(self, *, size_bytes=100):
        transfer = self.create_session()
        seeded = make_file(
            transfer.transfer_id,
            0,
            size_bytes=size_bytes,
            part_path="/tmp/session/file.part",
        )
        return self.storage.add_transfer_files(transfer.transfer_id, [seeded])[0]

    def test_discard_from_cancelled_clears_partial(self):
        stored = self.seed_file()
        fid = stored.file_id
        self.storage.update_file_checkpoint(
            fid, new_offset_bytes=40, updated_at_ns=ns(200)
        )
        self.storage.update_file_state(
            fid,
            FileState.Cancelled,
            updated_at_ns=ns(300),
            error_code="E",
            error_message="cancelled",
        )
        record = self.storage.discard_file_partial(fid, updated_at_ns=ns(400))
        self.assertEqual(record.file_state, FileState.Cancelled)
        self.assertEqual(record.offset_bytes, 0)
        self.assertIsNone(record.part_path)
        self.assertIsNone(record.last_error_code)
        self.assertIsNone(record.last_error_message)
        self.assertEqual(record.updated_at_ns, ns(400))

    def test_discard_from_skipped_clears_partial(self):
        stored = self.seed_file()
        fid = stored.file_id
        self.storage.update_file_checkpoint(
            fid, new_offset_bytes=50, updated_at_ns=ns(200)
        )
        self.storage.update_file_state(fid, FileState.Skipped, updated_at_ns=ns(300))
        record = self.storage.discard_file_partial(fid, updated_at_ns=ns(400))
        self.assertEqual(record.file_state, FileState.Skipped)
        self.assertEqual(record.offset_bytes, 0)
        self.assertIsNone(record.part_path)

    def test_discard_rejects_completed_and_transferring(self):
        _, files = self.create_session_with_files(file_count=2)
        self.complete_file(files[0].file_id)
        with self.assertRaises(StorageConflictError):
            self.storage.discard_file_partial(files[0].file_id, updated_at_ns=ns(400))
        self.start_file(files[1].file_id)
        with self.assertRaises(StorageConflictError):
            self.storage.discard_file_partial(files[1].file_id, updated_at_ns=ns(400))

    def test_discard_rejects_unknown_file(self):
        with self.assertRaises(StorageNotFoundError):
            self.storage.discard_file_partial(uid(), updated_at_ns=ns(400))


class StorageResumableTests(StorageTestCase):
    def test_get_resumable_sessions_filters_and_returns(self):
        local = uid()
        t1, files1 = self.create_session_with_files(
            file_count=1, local_device_id=local, session_state=SessionState.Interrupted
        )
        self.start_file(files1[0].file_id)
        self.storage.update_file_state(
            files1[0].file_id, FileState.Interrupted, updated_at_ns=ns(200)
        )
        self.storage.update_session_state(
            t1.transfer_id, SessionState.Interrupted, updated_at_ns=ns(200)
        )

        t2, files2 = self.create_session_with_files(
            file_count=1, local_device_id=local, session_state=SessionState.Transferring
        )
        self.complete_file(files2[0].file_id)
        self.storage.update_session_state(
            t2.transfer_id,
            SessionState.Completed,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )

        t3, files3 = self.create_session_with_files(
            file_count=1, local_device_id=uid(), session_state=SessionState.Transferring
        )
        self.start_file(files3[0].file_id)
        self.storage.update_file_state(
            files3[0].file_id, FileState.Paused, updated_at_ns=ns(200)
        )
        self.storage.update_session_state(
            t3.transfer_id, SessionState.Paused, updated_at_ns=ns(200)
        )

        resumable = self.storage.get_resumable_sessions(local_device_id=local)
        ids = {d.transfer.transfer_id for d in resumable}
        self.assertIn(t1.transfer_id, ids)
        self.assertNotIn(t2.transfer_id, ids)
        self.assertNotIn(t3.transfer_id, ids)

    def test_get_sessions_by_state_filters_local_device(self):
        local = uid()
        t1, files1 = self.create_session_with_files(
            file_count=1,
            local_device_id=local,
            session_state=SessionState.Transferring,
        )
        self.start_file(files1[0].file_id)
        self.create_session_with_files(
            file_count=1,
            local_device_id=uid(),
            session_state=SessionState.Transferring,
        )

        found = self.storage.get_sessions_by_state(
            SessionState.Transferring, local_device_id=local
        )
        self.assertEqual([d.transfer.transfer_id for d in found], [t1.transfer_id])
        self.assertEqual(found[0].files[0].file_state, FileState.Transferring)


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
        self.start_file(fid)
        self.verify_file(fid, offset=100)
        self.storage.mark_file_completed(
            fid,
            final_name="done.bin",
            destination_path="/d/done.bin",
            sha256_verified="a" * 64,
            size_bytes=100,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )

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

    def test_history_shows_rejected_session_row(self):
        rejected, _ = self.create_session_with_files(
            file_count=1,
            direction="incoming",
            session_state=SessionState.AwaitingApproval,
        )
        self.storage.update_session_state(
            rejected.transfer_id,
            SessionState.Rejected,
            updated_at_ns=ns(200),
            completed_at_ns=ns(200),
        )

        completed, files = self.create_session_with_files(
            file_count=1, direction="incoming"
        )
        fid = files[0].file_id
        self.start_file(fid)
        self.verify_file(fid, offset=100)
        self.storage.mark_file_completed(
            fid,
            final_name="done.bin",
            destination_path="/d/done.bin",
            sha256_verified="a" * 64,
            size_bytes=100,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )

        records = self.storage.list_transfer_history()
        self.assertEqual(
            [record.status for record in records],
            [FileState.Completed.value, "Rejected"],
        )
        session_row = records[1]
        self.assertEqual(session_row.transfer_id, rejected.transfer_id)
        self.assertEqual(session_row.file_id, "")
        self.assertEqual(session_row.name, "")
        self.assertEqual(session_row.size_bytes, 0)
        self.assertEqual(session_row.direction, "incoming")
        self.assertEqual(session_row.transfer_time_ns, ns(200))
        self.assertEqual(self.storage.list_transfer_history(direction="outgoing"), [])

    def test_delete_history_records_rejects_active_and_failed(self):
        t1, files1 = self.create_session_with_files(
            file_count=1, session_state=SessionState.Interrupted
        )
        self.start_file(files1[0].file_id)
        self.storage.update_file_state(
            files1[0].file_id, FileState.Interrupted, updated_at_ns=ns(200)
        )
        self.storage.update_session_state(
            t1.transfer_id, SessionState.Interrupted, updated_at_ns=ns(200)
        )
        with self.assertRaises(StorageConflictError):
            self.storage.delete_history_records([t1.transfer_id])

        t2, files2 = self.create_session_with_files(
            file_count=1, session_state=SessionState.Transferring
        )
        self.start_file(files2[0].file_id)
        self.fail_file(files2[0].file_id, error_code="x", error_message="y")
        self.storage.update_session_state(
            t2.transfer_id, SessionState.Failed, updated_at_ns=ns(200)
        )
        with self.assertRaises(StorageConflictError):
            self.storage.delete_history_records([t2.transfer_id])

    def test_cleanup_rejected_cancelled_and_retire_unresumable(self):
        t, _ = self.create_session_with_files(file_count=1)
        self.storage.update_session_state(
            t.transfer_id, SessionState.Rejected, updated_at_ns=ns(200)
        )
        self.storage.cleanup_transfer_metadata(t.transfer_id, mode="rejected_session")
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(t.transfer_id)

        tc, filesc = self.create_session_with_files(file_count=1)
        self.storage.update_file_state(
            filesc[0].file_id, FileState.Cancelled, updated_at_ns=ns(200)
        )
        self.storage.update_session_state(
            tc.transfer_id, SessionState.Cancelled, updated_at_ns=ns(200)
        )
        self.storage.cleanup_transfer_metadata(tc.transfer_id, mode="cancelled_session")
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(tc.transfer_id)

        t2, files2 = self.create_session_with_files(
            file_count=1, session_state=SessionState.Transferring
        )
        self.start_file(files2[0].file_id)
        self.fail_file(files2[0].file_id)
        self.storage.update_session_state(
            t2.transfer_id, SessionState.Failed, updated_at_ns=ns(200)
        )
        self.storage.cleanup_transfer_metadata(
            t2.transfer_id, mode="retire_unresumable"
        )
        with self.assertRaises(StorageNotFoundError):
            self.storage.get_transfer_session(t2.transfer_id)

    def test_cleanup_does_not_touch_final_file(self):
        t, files = self.create_session_with_files(
            file_count=1, session_state=SessionState.Transferring
        )
        self.complete_file(files[0].file_id)
        self.storage.update_session_state(
            t.transfer_id,
            SessionState.Completed,
            updated_at_ns=ns(300),
            completed_at_ns=ns(300),
        )

        final_file = Path(self.tmp.name) / "final.bin"
        final_file.write_bytes(b"payload")
        deleted = self.storage.delete_history_records([t.transfer_id])
        self.assertEqual(deleted, 1)
        self.assertTrue(final_file.exists())


if __name__ == "__main__":
    unittest.main()
