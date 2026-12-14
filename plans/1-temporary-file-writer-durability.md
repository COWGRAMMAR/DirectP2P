# Plan 1: Temporary File Writer dan Durability

Status: selesai dan terverifikasi per 11 Desember 2026 (Tahap 1-4). Diimplementasikan oleh sesi ini: `src/transfer/part_file.py`, `tests/test_part_file.py`, update `docs/struktur-file.md`. Hasil suite: 130 test lulus dengan interpreter `%LOCALAPPDATA%\DirectP2P\.venv\Scripts\python.exe`.
Sumber: `docs/DirectP2P-MVP-v4.md` (7.3, 8.2, 9.1, 9.3, 9.4), `docs/PROTOCOL_CONTRACT.md`, `docs/storage-contract.md` (4.1-4.5).

## Tujuan

Menyediakan penulis file sementara `.part` pada sisi penerima bersama mekanisme durability chunk dan recovery terhadap checkpoint Storage. Modul ini menjadi dependency Receiver Engine, bukan engine itu sendiri.

## Batas cakupan

Masuk cakupan:
- Modul baru `src/transfer/part_file.py`.
- Test baru `tests/test_part_file.py`.
- Update `docs/struktur-file.md` untuk dua file baru.

Tidak masuk cakupan:
- Sender Engine dan Receiver Engine.
- Protokol ACK dan perubahan `src/network/protocol.py`.
- UI, discovery, `main.py`.
- Perubahan schema atau implementasi SQLite kedua.
- Perubahan state machine.
- `git add`, `git commit`, `git push`.

## Dependency yang benar-benar tersedia

- `src/file_integrity.py`: `CHUNK_SIZE` (1 MiB).
- `src/storage/store.py`: `Storage.get_latest_checkpoint(file_id)` dan `Storage.update_file_checkpoint(file_id, *, new_offset_bytes, updated_at_ns, expected_previous_offset_bytes=None)`.
- `src/storage/models.py`: `CheckpointRecord`, `TransferFileRecord` (`part_path`, `file_id`, `size_bytes`).
- `src/storage/errors.py`: `StorageError` dan subclass.
- `src/transfer/state.py`: tidak dipakai modul ini.

## API yang direncanakan

```python
class PartFileError(Exception): ...
class PartFileValidationError(PartFileError): ...
class PartFileStateError(PartFileError): ...      # handle tertutup, offset tidak sesuai
class PartFileRecoveryError(PartFileError): ...   # .part vs checkpoint tidak konsisten

class PartFileWriter:
    @classmethod
    def open(cls, path, *, expected_size, storage, file_id,
             now_ns=time.time_ns) -> "PartFileWriter"

    @property
    def offset(self) -> int          # offset durable terakhir

    def write_chunk(self, offset, payload) -> CheckpointRecord

    def close(self) -> None         # idempotent
    def __enter__(self)
    def __exit__(self, exc_type, exc, tb)
```

Contoh pemakaian oleh Receiver Engine:

```python
with PartFileWriter.open(record.part_path, expected_size=record.size_bytes,
                         storage=storage, file_id=record.file_id) as writer:
    checkpoint = writer.write_chunk(offset, payload)
    # ACK dikirim engine setelah checkpoint berhasil
```

## Tahapan

### Tahap 1: Writer dan validasi dasar

- Buat `.part` bila checkpoint 0 dan file belum ada, buka `r+b`, posisikan di offset checkpoint.
- Validasi: `expected_size` int >= 0; offset int non-negatif (bukan bool); offset harus sama dengan offset durable; payload `bytes` tidak kosong; payload <= `CHUNK_SIZE`; `offset + len(payload) <= expected_size`; handle belum tertutup.
- Cek jumlah byte yang benar-benar tertulis.
- `close()` idempotent.
- Test: pembuatan `.part`, chunk pertama, beberapa chunk berurutan, penulisan berdasarkan offset, file kosong, file besar, offset dan payload tidak valid, `expected_size` tidak valid, handle tertutup.

### Tahap 2: Durability

- `write_chunk` menjalankan urutan: `write` -> `flush` -> `os.fsync(fileno)` -> `storage.update_file_checkpoint(file_id, new_offset_bytes=..., updated_at_ns=now_ns(), expected_previous_offset_bytes=offset)` -> naikkan `self.offset` -> return `CheckpointRecord`.
- Error dari write, fsync, atau Storage dipropagasi tanpa dibungkus.
- Offset tidak maju bila checkpoint gagal.
- Tidak ada ACK dan tidak ada SQL di modul ini.
- Test dengan mock: urutan write, flush, fsync, checkpoint; checkpoint tidak dipanggil saat write atau fsync gagal; error checkpoint sampai ke pemanggil; operasi dianggap gagal bila checkpoint gagal.

