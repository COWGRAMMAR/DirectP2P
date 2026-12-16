# Kontrak Storage DirectP2P

> Status: Kontrak desain. Implementasi ada di `src/storage/`.
> Tanggal: 2026-12-03

## 📊 Knowledge Graph Cross-References

This document is part of the `Storage` community (Community 4) in the Graphify knowledge graph (`graphify-out/graph.json`). Storage is a god node (54 edges). It is one of the core abstractions of DirectP2P:

| Graph Node | File | Relation |
|------------|------|----------|
| `Storage` | `src/storage/store.py` | SQLite metadata store, checkpoint and state transitions |
| `FileState` | `src/transfer/state.py` | File lifecycle states consumed by Storage |
| `SessionState` | `src/transfer/state.py` | Session lifecycle states consumed by Storage |
| `Receiver` | `src/transfer/receiver.py` | Calls Storage for checkpoint, file state, session state |
| `Sender` | `src/transfer/sender.py` | Calls Storage for checkpoint, file state, session state |
| `TcpListener` | `src/network/listener.py` | Independent; does not touch Storage |

See `docs/transfer-engine-api.md` (Section E) for the full Storage API reference consumed by Sender and Receiver.

## 1. Ringkasan desain dan batas tanggung jawab

### 1.1 Tujuan

Dokumen ini mendefinisikan kontrak Storage untuk MVP DirectP2P. Kontrak ini menjadi acuan bagi Engineer 3 saat implementasi modul Storage dan bagi Engineer 2 saat integrasi Transfer Engine.

### 1.2 Fakta repository saat dokumen dibuat

| Fakta | Sumber |
|---|---|
| Belum ada modul Storage di `src/`. | Pemeriksaan `docs/struktur-file.md` dan struktur `src/` |
| Modul transfer yang ada hanya `src/transfer/state.py`; berisi model state dan guard transisi sesi/file. | `src/transfer/state.py` |
| `device_id` persisten diinisialisasi lewat `Storage.initialize_device_id()` dan disimpan di database. | `src/storage/store.py` |
| Validasi sumber file dan fingerprint lokal sudah ada di `src/file_integrity.py` (`SourceFingerprint`: `file_size`, `mtime_ns`, `sha256`). | `src/file_integrity.py` |
| Framing TCP dan payload protokol didefinisikan di `src/network/protocol.py` dan `docs/protocol-contract.md`. | `docs/protocol-contract.md`, `src/network/protocol.py` |

### 1.3 Batas tanggung jawab

| Komponen | Tanggung jawab | Bukan tanggung jawab |
|---|---|---|
| Storage | Menyimpan metadata sesi/file di SQLite; menyediakan API query/mutasi metadata; menjalankan transaksi checkpoint metadata; memuat/menginisialisasi `device_id` persisten; menyediakan data riwayat dari tabel transfer. | Menulis payload ke `.part`; `flush()`/`fsync()` file `.part`; finalisasi rename file final; validasi SHA-256 isi file; logika state machine; framing/payload jaringan; UI. |
| File Writer / Transfer Engine | Menulis `.part`, `flush()`, `fsync()`, verifikasi SHA-256, finalisasi file, keputusan transisi state, negosiasi protokol, pengiriman ACK. | Menyimpan metadata langsung dengan SQL ad hoc di luar kontrak Storage; mengubah skema tanpa memperbarui kontrak. |
| State Model (`src/transfer/state.py`) | Mendefinisikan state/event/guard transisi yang legal. | Persistensi; I/O database; aturan cleanup metadata. |

### 1.4 Keputusan desain utama

- SQLite digunakan untuk metadata saja. Konten file, `.part`, dan file final tetap di filesystem.
- Dua tabel utama: `transfers` dan `transfer_files`. Tidak ada tabel riwayat terpisah.
- Riwayat adalah hasil query atas `transfers` dan `transfer_files`, difilter berdasarkan state terminal/riwayat yang relevan.
- `mtime_ns` adalah metadata lokal sumber. Nilai ini tidak ditambahkan ke payload protokol jaringan.
- Storage menerima `mtime_ns` sebagai metadata opsional dari Transfer Engine. Sisi pengirim dapat menyimpannya; sisi penerima dapat menyimpannya sebagai `NULL` karena tidak menerima field ini dari `OFFER`.
- Checkpoint SQLite adalah komit metadata offset. Durability `.part` tetap tanggung jawab File Writer sebelum Storage commit checkpoint.

## 2. Database schema final usulan

### 2.1 Konvensi umum

| Aspek | Aturan usulan |
|---|---|
| Tipe waktu | `INTEGER` nanodetik Unix UTC, contoh `created_at_ns`. |
| Tipe ukuran/offset | `INTEGER` byte, non-negative. |
| Tipe boolean | `INTEGER` 0/1 jika diperlukan; skema awal menghindari boolean terpisah bila state sudah cukup. |
| UUID | `TEXT` berformat UUID canonical string. |
| SHA-256 | `TEXT` 64 karakter hex lowercase. |
| State | `TEXT` berisi nilai enum dari `src/transfer/state.py` (`SessionState.value`, `FileState.value`). |
| JSON/path | `TEXT`. Path disimpan sebagai path absolut lokal hasil normalisasi aplikasi; representasi relatif dapat diputuskan saat implementasi jika ada kebutuhan portabilitas. |

### 2.2 Tabel `app_metadata`

Tabel ini diusulkan untuk identitas instalasi dan metadata aplikasi kecil yang perlu persisten. Tabel ini bukan tabel transfer dan bukan tabel riwayat.

| Kolom | Tipe | Constraint | Keterangan |
|---|---|---:|---|
| `key` | `TEXT` | PRIMARY KEY | Kunci metadata, contoh `device_id`. |
| `value` | `TEXT` | NOT NULL | Nilai metadata. |
| `updated_at_ns` | `INTEGER` | NOT NULL | Waktu pembaruan. |

Catatan: Tugas menyebut dua tabel utama yang disepakati adalah `transfers` dan `transfer_files`. `app_metadata` adalah tabel tambahan kecil untuk kebutuhan `device_id` persisten. Keputusan ini membutuhkan persetujuan tim; alternatifnya ada di Bagian 8.

