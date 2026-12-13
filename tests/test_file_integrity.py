import hashlib
import os
import tempfile
import unittest
from unittest import mock

from src.file_integrity import (
    CHUNK_SIZE,
    ChunkReadError,
    FileIntegrityError,
    SourceFingerprint,
    SourceValidationError,
    read_chunk,
    sha256_file,
    source_fingerprint,
    validate_source,
)


def write_bytes(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def set_mtime_ns(path, mtime_ns):
    os.utime(path, ns=(mtime_ns, mtime_ns))


class Sha256FileTests(unittest.TestCase):
    def test_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.bin")
            write_bytes(path, b"")
            self.assertEqual(sha256_file(path), hashlib.sha256(b"").hexdigest())

    def test_small_and_larger_than_buffer(self):
        with tempfile.TemporaryDirectory() as tmp:
            small = os.path.join(tmp, "small.bin")
            large = os.path.join(tmp, "large.bin")
            small_data = b"directp2p"
            large_data = os.urandom(70_000)
            write_bytes(small, small_data)
            write_bytes(large, large_data)
            self.assertEqual(sha256_file(small), hashlib.sha256(small_data).hexdigest())
            self.assertEqual(sha256_file(large), hashlib.sha256(large_data).hexdigest())

    def test_matches_hashlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data.bin")
            data = b"abc123\n" * 1024
            write_bytes(path, data)
            self.assertEqual(sha256_file(path), hashlib.sha256(data).hexdigest())

    def test_missing_and_unreadable_are_distinguishable(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.bin")
            with self.assertRaises(FileIntegrityError) as missing_exc:
                sha256_file(missing)
            self.assertIsInstance(missing_exc.exception.__cause__, FileNotFoundError)

            unreadable = os.path.join(tmp, "unreadable")
            os.mkdir(unreadable)
            with self.assertRaises(FileIntegrityError) as unreadable_exc:
                sha256_file(unreadable)
            self.assertIsInstance(unreadable_exc.exception.__cause__, OSError)
            self.assertNotIsInstance(
                unreadable_exc.exception.__cause__, FileNotFoundError
            )


class SourceValidationTests(unittest.TestCase):
    def test_all_metadata_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            data = b"payload"
            write_bytes(path, data)
            set_mtime_ns(path, 1_700_000_000_123_456_789)
            stat = os.stat(path)
            expected = hashlib.sha256(data).hexdigest()

            result = validate_source(
                path,
                expected_size=stat.st_size,
                expected_mtime_ns=stat.st_mtime_ns,
                expected_sha256=expected,
            )

            self.assertEqual(
                result,
                SourceFingerprint(stat.st_size, stat.st_mtime_ns, expected),
            )

    def test_size_mismatch_fails_before_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"payload")
            stat = os.stat(path)
            with mock.patch("src.file_integrity.sha256_file") as mock_hash:
                with self.assertRaises(SourceValidationError) as exc:
                    validate_source(
                        path,
                        expected_size=stat.st_size + 1,
                        expected_mtime_ns=stat.st_mtime_ns,
                        expected_sha256="0" * 64,
                    )
            self.assertEqual(exc.exception.field, "file_size")
            mock_hash.assert_not_called()

    def test_mtime_mismatch_fails_before_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"payload")
            stat = os.stat(path)
            with mock.patch("src.file_integrity.sha256_file") as mock_hash:
                with self.assertRaises(SourceValidationError) as exc:
                    validate_source(
                        path,
                        expected_size=stat.st_size,
                        expected_mtime_ns=stat.st_mtime_ns + 1,
                        expected_sha256="0" * 64,
                    )
            self.assertEqual(exc.exception.field, "mtime_ns")
            mock_hash.assert_not_called()

    def test_hash_mismatch_fails_at_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"payload")
            stat = os.stat(path)
            with self.assertRaises(SourceValidationError) as exc:
                validate_source(
                    path,
                    expected_size=stat.st_size,
                    expected_mtime_ns=stat.st_mtime_ns,
                    expected_sha256="f" * 64,
                )
            self.assertEqual(exc.exception.field, "sha256")

    def test_deleted_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gone.bin")
            write_bytes(path, b"payload")
            stat = os.stat(path)
            expected = hashlib.sha256(b"payload").hexdigest()
            os.remove(path)
            with self.assertRaises(FileIntegrityError):
                validate_source(
                    path,
                    expected_size=stat.st_size,
                    expected_mtime_ns=stat.st_mtime_ns,
                    expected_sha256=expected,
                )