### Tahap 3: Recovery `.part` terhadap checkpoint

- `open()` memanggil `storage.get_latest_checkpoint(file_id)` lalu membandingkan ukuran `.part`.

| Kondisi | Tindakan |
|---|---|
| Checkpoint < 0 atau > `expected_size` | `PartFileRecoveryError` |
| `.part` tidak ada, checkpoint 0 | Buat file kosong |
| `.part` tidak ada, checkpoint > 0 | `PartFileRecoveryError`, jangan buat file kosong |
| Ukuran `.part` sama dengan checkpoint | Lanjutkan |
| Ukuran `.part` lebih besar | Truncate ke checkpoint, lalu flush dan fsync |
| Ukuran `.part` lebih kecil | `PartFileRecoveryError`, jangan resume otomatis |

- Checkpoint Storage tidak diubah oleh recovery.
- Test seluruh baris tabel, termasuk checkpoint negatif dan melebihi ukuran.

### Tahap 4: Verifikasi dan dokumentasi

- Update `docs/struktur-file.md` (dua file baru).
- Jalankan `%LOCALAPPDATA%\DirectP2P\.venv\Scripts\python.exe -m unittest discover -s tests -v` dari root repo (Python 3.15 tidak tersedia di mesin ini).
- Laporkan file dan baris perubahan dalam tabel, hasil test, dan keterbatasan.

## Keputusan yang perlu disetujui

1. Payload kosong ditolak dengan `PartFileValidationError`, bukan no-op sukses.
2. Chunk duplikat (offset < offset durable) ditolak writer; penanganan duplikat tetap tanggung jawab Receiver Engine sesuai MVP 9.3.
3. Lokasi `.part` tidak ditentukan modul ini; caller memberi path dari `TransferFileRecord.part_path`.
4. Satu entry point `open()` menangani fresh start dan recovery agar tidak ada dua jalur dengan perilaku berbeda.
5. Checkpoint yang gagal setelah penulisan berhasil meninggalkan `.part` lebih besar dari checkpoint; recovery berikutnya men-truncate. Kondisi ini didokumentasikan, bukan diperbaiki diam-diam.

## Risiko

- Storage `update_file_checkpoint` menolak offset mundur. Writer hanya boleh menulis chunk yang menaikkan offset.
- `os.fsync` di Windows melalui SMB share bisa lambat atau gagal; error harus terlihat, bukan ditelan.
- Test durability memakai mock untuk urutan panggilan; perilaku fsync nyata hanya diuji lewat test filesystem biasa.

## Verifikasi akhir

Plan dianggap selesai bila seluruh test repository lulus dengan interpreter proyek, dua file baru tercatat di `docs/struktur-file.md`, dan laporan hasil ditulis dengan bukti command serta output.

## Hasil eksekusi

| Tahap | Status | Bukti |
|---|---|---|
| 1. Writer dan validasi dasar | selesai | `PartFileWriter.open`, `write_chunk`, `close`, context manager; test validasi dan penulisan |
| 2. Durability | selesai | urutan write, flush, fsync, `update_file_checkpoint`; test mock urutan dan kegagalan |
| 3. Recovery terhadap checkpoint | selesai | truncate bila `.part` lebih besar; error bila lebih kecil, checkpoint negatif, atau melebihi ukuran; 9 test recovery |
| 4. Verifikasi dan dokumentasi | selesai | `docs/struktur-file.md` diperbarui; 130 test lulus |

Keterbatasan yang tersisa:
- `stat` lalu `open` tidak atomik; penulis lain bisa mengubah file di antara pengecekan dan truncate.
- `.part` yang lebih kecil dari checkpoint tidak di-resume otomatis; caller harus reset lewat Storage.
- Byte hasil truncate dianggap belum di-ACK; verifikasi SHA-256 final tetap tanggung jawab caller.
- `fsync` pada SMB share bisa lambat; error diteruskan, bukan ditelan.
- Direktori parent tidak dibuat otomatis.

## Catatan koordinasi untuk sesi lain

Plan 1 sudah selesai di sesi ini. File yang tersentuh: `src/transfer/part_file.py`, `tests/test_part_file.py`, `docs/struktur-file.md`. Tidak ada file lain yang diubah dan tidak ada commit yang dijalankan.

Plan 2 dikerjakan di sesinya sendiri. Sesi ini tidak mengeksekusi Plan 2. Plan 2 aman dikerjakan selama tidak mengubah ketiga file di atas; jika Plan 2 memang perlu mengubah salah satunya, koordinasikan dulu karena sesi ini sudah menulis versi finalnya.