### 2.3 Tabel `transfers`

Satu baris merepresentasikan satu sesi transfer.

| Kolom | Tipe | Constraint | Keterangan |
|---|---|---:|---|
| `transfer_id` | `TEXT` | PRIMARY KEY | UUID sesi transfer. |
| `local_device_id` | `TEXT` | NOT NULL | `device_id` instalasi lokal saat sesi dibuat/dicatat. |
| `peer_device_id` | `TEXT` | NOT NULL | `device_id` peer. |
| `peer_device_name` | `TEXT` | NOT NULL | Nama peer untuk tampilan/riwayat; snapshot saat sesi diketahui. |
| `direction` | `TEXT` | NOT NULL, CHECK(`direction` IN (`'outgoing'`,`'incoming'`)) | Arah transfer dari sudut pandang perangkat lokal. |
| `session_state` | `TEXT` | NOT NULL | Nilai `SessionState`. |
| `created_at_ns` | `INTEGER` | NOT NULL | Waktu sesi dicatat lokal. |
| `updated_at_ns` | `INTEGER` | NOT NULL | Waktu pembaruan metadata sesi terakhir. |
| `completed_at_ns` | `INTEGER` | NULL | Waktu sesi mencapai state terminal/selesai diproses; NULL jika belum. |
| `session_dir` | `TEXT` | NULL | Direktori sesi penerima di bawah Downloads/DirectP2P/<tanggal_jam> untuk `incoming`; NULL untuk `outgoing` atau jika belum dibuat. |
| `last_error_code` | `TEXT` | NULL | Kode error ringkas terakhir, opsional untuk diagnosis/history. |
| `last_error_message` | `TEXT` | NULL | Pesan error ringkas terakhir, tidak untuk data sensitif. |

Constraint dan index usulan:

| Nama | Jenis | Definisi | Alasan |
|---|---|---|---|
| `pk_transfers` | Primary key | `transfer_id` | Identitas sesi. |
| `chk_transfers_state` | CHECK | `session_state` dalam nilai SessionState yang valid | Mencegah state tidak dikenal tersimpan. |
| `chk_transfers_time` | CHECK | `created_at_ns >= 0 AND updated_at_ns >= 0` | Validasi timestamp. |
| `idx_transfers_state_updated` | Index | `(session_state, updated_at_ns DESC)` | Query sesi aktif/interrupted/recoverable. |
| `idx_transfers_history` | Index | `(direction, completed_at_ns DESC, updated_at_ns DESC)` | Query riwayat per arah. |
| `idx_transfers_peer` | Index | `(peer_device_id, updated_at_ns DESC)` | Diagnostik dan query per peer. |

### 2.4 Tabel `transfer_files`

Satu baris merepresentasikan satu file dalam satu sesi. Relasi: satu `transfers` memiliki banyak `transfer_files`; satu `transfer_files` hanya milik satu `transfers`.

| Kolom | Tipe | Constraint | Keterangan |
|---|---|---:|---|
| `file_id` | `TEXT` | PRIMARY KEY | UUID file dalam sesi. |
| `transfer_id` | `TEXT` | NOT NULL, FK ke `transfers(transfer_id)` | Pemilik sesi. |
| `file_index` | `INTEGER` | NOT NULL | Urutan antrean file dalam sesi, mulai dari 0 atau 1; harus konsisten di seluruh implementasi. |
| `original_name` | `TEXT` | NOT NULL | Nama file dari OFFER/sumber. |
| `final_name` | `TEXT` | NULL | Nama final setelah Rename/Overwrite diputuskan; NULL sebelum final. |
| `size_bytes` | `INTEGER` | NOT NULL | Ukuran file yang diharapkan, byte. |
| `sha256_expected` | `TEXT` | NOT NULL | SHA-256 sumber yang diharapkan, 64 hex lowercase. |
| `sha256_verified` | `TEXT` | NULL | SHA-256 hasil verifikasi penerima; diisi saat verifikasi sukses. |
| `file_state` | `TEXT` | NOT NULL | Nilai `FileState`. |
| `offset_bytes` | `INTEGER` | NOT NULL DEFAULT 0 | Checkpoint offset durabel yang sudah di-commit. |
| `mtime_ns` | `INTEGER` | NULL | Metadata lokal sumber. Pengirim dapat mengisi; penerima biasanya NULL karena tidak ada di protokol. |
| `source_path` | `TEXT` | NULL | Path sumber lokal untuk arah outgoing. NULL untuk incoming. |
| `destination_path` | `TEXT` | NULL | Path final penerima setelah finalisasi. NULL sebelum selesai/final. |
| `part_path` | `TEXT` | NULL | Path file `.part` penerima selama transfer/resume. NULL jika tidak relevan. |
| `created_at_ns` | `INTEGER` | NOT NULL | Waktu baris file dicatat. |
| `updated_at_ns` | `INTEGER` | NOT NULL | Waktu pembaruan terakhir. |
| `completed_at_ns` | `INTEGER` | NULL | Waktu file mencapai Completed/Skipped/Cancelled/Failed terminal sesuai kebijakan. |
| `last_error_code` | `TEXT` | NULL | Kode error ringkas terakhir. |
| `last_error_message` | `TEXT` | NULL | Pesan error ringkas terakhir. |

Constraint dan index usulan:

| Nama | Jenis | Definisi | Alasan |
|---|---|---|---|
| `pk_transfer_files` | Primary key | `file_id` | Identitas file. |
| `fk_transfer_files_transfer` | Foreign key | `transfer_id` REFERENCES `transfers(transfer_id)` ON DELETE RESTRICT | Menjaga integritas relasi; penghapusan metadata harus eksplisit. |
| `uq_transfer_files_order` | Unique | `(transfer_id, file_index)` | Mencegah urutan antrean ganda. |
| `uq_transfer_files_file_in_transfer` | Unique | `(transfer_id, file_id)` opsional; PK sudah cukup | Tidak wajib karena `file_id` PK. |
| `chk_transfer_files_state` | CHECK | `file_state` dalam nilai FileState yang valid | Mencegah state tidak dikenal. |
| `chk_transfer_files_size` | CHECK | `size_bytes >= 0 AND offset_bytes >= 0 AND offset_bytes <= size_bytes` | Validasi dasar offset. |
| `chk_transfer_files_hash` | CHECK | `length(sha256_expected) = 64` | Validasi bentuk hash dasar; validasi hex ketat di aplikasi. |
| `idx_transfer_files_transfer_state` | Index | `(transfer_id, file_state, file_index)` | Query file aktif/pending/terminal dalam sesi. |
| `idx_transfer_files_transfer_offset` | Index | `(transfer_id, file_id, offset_bytes)` | Akses checkpoint file. |

### 2.5 Relasi dan representasi data

| Kebutuhan | Representasi usulan |
|---|---|
| Relasi sesi ke file | `transfer_files.transfer_id` FK ke `transfers.transfer_id`, relasi 1:N. |
| Session State | `transfers.session_state` sebagai `TEXT`, nilai sama dengan `SessionState.value`. |
| File State | `transfer_files.file_state` sebagai `TEXT`, nilai sama dengan `FileState.value`. |
| Timestamp | `INTEGER` nanodetik Unix UTC. |
| Ukuran file | `transfer_files.size_bytes` `INTEGER` byte. |
| SHA-256 | `transfer_files.sha256_expected` dan `sha256_verified` `TEXT` hex 64. |
| Checkpoint offset | `transfer_files.offset_bytes` `INTEGER` byte, offset durabel terakhir yang di-commit. |
| Resume metadata | Kombinasi `transfers` + `transfer_files`: identitas peer/lokal, `transfer_id`, `file_id`, `sha256_expected`, `offset_bytes`, `file_state`, `part_path`, `source_path`, `mtime_ns` (sender). |
| Device identity | `app_metadata.key='device_id'` atau mekanisme persisten setara yang disetujui. |

### 2.6 Catatan tentang `mtime_ns`

- `mtime_ns` tidak ada di payload `OFFER` (`file_id,name,size,sha256`) dan tidak ditambahkan ke protokol. Fakta ini sesuai `docs/protocol-contract.md`.
- `file_integrity.SourceFingerprint` dan `validate_source` sudah memakai `mtime_ns` untuk validasi sumber lokal. Fakta ini sesuai `src/file_integrity.py`.
- Usulan: simpan `mtime_ns` di `transfer_files.mtime_ns` sebagai metadata lokal.
- Pengirim outgoing: `mtime_ns` diisi saat menawarkan/menyiapkan transfer dari fingerprint sumber.
- Penerima incoming: `mtime_ns` diisi `NULL` kecuali ada sumber lokal tepercaya lain; protokol saat ini tidak memberi nilai ini.
- Resume/Retry sender-side: Transfer Engine memvalidasi sumber dengan `file_size`, `mtime_ns` bila tersedia secara lokal, lalu SHA-256 penuh sesuai MVP 9.2 dan implementasi `file_integrity`.

## 3. Storage API / interface usulan

### 3.1 Bentuk interface

Usulan interface berupa kelas `Storage` yang membungkus koneksi SQLite dan operasi transaksi. Nama modul dan lokasi file implementasi tidak ditentukan oleh kontrak ini, tetapi kontrak mengasumsikan satu boundary Storage yang jelas.

Konvensi umum API:

- Semua parameter UUID divalidasi sebagai UUID canonical/valid.
- Semua state divalidasi terhadap enum `SessionState`/`FileState`.
- Offset dan size divalidasi sebagai integer non-negative byte; boolean ditolak.
- Operasi tulis yang memengaruhi konsistensi state/checkpoint berjalan dalam transaksi SQLite.
- Error tidak boleh menyebabkan partial commit.
- Pembacaan lintas thread membuka koneksi singkat per panggilan dan menutupnya di `finally`. Koneksi panjang hanya dipakai thread pemiliknya; `open_storage` tidak memakai `check_same_thread`.

### 3.2 Tipe data usulan

Nama tipe di bawah adalah usulan kontrak; implementasi dapat memakai `dataclass`, `TypedDict`, atau objek sederhana yang setara.

| Tipe | Field usulan | Keterangan |
|---|---|---|
| `TransferRecord` | `transfer_id`, `local_device_id`, `peer_device_id`, `peer_device_name`, `direction`, `session_state`, `created_at_ns`, `updated_at_ns`, `completed_at_ns`, `session_dir`, `last_error_code`, `last_error_message` | Representasi baris `transfers`. |
| `TransferFileRecord` | `file_id`, `transfer_id`, `file_index`, `original_name`, `final_name`, `size_bytes`, `sha256_expected`, `sha256_verified`, `file_state`, `offset_bytes`, `mtime_ns`, `source_path`, `destination_path`, `part_path`, `created_at_ns`, `updated_at_ns`, `completed_at_ns`, `last_error_code`, `last_error_message` | Representasi baris `transfer_files`. |
| `TransferSessionDetail` | `transfer: TransferRecord`, `files: list[TransferFileRecord]` | Detail sesi dan antrean file. |
| `HistoryRecord` | `transfer_id`, `file_id`, `name`, `extension`, `size_bytes`, `transfer_time_ns`, `peer_device_name`, `direction`, `status` | Proyeksi riwayat; `status` mengikuti kategori riwayat MVP 12. `file_id=""` menandai baris level sesi, misalnya sesi `Rejected`; untuk baris itu `name=""` dan `size_bytes=0`. |
| `CheckpointRecord` | `transfer_id`, `file_id`, `offset_bytes`, `file_state`, `updated_at_ns` | Hasil pembacaan checkpoint. |

### 3.3 Error/exception usulan

