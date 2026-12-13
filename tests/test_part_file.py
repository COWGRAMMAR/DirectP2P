import os
import tempfile
import unittest
import uuid
from unittest import mock

from src.file_integrity import CHUNK_SIZE
from src.storage import (
    CheckpointRecord,
    StorageError,
    StorageNotFoundError,
    TransferFileRecord,
    TransferRecord,
    open_storage,
)
from src.transfer.part_file import (
    PartFileRecoveryError,
    PartFileStateError,
    PartFileValidationError,
    PartFileWriter,
)
from src.transfer.state import FileState, SessionState


class FakeStorage:
    def __init__(self, offset=0, events=None, update_error=None):
        self.offset = offset
        self.events = events if events is not None else []
        self.update_error = update_error
        self.get_calls = []
        self.checkpoint_calls = []

    def get_latest_checkpoint(self, file_id):
        self.get_calls.append(file_id)
        return CheckpointRecord(
            transfer_id="transfer",
            file_id=file_id,
            offset_bytes=self.offset,
            file_state=FileState.Transferring,
            updated_at_ns=0,
        )

    def update_file_checkpoint(
        self,
        file_id,
        *,
        new_offset_bytes,
        updated_at_ns,
        expected_previous_offset_bytes=None,
    ):
        self.events.append("checkpoint")
        self.checkpoint_calls.append(
            (file_id, new_offset_bytes, updated_at_ns, expected_previous_offset_bytes)
        )
        if self.update_error is not None:
            raise self.update_error
        self.offset = new_offset_bytes
        return CheckpointRecord(
            transfer_id="transfer",
            file_id=file_id,
            offset_bytes=new_offset_bytes,
            file_state=FileState.Transferring,
            updated_at_ns=updated_at_ns,
        )


class PartFileTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        self.path = os.path.join(self.dir, "file.part")

    def open_writer(
        self, expected_size=100, storage=None, file_id="file-id", now_ns=None
    ):
        storage = storage or FakeStorage()
        kwargs = {} if now_ns is None else {"now_ns": now_ns}
        writer = PartFileWriter.open(
            self.path,
            expected_size=expected_size,
            storage=storage,
            file_id=file_id,
            **kwargs,
        )
        self.addCleanup(writer.close)
        return writer, storage

    def read_file(self):
        with open(self.path, "rb") as handle:
            return handle.read()


class OpenTests(PartFileTestCase):
    def test_creates_part_file_when_checkpoint_is_zero_and_file_missing(self):
        writer, storage = self.open_writer()
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(os.path.getsize(self.path), 0)
        self.assertEqual(writer.offset, 0)
        self.assertEqual(storage.get_calls, ["file-id"])

    def test_rejects_invalid_expected_size(self):
        for value in (-1, True, 1.5, "10"):
            with self.subTest(value=value):
                with self.assertRaises(PartFileValidationError):
                    PartFileWriter.open(
                        self.path,
                        expected_size=value,
                        storage=FakeStorage(),
                        file_id="file-id",
                    )

    def test_missing_file_with_checkpoint_above_zero_fails_closed(self):
        with self.assertRaises(PartFileRecoveryError):
            PartFileWriter.open(
                self.path,
                expected_size=100,
                storage=FakeStorage(offset=10),
                file_id="file-id",
            )
        self.assertFalse(os.path.exists(self.path))

    def test_checkpoint_outside_expected_range_fails(self):
        for offset in (-1, 101):
            with self.subTest(offset=offset):
                with self.assertRaises(PartFileRecoveryError):
                    PartFileWriter.open(
                        self.path,
                        expected_size=100,
                        storage=FakeStorage(offset=offset),
                        file_id="file-id",
                    )

    def test_storage_error_propagates_unchanged(self):
        storage = mock.Mock()
        storage.get_latest_checkpoint.side_effect = StorageNotFoundError(
            "file not found"
        )
        with self.assertRaises(StorageNotFoundError):
            PartFileWriter.open(
                self.path, expected_size=100, storage=storage, file_id="file-id"
            )