class ReadChunkTests(unittest.TestCase):
    def test_sizes_and_last_chunk(self):
        with tempfile.TemporaryDirectory() as tmp:
            small = os.path.join(tmp, "small.bin")
            exact = os.path.join(tmp, "exact.bin")
            large = os.path.join(tmp, "large.bin")
            small_data = b"small"
            exact_data = bytes(range(256)) * (CHUNK_SIZE // 256)
            large_data = b"a" * CHUNK_SIZE + b"tail"
            write_bytes(small, small_data)
            write_bytes(exact, exact_data)
            write_bytes(large, large_data)

            self.assertEqual(read_chunk(small, 0), small_data)
            self.assertEqual(read_chunk(exact, 0), exact_data)
            self.assertEqual(read_chunk(large, 0), b"a" * CHUNK_SIZE)
            self.assertEqual(read_chunk(large, CHUNK_SIZE), b"tail")

    def test_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            data = b"0123456789"
            write_bytes(path, data)
            self.assertEqual(read_chunk(path, 0, 4), b"0123")
            self.assertEqual(read_chunk(path, 4, 3), b"456")
            self.assertEqual(read_chunk(path, len(data)), b"")

    def test_invalid_offsets_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"abc")
            with self.assertRaises(ChunkReadError):
                read_chunk(path, -1)
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 4)

    def test_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.bin")
            write_bytes(path, b"")
            self.assertEqual(read_chunk(path, 0), b"")

    def test_sequential_reads_cover_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "seq.bin")
            data = os.urandom(CHUNK_SIZE + 123)
            write_bytes(path, data)
            chunks = []
            offset = 0
            while True:
                chunk = read_chunk(path, offset)
                if not chunk:
                    break
                chunks.append(chunk)
                offset += len(chunk)
            self.assertEqual(b"".join(chunks), data)
            self.assertEqual(len(chunks), 2)
            self.assertEqual(len(chunks[0]), CHUNK_SIZE)
            self.assertEqual(len(chunks[1]), 123)

    def test_chunk_size_above_limit_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"abc")
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 0, CHUNK_SIZE + 1)

    def test_invalid_chunk_size_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"abc")
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 0, 0)
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 0, -1)
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 0, True)

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "missing.bin")
            with self.assertRaises(ChunkReadError):
                read_chunk(path, 0)

    def test_truncated_read_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            write_bytes(path, b"abcdef")
            real_open = open

            class ShortRead:
                def __init__(self, handle):
                    self.handle = handle

                def __enter__(self):
                    self.handle.__enter__()
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return self.handle.__exit__(exc_type, exc, tb)

                def fileno(self):
                    return self.handle.fileno()

                def seek(self, offset):
                    return self.handle.seek(offset)

                def read(self, size):
                    self.handle.read(size)
                    return b""

            def fake_open(file, mode="r", *args, **kwargs):
                handle = real_open(file, mode, *args, **kwargs)
                if file == path and "b" in mode:
                    return ShortRead(handle)
                return handle

            with mock.patch("builtins.open", side_effect=fake_open):
                with self.assertRaises(ChunkReadError):
                    read_chunk(path, 0, 4)


class SourceFingerprintTests(unittest.TestCase):
    def test_fingerprint_reports_stat_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "file.bin")
            data = b"fingerprint"
            write_bytes(path, data)
            set_mtime_ns(path, 1_700_000_000_000_000_001)
            stat = os.stat(path)
            fp = source_fingerprint(path)
            self.assertEqual(
                fp,
                SourceFingerprint(
                    stat.st_size, stat.st_mtime_ns, hashlib.sha256(data).hexdigest()
                ),
            )


if __name__ == "__main__":
    unittest.main()