| Exception | Kapan terjadi | Efek |
|---|---|---|
| `StorageError` | Basis semua error Storage. | Tergantung subclass. |
| `StorageValidationError` | Parameter tidak valid, UUID buruk, state tidak dikenal, offset negatif, hash tidak valid. | Tidak ada tulis. |
| `StorageNotFoundError` | Sesi/file/device metadata yang diminta tidak ada. | Tidak ada tulis. |
| `StorageConflictError` | Duplikasi PK/unique, state update melanggar precondition aplikasi yang disepakati, checkpoint mundur/tidak sesuai aturan. | Transaksi rollback. |
| `StorageConsistencyError` | Data DB tidak konsisten secara internal, misalnya FK hilang, offset > size, state tidak dikenali saat baca. | Tidak ada tulis perbaikan otomatis kecuali API khusus pemulihan disetujui. |
| `StorageTransactionError` | Commit/BEGIN/ROLLBACK gagal, DB locked fatal, I/O SQLite gagal. | Transaksi rollback atau dianggap gagal; caller tidak boleh menganggap checkpoint tersimpan. |

### 3.4 Daftar API

#### 3.4.1 Inisialisasi dan device identity

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `open_storage(db_path: str) -> Storage` | `db_path`: path file SQLite. | Instance `Storage`. | `StorageError`, `StorageTransactionError` | Ya untuk migrasi/init skema | `db_path` tidak kosong; direktori parent dapat dibuat oleh caller atau Storage sesuai keputusan implementasi. |
| `close() -> None` | Tidak ada. | `None`. | `StorageError` | Tidak | Idempotent. |
| `get_device_id() -> str` | Tidak ada. | UUID string device lokal. | `StorageNotFoundError` jika belum diinisialisasi dan API ini tidak membuat otomatis; `StorageError` | Baca saja; tulis jika digabung dengan init | UUID tersimpan harus valid. |
| `initialize_device_id(device_id: str | None = None) -> str` | `device_id` opsional UUID. | `device_id` persisten yang dipakai. | `StorageValidationError`, `StorageConflictError`, `StorageTransactionError` | Ya | Jika sudah ada, kembalikan nilai lama dan jangan ganti kecuali ada API migrasi eksplisit yang tidak termasuk MVP. Jika belum ada dan `device_id` None, buat UUID baru. |

Rekomendasi: Transfer Engine memanggil `initialize_device_id()` saat startup sebelum discovery/listener bergantung pada identitas persisten.

#### 3.4.2 Pembuatan dan pengambilan sesi

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `create_transfer_session(record: TransferRecord) -> TransferRecord` | `record` berisi metadata sesi awal. | `TransferRecord` tersimpan. | `StorageValidationError`, `StorageConflictError`, `StorageTransactionError` | Ya | `transfer_id` unik; `session_state` valid; `direction` valid; `local_device_id` sama dengan device lokal atau divalidasi eksplisit; timestamp valid. |
| `add_transfer_files(transfer_id: str, files: list[TransferFileRecord]) -> list[TransferFileRecord]` | `transfer_id`; daftar file. | Daftar file tersimpan. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | Sesi harus ada. `file_id` unik. `file_index` unik dalam sesi. `size_bytes >= 0`, `offset_bytes == 0` untuk file baru kecuali kasus restore khusus yang disetujui. `sha256_expected` valid. `file_state` awal biasanya `Pending`. |
| `create_transfer_with_files(record: TransferRecord, files: list[TransferFileRecord]) -> TransferSessionDetail` | `record` sesi dan daftar file awal. | Detail sesi beserta file tersimpan. | `StorageValidationError`, `StorageConflictError`, `StorageTransactionError` | Ya, satu transaksi `BEGIN IMMEDIATE` | Validasi sama dengan `create_transfer_session` dan `add_transfer_files`. Baris sesi dan seluruh baris file di-commit bersama. Kegagalan validasi, duplikasi, atau commit me-rollback keduanya, sehingga tidak ada sesi tanpa file. |
| `get_transfer_session(transfer_id: str) -> TransferSessionDetail` | `transfer_id`. | Detail sesi dan semua file urut `file_index`. | `StorageValidationError`, `StorageNotFoundError`, `StorageConsistencyError` | Baca | UUID valid. |
| `get_transfer_file(file_id: str) -> TransferFileRecord` | `file_id`. | Metadata file. | `StorageValidationError`, `StorageNotFoundError`, `StorageConsistencyError` | Baca | UUID valid. |
| `get_resumable_sessions(local_device_id: str | None = None) -> list[TransferSessionDetail]` | Opsional filter device lokal. | Daftar sesi yang masih dapat dipulihkan/ditindaklanjuti. | `StorageValidationError`, `StorageConsistencyError` | Baca | Default device lokal saat ini. Kriteria mencakup `session_state` `Paused`/`Interrupted`/`Failed` yang masih punya file aktif non-terminal sesuai aturan lifecycle, atau file dengan `.part`/checkpoint yang masih dapat di-resume. Sesi `Completed`, `Cancelled`, `Rejected` tidak masuk kecuali ada keputusan lain. |
| `get_sessions_by_state(session_state: SessionState, local_device_id: str | None = None) -> list[TransferSessionDetail]` | State sesi yang dicari dan filter device lokal opsional. | Daftar detail sesi dengan state tersebut. | `StorageValidationError`, `StorageConsistencyError` | Baca | `session_state` harus nilai `SessionState` valid. Dipakai rekonsiliasi startup untuk menemukan sesi `Transferring` yang tertinggal. |

#### 3.4.3 Pembaruan state

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `update_session_state(transfer_id: str, new_state: SessionState, *, updated_at_ns: int, completed_at_ns: int | None = None, error_code: str | None = None, error_message: str | None = None) -> TransferRecord` | ID sesi, state baru, timestamp, metadata error opsional. | Record sesi terbaru. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | State harus nilai SessionState valid. Storage memvalidasi keterjangkauan transisi dari state tersimpan memakai `state.py` dan menolak transisi ilegal dengan `StorageConflictError`. Guard kontekstual (misalnya `resume_negotiated`) tetap tanggung jawab Transfer Engine. `completed_at_ns` dipertahankan bila argumen `None`. |
| `update_file_state(file_id: str, new_state: FileState, *, updated_at_ns: int, completed_at_ns: int | None = None, error_code: str | None = None, error_message: str | None = None) -> TransferFileRecord` | ID file, state baru, timestamp, metadata error opsional. | Record file terbaru. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | State valid. Storage memvalidasi keterjangkauan transisi dari state tersimpan dan menolak transisi ilegal dengan `StorageConflictError`; guard kontekstual tetap di Transfer Engine. `Completed` tetap ditolak bila `offset_bytes < size_bytes`. `completed_at_ns` dipertahankan bila argumen `None`. |