class RecoveryTests(PartFileTestCase):
    def write_file(self, data):
        with open(self.path, "wb") as handle:
            handle.write(data)

    def test_equal_size_resumes_at_checkpoint_and_preserves_content(self):
        self.write_file(b"abcd")
        writer, _ = self.open_writer(storage=FakeStorage(offset=4))
        self.assertEqual(writer.offset, 4)
        self.assertEqual(self.read_file(), b"abcd")
        writer.write_chunk(4, b"XY")
        self.assertEqual(self.read_file(), b"abcdXY")

    def test_larger_size_is_truncated_to_checkpoint(self):
        self.write_file(b"abcdef")
        writer, storage = self.open_writer(storage=FakeStorage(offset=3))
        self.assertEqual(writer.offset, 3)
        self.assertEqual(self.read_file(), b"abc")
        self.assertEqual(storage.checkpoint_calls, [])

    def test_larger_size_truncate_flushes_and_fsyncs(self):
        self.write_file(b"abcdef")
        with mock.patch("src.transfer.part_file.os.fsync") as fsync:
            self.open_writer(storage=FakeStorage(offset=3))
        fsync.assert_called_once()

    def test_smaller_size_raises_and_leaves_file_untouched(self):
        self.write_file(b"ab")
        with self.assertRaises(PartFileRecoveryError):
            PartFileWriter.open(
                self.path,
                expected_size=100,
                storage=FakeStorage(offset=4),
                file_id="file-id",
            )
        self.assertEqual(self.read_file(), b"ab")

    def test_missing_file_with_checkpoint_zero_creates_it(self):
        writer, _ = self.open_writer(storage=FakeStorage(offset=0))
        self.assertEqual(writer.offset, 0)
        self.assertEqual(self.read_file(), b"")

    def test_missing_file_with_checkpoint_above_zero_creates_nothing(self):
        with self.assertRaises(PartFileRecoveryError):
            PartFileWriter.open(
                self.path,
                expected_size=100,
                storage=FakeStorage(offset=5),
                file_id="file-id",
            )
        self.assertFalse(os.path.exists(self.path))

    def test_negative_checkpoint_raises(self):
        with self.assertRaises(PartFileRecoveryError):
            PartFileWriter.open(
                self.path,
                expected_size=100,
                storage=FakeStorage(offset=-1),
                file_id="file-id",
            )

    def test_checkpoint_above_expected_size_raises(self):
        with self.assertRaises(PartFileRecoveryError):
            PartFileWriter.open(
                self.path,
                expected_size=100,
                storage=FakeStorage(offset=101),
                file_id="file-id",
            )

    def test_recovery_does_not_update_checkpoint(self):
        self.write_file(b"abcdef")
        storage = FakeStorage(offset=3)
        self.open_writer(storage=storage)
        self.assertEqual(storage.checkpoint_calls, [])
        self.assertEqual(storage.offset, 3)