#### 3.4.4 Checkpoint dan finalisasi

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `update_file_checkpoint(file_id: str, *, new_offset_bytes: int, updated_at_ns: int, expected_previous_offset_bytes: int | None = None) -> CheckpointRecord` | ID file, offset baru, timestamp, offset sebelumnya opsional untuk optimistic check. | `CheckpointRecord`. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageConsistencyError`, `StorageTransactionError` | Ya, wajib atomik | File harus ada. `new_offset_bytes` integer byte `0 <= new_offset_bytes <= size_bytes`. Jika `expected_previous_offset_bytes` diberikan, harus sama dengan checkpoint tersimpan. Aturan monotonic dibahas di Bagian 4.3. |
| `get_latest_checkpoint(file_id: str) -> CheckpointRecord` | `file_id`. | Checkpoint terbaru. | `StorageValidationError`, `StorageNotFoundError`, `StorageConsistencyError` | Baca | File harus ada. |
| `mark_file_completed(file_id: str, *, final_name: str, destination_path: str, sha256_verified: str, size_bytes: int, updated_at_ns: int, completed_at_ns: int) -> TransferFileRecord` | Metadata finalisasi file. | Record file Completed. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | Hanya dipanggil setelah file final lolos verifikasi dan finalisasi filesystem berhasil. `sha256_verified` harus sama dengan `sha256_expected` kecuali kebijakan khusus disetujui; default: wajib sama. `offset_bytes` harus sama dengan `size_bytes` saat complete. `file_state` saat ini harus `Verifying`, dan hasilnya menjadi `Completed`. |

#### 3.4.5 Riwayat dan pembersihan

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `list_transfer_history(*, direction: str | None = None, limit: int | None = None, offset: int = 0) -> list[HistoryRecord]` | Filter arah, paging. | Daftar riwayat. | `StorageValidationError`, `StorageConsistencyError` | Baca | `direction` jika ada harus `outgoing`/`incoming`. `limit/offset` non-negative. Status riwayat file dipetakan ke `Completed`, `Failed`, `Cancelled`, `Skipped` sesuai MVP 12. Setiap sesi `Rejected` menambah satu baris level sesi dengan `file_id=""`, `name=""`, `size_bytes=0`, `status="Rejected"`, dan `transfer_time_ns=COALESCE(completed_at_ns, updated_at_ns)`; baris file dan baris sesi digabung dengan `UNION ALL` agar urutan, filter arah, dan paging berlaku untuk keduanya. |
| `delete_history_records(transfer_ids: list[str]) -> int` | Daftar sesi riwayat yang akan dihapus metadatanya. | Jumlah sesi terhapus. | `StorageValidationError`, `StorageConflictError`, `StorageTransactionError` | Ya | Hanya sesi yang memenuhi aturan Bagian 5 boleh dihapus. Penghapusan metadata tidak menghapus file final. |
| `cleanup_transfer_metadata(transfer_id: str, *, mode: str) -> None` | `transfer_id`, mode cleanup. | `None`. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | Mode dibatasi, misalnya `cancelled_session`, `rejected_session`, `retire_unresumable`. Tidak boleh dipakai untuk menghapus file final. |

#### 3.4.6 API bantu yang direkomendasikan

API berikut tidak eksplisit diminta sebagai nama, tetapi membantu Transfer Engine tetap sederhana dan menghindari SQL ad hoc.

| API | Parameter | Return | Error | Transaksional | Validasi |
|---|---|---|---|---:|---|
| `get_files_by_transfer(transfer_id: str) -> list[TransferFileRecord]` | `transfer_id`. | Daftar file urut antrean. | `StorageValidationError`, `StorageNotFoundError` | Baca | UUID valid. |
| `reset_file_for_retry(file_id: str, *, updated_at_ns: int, reset_offset_bytes: int) -> TransferFileRecord` | `file_id`, timestamp, offset baru. | Record file setelah reset metadata. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | Hanya diizinkan dari `Failed`; metadata verifikasi/finalisasi dan error dihapus. `reset_offset_bytes` 0 untuk SHA mismatch sesuai MVP 8.2; untuk kasus lain harus sesuai keputusan Transfer Engine. Tidak menyentuh `.part` atau file final. |
| `discard_file_partial(file_id: str, *, updated_at_ns: int) -> TransferFileRecord` | `file_id`, timestamp. | Record file setelah partial dibuang. | `StorageValidationError`, `StorageNotFoundError`, `StorageConflictError`, `StorageTransactionError` | Ya | Hanya diizinkan dari `Cancelled` atau `Skipped`; state lain ditolak `StorageConflictError`. `offset_bytes` diset 0, `part_path` diset NULL, `last_error_code`/`last_error_message` dikosongkan, `updated_at_ns` diperbarui. Tidak menghapus `.part` atau file final; penghapusan `.part` adalah tanggung jawab Transfer Engine. |

## 4. Aturan transaksi dan durability

### 4.1 Urutan durability chunk

Urutan yang wajib diikuti sistem (sesuai MVP 9.4):

1. Receiver menulis payload chunk ke file `.part`.
2. Receiver melakukan `flush()` dan `fsync()` pada `.part`.
3. Receiver memanggil Storage untuk memperbarui checkpoint SQLite dan commit.
4. Receiver mengirim `ACK` kepada sender setelah commit checkpoint berhasil.

Storage bertanggung jawab pada langkah 3 saja. Storage tidak boleh mengirim ACK, tidak boleh menulis `.part`, dan tidak boleh memanggil `fsync()` file `.part`.

### 4.2 Kontrak `update_file_checkpoint`

`update_file_checkpoint` harus:

- Berjalan dalam satu transaksi SQLite atomik.
- Membaca state/checkpoint baris target dalam transaksi yang sama.
- Memvalidasi offset baru terhadap `size_bytes` dan aturan transisi checkpoint.
- Menulis `offset_bytes` baru dan `updated_at_ns`.
- Commit hanya sekali setelah semua validasi lolos.
- Mengembalikan error tanpa commit jika ada kegagalan validasi, kegagalan tulis, atau kegagalan commit.

Pseudocode perilaku:

```text
BEGIN IMMEDIATE
  baca transfer_files WHERE file_id=?
  validasi baris ada
  validasi state file mengizinkan checkpoint (umumnya Transferring)
  validasi offset baru
  UPDATE transfer_files SET offset_bytes=?, updated_at_ns=? WHERE file_id=?
COMMIT
```

### 4.3 Aturan offset

| Kondisi | Perilaku usulan | Alasan |
|---|---|---|
| `new_offset_bytes == checkpoint` | Idempotent sukses. Storage mengembalikan checkpoint saat ini tanpa menaikkan offset. | Mendukung ACK hilang/duplikat chunk; receiver dapat mengirim ulang ACK tanpa menulis dua kali. |
| `new_offset_bytes > checkpoint` | Terima jika `<= size_bytes` dan file dalam state yang mengizinkan checkpoint. | Checkpoint maju normal. |
| `new_offset_bytes < checkpoint` | Tolak dengan `StorageConflictError`, kecuali API reset eksplisit seperti `reset_file_for_retry` digunakan. | Mencegah mundurnya checkpoint tanpa keputusan lifecycle yang jelas. |
| `new_offset_bytes > size_bytes` | Tolak dengan `StorageValidationError`. | Offset tidak boleh melewati ukuran file yang diharapkan. |
| `new_offset_bytes < 0` atau bukan integer byte | Tolak dengan `StorageValidationError`. | Input tidak valid. |

### 4.4 Kegagalan commit

Jika commit SQLite gagal:

- Storage harus melakukan rollback bila transaksi masih aktif.
- Storage mengembalikan `StorageTransactionError` atau subclass yang setara.
- Caller wajib memperlakukan checkpoint sebagai belum tersimpan.
- Receiver tidak boleh mengirim ACK untuk chunk tersebut.
- Transfer Engine dapat menjaga file tetap `Transferring` selama koneksi sehat, atau menandai `Interrupted`/`Failed` sesuai jenis kegagalan. Keputusan ini milik Transfer Engine, bukan Storage.

### 4.5 Checkpoint tidak valid dan inkonsistensi `.part`

Storage menyimpan checkpoint, bukan isi `.part`. Pemeriksaan ukuran `.part` dilakukan oleh File Writer/Transfer Engine saat resume/recovery. Kontrak perilaku:

| Kondisi | Deteksi | Tindakan |
|---|---|---|
| `.part` berukuran sama dengan checkpoint | File Writer/Transfer Engine | Lanjutkan resume dari offset checkpoint. |
| `.part` lebih besar dari checkpoint | File Writer/Transfer Engine | Potong `.part` kembali ke `offset_bytes` checkpoint sebelum menerima data baru. Jangan menaikkan checkpoint. |
| `.part` lebih kecil dari checkpoint | File Writer/Transfer Engine | Kondisi tidak konsisten. Jangan lanjut transfer membabi buta. Tandai file `Failed` atau jalur pemulihan khusus yang disetujui; butuh keputusan pengguna/prosedur. |
| Checkpoint row hilang tapi metadata file ada | Storage/Transfer Engine | `StorageConsistencyError` atau `StorageNotFoundError` sesuai kasus; sesi tidak boleh diasumsikan sehat. |
| `offset_bytes > size_bytes` di DB | Storage saat baca/validasi | `StorageConsistencyError`; jangan gunakan untuk resume. |

### 4.6 Konsistensi state metadata

- Perubahan `session_state`, `file_state`, dan checkpoint harus dilakukan lewat API Storage yang tervalidasi.
- Storage tidak mengizinkan SQL bebas dari caller sebagai bagian kontrak normal.
- Update multi-baris yang harus konsisten bersama, misalnya menandai file aktif gagal dan sesi gagal, harus memakai transaksi tunggal di API tingkat lebih tinggi jika diimplementasikan. Jika tidak ada API gabungan, Transfer Engine harus menjalankan urutan yang aman dan dapat dipulihkan, lalu kontrak ini perlu diperbarui.
- Storage dapat menyediakan helper transaksional seperti `mark_file_failed_and_session_failed(...)` di implementasi, tetapi API tersebut perlu disepakati agar tidak melanggar prinsip interface sederhana.
- `create_transfer_with_files` adalah API gabungan untuk sesi dan file awalnya. Kedua jenis baris dibuat dalam satu transaksi, jadi kegagalan insert file tidak meninggalkan sesi kosong.

### 4.7 Rekomendasi pengaturan SQLite

Item berikut adalah rekomendasi teknis, bukan keputusan final MVP:

- `PRAGMA journal_mode=WAL` untuk konkurensi baca/tulis yang lebih baik.
- `PRAGMA synchronous=FULL` untuk durability checkpoint yang lebih kuat.
- `PRAGMA foreign_keys=ON`.
- Timeout/busy handler terbatas untuk lock singkat.
- Satu koneksi SQLite dipakai oleh thread pemiliknya. Pembacaan status, riwayat, dan sesi resumable dari thread lain membuka koneksi singkat per panggilan, jadi `check_same_thread` tidak perlu dimatikan.

Keputusan final nilai pragma membutuhkan persetujuan tim karena berdampak pada performa dan durability.

## 5. Kebijakan lifecycle dan penghapusan metadata

### 5.1 Prinsip umum

- Penghapusan metadata tidak boleh menghapus file final yang sudah berhasil diterima.
- Riwayat tidak dihapus otomatis berdasarkan umur atau jumlah record. Penghapusan riwayat dilakukan manual.
- Pembersihan metadata transfer aktif/resumable berbeda dari penghapusan riwayat.
- Storage hanya menghapus metadata. Penghapusan `.part` atau file final adalah tanggung jawab File Writer/Transfer Engine sesuai kebijakan produk.

### 5.2 Matriks lifecycle

| Kondisi | Metadata disimpan | Boleh dihapus manual sebagai riwayat | Boleh dibersihkan otomatis oleh cleanup internal | Catatan |
|---|---:|---:|---:|---|
| Session `Completed` | Ya | Ya, setelah user meminta | Tidak | File `Completed` tetap punya nilai riwayat. File `Skipped` dalam sesi completed tetap tercatat. |
| Session `Failed` | Ya | Ya, jika tidak ada file resumable yang masih dipertahankan untuk aksi user | Tidak | Jika masih bisa Retry/Resume, jangan hapus otomatis. |
| Session `Cancelled` | Ya | Ya | Boleh setelah semua file non-final dibersihkan dan sesi tidak lagi aktif | File final yang sudah Completed tetap ada di disk; metadata file Completed dapat tetap disimpan untuk ringkasan atau ikut aturan riwayat sesi, perlu keputusan tim. |
| Session `Rejected` | Ya | Ya | Boleh setelah tidak ada artefak aktif | Biasanya tidak punya `.part` yang perlu dipulihkan. |
| Session `Interrupted` | Ya | Tidak | Tidak | Sesi masih dapat dipulihkan. |
| File `Skipped` | Ya | Ya sebagai bagian riwayat sesi | Tidak otomatis | Status riwayat file tetap `Skipped`. |
| File `Failed` retryable | Ya | Tidak | Tidak | Metadata dibutuhkan untuk Retry/diagnosis. |
| File resumable dengan `.part` (`Paused`/`Interrupted`, checkpoint valid) | Ya | Tidak | Tidak | Hapus metadata akan merusak kemampuan resume. |

### 5.3 Aturan tambahan

- Sesi dengan file `Paused`, `Interrupted`, atau `Failed` yang masih menunggu aksi pengguna tidak boleh dihapus oleh `delete_history_records`.
- `delete_history_records` hanya boleh menghapus sesi yang seluruh filenya berada dalam kondisi terminal final untuk riwayat: `Completed`, `Failed` non-resumable yang diputuskan tidak dilanjutkan, `Cancelled`, `Skipped`, `Rejected` pada level sesi. Kondisi "Failed non-resumable" perlu flag atau aturan eksplisit; ini keputusan terbuka.
- `cleanup_transfer_metadata` untuk Cancelled/Rejected hanya membersihkan metadata yang memang tidak lagi dibutuhkan. Implementasi harus memastikan file final Completed tidak terhapus.
- Jika user menghapus riwayat, Storage menghapus baris `transfer_files` dan `transfers` terkait dalam transaksi. File di filesystem tidak disentuh.

## 6. Penanganan error dan kondisi tidak konsisten

| Kondisi | Sumber deteksi | Respons usulan |
|---|---|---|
| UUID tidak valid | Storage validasi input | `StorageValidationError`; tidak ada tulis. |
| State tidak dikenal | Storage validasi input atau baca DB | `StorageValidationError`/`StorageConsistencyError`; fail closed. |
| `transfer_id`/`file_id` tidak ditemukan | Storage query | `StorageNotFoundError`. |
| Duplikasi `transfer_id`, `file_id`, atau `(transfer_id, file_index)` | SQLite constraint | `StorageConflictError`; rollback. |
| Commit SQLite gagal saat checkpoint | SQLite commit | `StorageTransactionError`; caller anggap checkpoint belum tersimpan; jangan kirim ACK. |
| Offset mundur tanpa reset eksplisit | Storage checkpoint rule | `StorageConflictError`. |
| Offset melewati `size_bytes` | Storage validasi | `StorageValidationError`. |
| DB berisi `offset_bytes > size_bytes` | Storage baca/validasi | `StorageConsistencyError`; blokir resume otomatis. |
| `.part` lebih kecil dari checkpoint | File Writer/Transfer Engine saat recovery | Jangan resume otomatis; tandai gagal/inconsistent dan minta tindakan pengguna. |
| `.part` lebih besar dari checkpoint | File Writer/Transfer Engine saat recovery | Potong ke checkpoint; lanjut hanya setelah konsisten. |
| SHA mismatch saat verifikasi | Transfer Engine/File integrity | File menjadi `Failed`; retry SHA mismatch mereset offset ke 0 dan membersihkan data `.part`/resume terkait oleh komponen yang bertanggung jawab. |
| Metadata sesi ada tapi file hilang/tidak lengkap | Storage baca | `StorageConsistencyError`; tampilkan sebagai butuh penanganan manual/failed recovery. |
| `device_id` hilang dari app metadata | Storage | `initialize_device_id()` dapat membuat baru; sesi lama yang terikat pada identitas lama dianggap stale sesuai MVP 10. |

## 7. Contoh alur penggunaan Storage oleh Transfer Engine

### 7.1 Transfer normal (incoming)

1. Transfer Engine menerima `OFFER` valid dan user menerima.
2. Engine memanggil `initialize_device_id()` jika belum ada identitas lokal.
3. Engine membuat `TransferRecord` dengan `session_state='AwaitingApproval'` atau langsung `Transferring` sesuai alur kontrol yang disepakati. Engine memanggil `create_transfer_with_files` agar sesi dan antrean file awalnya tersimpan dalam satu transaksi.
4. Bila engine memilih dua panggilan terpisah, ia memanggil `create_transfer_session` lalu `add_transfer_files`, dan menangani kemungkinan sesi tanpa file bila panggilan kedua gagal.
5. Saat file dimulai, Engine memvalidasi transisi lewat `state.py`, lalu memanggil `update_session_state(..., Transferring)` dan `update_file_state(..., Transferring)`.
6. Untuk setiap chunk: File Writer menulis `.part`, `flush()`, `fsync()`, lalu Engine memanggil `update_file_checkpoint`.
7. Setelah checkpoint commit sukses, Engine mengirim `ACK`.
8. Setelah semua byte diterima, Engine menandai `Verifying`, memverifikasi SHA-256, memfinalisasi file.
9. Engine memanggil `mark_file_completed`, lalu memperbarui state file/sesi berikutnya sesuai antrean.
10. Saat antrean selesai, Engine memanggil `update_session_state(..., Completed, completed_at_ns=...)`.

`peer_device_name` diisi dari nama peer Discovery saat sesi dibuat. Bila nama belum tersedia atau resolver gagal, nilainya jatuh ke `peer_device_id` peer.

### 7.1.1 Offer ditolak

Saat user menolak `OFFER`, Engine mencatat sesi dan filenya sebagai `Pending` lewat `create_transfer_with_files`, lalu mentransisikan `AwaitingApproval -> Rejected` dengan `updated_at_ns` dan `completed_at_ns` memakai timestamp yang sama. Direktori sesi tidak dibuat dan tidak ada `.part`. Jika pencatatan gagal dengan `StorageError`, Engine tetap mengirim `REJECT` ke pengirim.

### 7.2 Pause dan Resume

1. Receiver meminta Pause saat file `Transferring`.
2. Setelah chunk berjalan selesai dan `PAUSE_ACK` dikonfirmasi, Engine memvalidasi transisi state dan memanggil `update_file_state(..., Paused)` serta `update_session_state(..., Paused)`.
3. Saat user meminta Resume, Engine mengambil `get_transfer_session`/`get_latest_checkpoint`.
4. File Writer memeriksa `.part` terhadap checkpoint.
5. Setelah negosiasi Resume sukses, Engine memanggil `update_file_state(..., Transferring)` dan `update_session_state(..., Transferring)`.
6. Transfer berlanjut dari `offset_bytes` yang disepakati.

### 7.3 Restart recovery

1. Aplikasi start dan memanggil `initialize_device_id()` atau `get_device_id()`.
2. Engine memanggil `get_resumable_sessions()`.
3. UI menampilkan popup Interrupted Transfers jika ada hasil.
4. Saat user memilih Resume, Engine memuat detail sesi/file, memvalidasi checkpoint dan `.part`.
5. Jika sender offline, state tetap `Interrupted`; metadata dan `.part` dipertahankan.
6. Jika resume diterima, Engine melanjutkan dari checkpoint yang valid.

### 7.4 Cancel Session

1. User memilih Cancel Session.
2. Engine menentukan file mana yang sudah `Completed`.
3. Untuk file non-completed, Engine membatalkan proses aktif sesuai protokol.
4. File Writer menghapus `.part` file non-completed yang memang harus dibuang.
5. Engine memperbarui metadata: file non-completed menjadi `Cancelled`, sesi menjadi `Cancelled`, `completed_at_ns`/`updated_at_ns` diisi.
6. Metadata riwayat tetap ada untuk tampilan ringkasan; file final Completed tidak disentuh.

### 7.5 Retry setelah SHA mismatch

1. Verifikasi SHA-256 gagal; Engine menandai file `Failed` dengan error code yang sesuai.
2. User memilih Retry.
3. Engine memvalidasi sumber dan menghitung ulang SHA-256 sumber.
4. File Writer membersihkan `.part` dan metadata resume lokal yang tidak valid.
5. Engine memanggil `reset_file_for_retry(file_id, reset_offset_bytes=0, ...)` atau operasi setara yang disepakati.
6. Setelah negosiasi/validasi siap, Engine memindahkan state ke `Transferring` sesuai guard `state.py` dan memulai ulang dari offset 0.

## 8. Keputusan yang masih membutuhkan persetujuan tim

| ID | Keputusan | Opsi | Rekomendasi |
|---|---|---|---|
| D1 | Penyimpanan `device_id` persisten | A: tabel `app_metadata` di SQLite; B: file config terpisah; C: tabel khusus `device_identity` | A, karena sederhana dan dekat dengan metadata aplikasi; perlu persetujuan karena menambah tabel selain dua tabel utama. |
| D2 | Penamaan direction | `outgoing/incoming` atau `sender/receiver` | `outgoing/incoming` dari sudut pandang perangkat lokal, selaras dengan "arah transfer" di riwayat. |
| D3 | Representasi path | Path absolut atau relatif terhadap folder tujuan yang dipilih user | Absolut untuk implementasi awal; perlu aturan migrasi/portabilitas jika folder user berubah. |
| D4 | Cleanup metadata Completed/Cancelled | Hapus seluruh sesi atau simpan ringkasan file Completed | Simpan ringkasan minimal yang dibutuhkan riwayat; jangan hapus file final. |
| D5 | API gabungan state+checkpoint | Satu API besar atau beberapa API kecil transaksional | API kecil dengan aturan transaksi jelas; tambah helper transaksional hanya jika terbukti mengurangi inkonsistensi. |
| D6 | Kebijakan `Failed` non-resumable | Kapan metadata Failed boleh dihapus manual | Boleh hapus hanya jika user secara eksplisit membuang sesi dan tidak ada `.part`/resume yang diharapkan. |
| D7 | SQLite pragma final | WAL/FULL sekarang atau nanti | Tetapkan saat implementasi Storage dengan benchmark singkat; catat di kontrak implementasi. |
| D8 | Penyimpanan `session_dir` dan `part_path` | Simpan path penuh, simpan relatif, atau derivasi ulang | Simpan path yang dibutuhkan untuk recovery deterministik; hindari derivasi diam-diam jika ada Rename/Overwrite. |
| D9 | Batas error message | Simpan pesan penuh atau ringkas | Simpan ringkas dan sanitasi; jangan simpan payload sensitif. |

## 9. Batasan dan non-goal kontrak ini

- Kontrak ini tidak mengimplementasikan SQLite, migrasi, atau kode Storage.
- Kontrak ini tidak mengubah `src/transfer/state.py`.
- Kontrak ini tidak menambah field protokol jaringan, termasuk `mtime_ns`.
- Kontrak ini tidak menentukan detail UI.
- Kontrak ini tidak memutuskan semua detail schema yang masih terbuka di MVP 14.1; poin yang belum final dicatat di Bagian 8.