class WriteChunkTests(PartFileTestCase):
    def test_first_chunk_written_at_offset_zero(self):
        writer, storage = self.open_writer(now_ns=lambda: 123)
        record = writer.write_chunk(0, b"abc")
        self.assertEqual(self.read_file(), b"abc")
        self.assertEqual(writer.offset, 3)
        self.assertEqual(record.offset_bytes, 3)
        self.assertEqual(storage.checkpoint_calls, [("file-id", 3, 123, 0)])

    def test_sequential_chunks_match_concatenation(self):
        writer, _ = self.open_writer()
        chunks = [b"hello ", b"direct", b"p2p"]
        expected = b""
        offset = 0
        for chunk in chunks:
            writer.write_chunk(offset, chunk)
            expected += chunk
            offset += len(chunk)
        self.assertEqual(self.read_file(), expected)
        self.assertEqual(writer.offset, len(expected))

    def test_write_continues_from_durable_offset(self):
        with open(self.path, "wb") as handle:
            handle.write(b"abc")
        writer, storage = self.open_writer(storage=FakeStorage(offset=3))
        self.assertEqual(writer.offset, 3)
        writer.write_chunk(3, b"def")
        self.assertEqual(self.read_file(), b"abcdef")
        self.assertEqual(storage.checkpoint_calls[-1][1], 6)

    def test_empty_file_rejects_any_non_empty_payload(self):
        writer, _ = self.open_writer(expected_size=0)
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(0, b"x")
        self.assertEqual(self.read_file(), b"")

    def test_large_payload_up_to_chunk_size(self):
        payload = os.urandom(CHUNK_SIZE)
        writer, _ = self.open_writer(expected_size=CHUNK_SIZE)
        writer.write_chunk(0, payload)
        self.assertEqual(self.read_file(), payload)
        self.assertEqual(writer.offset, CHUNK_SIZE)

    def test_rejects_negative_offset(self):
        writer, _ = self.open_writer()
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(-1, b"a")

    def test_rejects_bool_offset(self):
        writer, _ = self.open_writer()
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(True, b"a")

    def test_rejects_offset_not_matching_durable_offset(self):
        writer, _ = self.open_writer()
        with self.assertRaises(PartFileStateError):
            writer.write_chunk(5, b"a")
        self.assertEqual(self.read_file(), b"")

    def test_rejects_empty_payload(self):
        writer, _ = self.open_writer()
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(0, b"")

    def test_rejects_payload_larger_than_chunk_size(self):
        writer, _ = self.open_writer(expected_size=CHUNK_SIZE + 1)
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(0, b"x" * (CHUNK_SIZE + 1))

    def test_rejects_payload_exceeding_expected_size(self):
        writer, _ = self.open_writer(expected_size=2)
        with self.assertRaises(PartFileValidationError):
            writer.write_chunk(0, b"abc")
        self.assertEqual(self.read_file(), b"")

    def test_rejects_write_after_close(self):
        writer, _ = self.open_writer()
        writer.close()
        with self.assertRaises(PartFileStateError):
            writer.write_chunk(0, b"a")

    def test_close_is_idempotent(self):
        writer, _ = self.open_writer()
        writer.close()
        writer.close()

    def test_context_manager_closes_writer(self):
        storage = FakeStorage()
        with PartFileWriter.open(
            self.path, expected_size=10, storage=storage, file_id="file-id"
        ) as writer:
            writer.write_chunk(0, b"abc")
        with self.assertRaises(PartFileStateError):
            writer.write_chunk(3, b"d")


class DurabilityTests(PartFileTestCase):
    def test_call_order_is_write_flush_fsync_checkpoint(self):
        events = []
        storage = FakeStorage(events=events)
        writer, _ = self.open_writer(expected_size=10, storage=storage)
        handle = mock.Mock()
        handle.write.side_effect = lambda data: (events.append("write"), len(data))[1]
        handle.flush.side_effect = lambda: events.append("flush")
        writer._handle.close()
        writer._handle = handle
        with mock.patch(
            "src.transfer.part_file.os.fsync",
            side_effect=lambda fd: events.append("fsync"),
        ):
            writer.write_chunk(0, b"abc")
        self.assertEqual(events, ["write", "flush", "fsync", "checkpoint"])

    def test_checkpoint_not_called_when_write_fails(self):
        storage = FakeStorage()
        writer, _ = self.open_writer(storage=storage)
        handle = mock.Mock()
        handle.write.side_effect = OSError("disk full")
        writer._handle.close()
        writer._handle = handle
        with self.assertRaises(OSError):
            writer.write_chunk(0, b"abc")
        self.assertEqual(storage.checkpoint_calls, [])
        self.assertEqual(writer.offset, 0)

    def test_checkpoint_not_called_when_fsync_fails(self):
        storage = FakeStorage()
        writer, _ = self.open_writer(storage=storage)
        with mock.patch(
            "src.transfer.part_file.os.fsync", side_effect=OSError("fsync failed")
        ):
            with self.assertRaises(OSError):
                writer.write_chunk(0, b"abc")
        self.assertEqual(storage.checkpoint_calls, [])
        self.assertEqual(writer.offset, 0)

    def test_checkpoint_error_propagates_and_offset_stays(self):
        storage = FakeStorage(update_error=StorageError("checkpoint failed"))
        writer, _ = self.open_writer(storage=storage)
        with self.assertRaises(StorageError):
            writer.write_chunk(0, b"abc")
        self.assertEqual(writer.offset, 0)

    def test_short_write_loops_until_payload_is_written(self):
        writer, _ = self.open_writer(expected_size=10)
        real_handle = writer._handle
        calls = []

        class ShortWriteHandle:
            def seek(self, offset):
                real_handle.seek(offset)

            def write(self, data):
                part = bytes(data[:2])
                calls.append(part)
                return real_handle.write(part)

            def flush(self):
                real_handle.flush()

            def fileno(self):
                return real_handle.fileno()

            def close(self):
                real_handle.close()

        writer._handle = ShortWriteHandle()
        writer.write_chunk(0, b"abcdef")
        self.assertEqual(self.read_file(), b"abcdef")
        self.assertEqual(calls, [b"ab", b"cd", b"ef"])


def uid():
    return str(uuid.uuid4())


class RealStorageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.storage = open_storage(os.path.join(self._tmp.name, "storage.db"))
        self.addCleanup(self.storage.close)
        self.path = os.path.join(self._tmp.name, "file.part")
        self.transfer = self.storage.create_transfer_session(
            TransferRecord(
                transfer_id=uid(),
                local_device_id=uid(),
                peer_device_id=uid(),
                peer_device_name="peer",
                direction="incoming",
                session_state=SessionState.Transferring,
                created_at_ns=1,
                updated_at_ns=1,
            )
        )
        self.file = self.storage.add_transfer_files(
            self.transfer.transfer_id,
            [
                TransferFileRecord(
                    file_id=uid(),
                    transfer_id=self.transfer.transfer_id,
                    file_index=0,
                    original_name="file.bin",
                    final_name=None,
                    size_bytes=10,
                    sha256_expected="a" * 64,
                    sha256_verified=None,
                    file_state=FileState.Pending,
                    offset_bytes=0,
                    mtime_ns=None,
                    source_path=None,
                    destination_path=None,
                    part_path=self.path,
                    created_at_ns=1,
                    updated_at_ns=1,
                )
            ],
        )[0]
        self.storage.update_file_state(
            self.file.file_id, FileState.Transferring, updated_at_ns=1
        )

    def test_writes_update_real_checkpoint(self):
        with PartFileWriter.open(
            self.path,
            expected_size=self.file.size_bytes,
            storage=self.storage,
            file_id=self.file.file_id,
        ) as writer:
            writer.write_chunk(0, b"hello")
            self.assertEqual(
                self.storage.get_latest_checkpoint(self.file.file_id).offset_bytes, 5
            )
            writer.write_chunk(5, b"world")
        self.assertEqual(
            self.storage.get_latest_checkpoint(self.file.file_id).offset_bytes, 10
        )
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), b"helloworld")

    def test_writer_reopens_from_real_db_checkpoint_after_restart(self):
        with PartFileWriter.open(
            self.path,
            expected_size=self.file.size_bytes,
            storage=self.storage,
            file_id=self.file.file_id,
        ) as writer:
            writer.write_chunk(0, b"hello")

        restarted = open_storage(os.path.join(self._tmp.name, "storage.db"))
        self.addCleanup(restarted.close)
        with PartFileWriter.open(
            self.path,
            expected_size=self.file.size_bytes,
            storage=restarted,
            file_id=self.file.file_id,
        ) as writer:
            self.assertEqual(writer.offset, 5)
            writer.write_chunk(5, b"world")

        self.assertEqual(
            restarted.get_latest_checkpoint(self.file.file_id).offset_bytes, 10
        )
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), b"helloworld")


if __name__ == "__main__":
    unittest.main()
