# Tahap 2 - Transfer Lifecycle Controls

Status: Selesai diimplementasikan dan diverifikasi ulang pada 2026-12-12. Keputusan Q-1 sampai Q-7 sudah di-ACC user dan diterapkan. Suite penuh lulus 283 test (test_app 26, test_application_integration 20).
Acuan: `docs/DirectP2P-MVP-v4.md` bagian 7, 8, 9, 11; `docs/PROTOCOL_CONTRACT.md`; `docs/storage-contract.md`; `docs/struktur-file.md`; `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md`; `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md`.
Catatan: `aturan-membuat-prompt-ai.txt` tidak ditemukan di repo saat plan diperbarui. Acuan yang dipakai adalah `AGENTS.md` dan dokumen proyek di atas.

## 1. Tujuan

Mengimplementasikan tiga kontrol lifecycle transfer dari Application Layer sampai Sender, Receiver, Protocol, dan Storage:

- 2A Cancel Session.
- 2B Retry dan Skip.
- 2C Protocol Integration dan Testing.

## 2. Scope dan non-goal

Dalam scope:

- API `cancel_transfer`, `retry_file`, `skip_file` di Application Layer.
- Perintah CLI `cancel`, `retry`, `skip`.
- Pesan `CANCEL` dari receiver saja, lalu integrasi Retry/Skip ke protokol.
- Transisi state file dan sesi sesuai `src/transfer/state.py`.
- Pembersihan `.part` dan metadata resume untuk file yang dibatalkan atau dilewati.
- Unit test dan integration test untuk skenario wajib.

Di luar scope:

- UI/TUI dan Network Discovery.
- Resume lintas restart (reconnect dan popup Interrupted Transfers). Itu Tahap 3.
- Pause/Resume interaktif saat transfer berjalan.
- TLS, allowlist, dan file picker.
- Perubahan `protocol_version` di luar penambahan jenis pesan.

## 3. Audit kondisi kode saat ini

| Modul | Yang sudah ada | Kesenjangan untuk Tahap 2 |
|---|---|---|
| `src/transfer/state.py` | Transisi file `Failed`+`Retry`/`Skip`/`Cancel`, `Verifying`+`Cancel`, `Pending`+`Cancel`, `Transferring`+`Cancel`, sesi `Failed`+`Retry`/`Skip`/`Cancel`, guard `_retry` (offset bukan nol hanya bila `sha256_mismatch` eksplisit `False`). | Tidak ada perubahan wajib. Transisi untuk alur ini sudah tersedia. |
| `src/storage/store.py` | `update_file_state`/`update_session_state` memvalidasi transisi lewat `file_transition_allowed`/`session_transition_allowed`. `reset_file_for_retry` hanya dari `Failed` dan membersihkan metadata. `cleanup_transfer_metadata` mode `cancelled_session`. | Belum ada helper untuk mengosongkan `offset_bytes`/`part_path` setelah file menjadi `Cancelled`/`Skipped`. `reset_file_for_retry` tidak boleh dipakai dari state terminal itu. |
| `src/transfer/part_file.py` | `PartFileWriter.open` melanjutkan dari checkpoint, memotong kelebihan `.part`, menolak bila `.part` lebih kecil dari checkpoint. | Cukup dipakai ulang untuk retry. Perlu jalur eksplisit "mulai dari 0" saat SHA mismatch. |
| `src/transfer/sender.py` | Satu koneksi per sesi, chunk Stop-and-Wait, `ACK_TIMEOUT=20`, `COMPLETE_TIMEOUT=20`, error path menandai `Interrupted`. | Tidak menangani `CANCEL`, tidak ada loop keputusan file gagal, tidak ada jalur resend, tidak ada balasan `SKIP`/`RESUME`. |
| `src/transfer/receiver.py` | Satu koneksi per sesi untuk semua file. Menulis `.part`, commit checkpoint, kirim `ACK`, verifikasi, finalisasi. `_fail`/`_fail_verifying` menandai `Failed`. | Saat file gagal, `_receive_files` berhenti dan koneksi ditutup, sehingga antrean tidak bisa dilanjutkan. Tidak kirim `CANCEL`/`SKIP`/`RESUME`. Tidak ada penungguan keputusan user. |
| `src/app.py` | `_claim` satu sesi aktif, approval bridge `_pending` dengan `threading.Event` (timeout 20 detik), event `transfer_finished`/`transfer_updated`/`offer_received`, `_active_conn`, `_active_transfer_id`, `_outgoing_socket`. | Belum ada `cancel_transfer`/`retry_file`/`skip_file` dan belum ada bridge keputusan untuk receiver. |
| `src/cli.py` | Perintah `devices`, `send`, `accept`, `reject`, `pending`, `status`, `history`, `help`, `quit`. | Belum ada `cancel`, `retry`, `skip`. |
| `src/network/protocol.py` | `MESSAGE_TYPES` memuat `CANCEL`, `RESUME`, `RESUME_ACCEPT`, `RESUME_REJECT`, `PAUSE`, `PAUSE_ACK`. `validate` memeriksa field wajib, UUID, offset, `expected_sha256`. | Belum ada `SKIP` dan belum ada sinyal file gagal dari receiver ke sender. |
| `src/network/listener.py` | Satu thread per koneksi (`_handle`). `is_busy` menolak `OFFER` baru. | Tidak berubah. Fakta ini membuat receiver boleh menunggu keputusan user tanpa memblokir `accept`. |
| `src/file_integrity.py` | `validate_source` (size, mtime, sha256), `source_fingerprint`, `sha256_file`, `read_chunk`. | Cukup untuk validasi ulang sumber saat retry di sisi sender. |

Tidak ditemukan implementasi parsial Cancel/Retry/Skip di `src/` (hasil pencarian `cancel_transfer`, `skip_file`, `retry_file`, `SKIP`, `FILE_FAILED` kosong). Tahap 0 dan Tahap 1 sudah ada di working tree. Kedua tahap itu menyentuh `state.py`, `sender.py`, `receiver.py`, `app.py`, `store.py`, dan test terkait, jadi Tahap 2 berpotensi bentrok bila ada sesi lain yang sedang mengedit file yang sama. Implementasi Tahap 2 harus dimulai setelah kondisi itu stabil dan suite penuh hijau.

## 4. Keputusan desain

D-1. CANCEL hanya receiver. Sesuai spec 8.6 receiver adalah pengendali lifecycle, dan user memilih receiver-only. Hanya receiver yang menginisiasi `CANCEL`. Sender tidak pernah mengirim `CANCEL`; sender hanya menerima lalu memprosesnya. Konsekuensinya, `cancel_transfer` hanya berlaku untuk sesi incoming. Cancel sesi outgoing tidak tersedia di MVP dan dicatat sebagai batasan.

D-2. Titik pengiriman CANCEL oleh receiver. Receiver memeriksa permintaan cancel pada batas antar-pesan: setelah sebuah `CHUNK` ditulis dan sebelum `ACK` dikirim, dan di dalam loop keputusan file gagal. Saat cancel aktif, receiver mengirim `CANCEL` sebagai ganti `ACK`. Tidak ada polling `select`; cancel saat sender diam baru terdeteksi pada pesan berikutnya.

D-3. Pembersihan saat Cancel/Skip. File yang belum `Completed` menjadi `Cancelled`/`Skipped`, file `.part` dihapus, dan `offset_bytes` dikosongkan. File `Completed` tidak disentuh. Ditambah helper storage kecil `discard_file_partial`.

D-4. Loop keputusan. Saat file gagal definitif, receiver tidak menutup koneksi. Receiver menandai file dan sesi `Failed`, lalu menunggu keputusan user (Retry/Skip/Cancel). Sender tetap di koneksi yang sama menunggu hasil file. Antrean serial: hanya satu file gagal aktif.

D-5. Protokol Retry/Skip (ACC). Tambah `FILE_FAILED` dan `SKIP`. Retry memakai ulang `RESUME`, `RESUME_ACCEPT`, dan `RESUME_REJECT` dengan `receiver_offset` 0 untuk SHA mismatch dan checkpoint untuk kegagalan lain. `FILE_FAILED` memberi sinyal definitif agar sender membedakan fase verifikasi dari fase menunggu keputusan dan memakai timeout berbeda. `PROTOCOL_VERSION` tetap 1 bukan karena asumsi kompatibilitas otomatis: spec 11.3 mengunci nilai 1, tidak ada version negotiation, dan tidak ada backward compatibility. Penambahan jenis pesan hanya kompatibel antar build yang identik; build lama menolak `FILE_FAILED` dan `SKIP` lewat `validate` lalu menutup koneksi, sesuai spec.

D-6. Offset retry. SHA mismatch selalu mulai dari offset 0 dan `.part` dibersihkan lewat `PartFileWriter.open` dengan checkpoint 0. Kegagalan lain melanjutkan dari checkpoint bila `.part` konsisten. Bila `.part` lebih kecil dari checkpoint, file tetap `Failed`.

D-7. Skip. File `Failed` menjadi `Skipped`, `.part` dihapus, `offset_bytes` dikosongkan, receiver mengirim `SKIP`, sender menandai file yang sama `Skipped` dan lanjut ke file berikutnya.

D-8. Bridge kontrol aplikasi. Application menyimpan satu objek kontrol per sesi aktif (meniru approval bridge `_pending`): `cancel_event` dan struktur `decision` (`threading.Event` + nilai). Receiver menerima handle kontrol ini. Sender tidak menerima cancel lokal karena CANCEL hanya berasal dari receiver.

D-9. CLI minimal. `cancel` tanpa argumen untuk sesi incoming aktif. `retry` dan `skip` tanpa argumen untuk file `Failed` aktif, karena antrean serial hanya punya satu file gagal pada satu waktu.

## 5. Model kontrol dan threading

- Sesi aktif tetap dijaga `_claim`/`_active_direction`.
- Sesi incoming berjalan di thread `_handle` milik listener (satu thread per koneksi). Menunggu keputusan user di thread itu tidak memblokir `accept`.
- Sesi outgoing berjalan di `_send_worker`.
- `cancel_transfer` dari thread CLI menyetel `cancel_event`. Receiver memeriksanya di batas antar-pesan, tanpa `select`. Sender tidak memeriksa cancel lokal.
- `retry_file`/`skip_file` dari thread CLI menyetel nilai keputusan dan membangun `Event`. Receiver yang menunggu membaca nilai itu.
- Timeout: `ACK_TIMEOUT=20`, `COMPLETE_TIMEOUT=20`, `RESUME_TIMEOUT=20` untuk operasi RESUME. Penungguan keputusan user tidak memakai timeout pendek; dibatasi oleh penutupan koneksi saat shutdown atau peer putus.

## 6. Sub-tahap 2A - Cancel Session

### 6.1 Modul dan file

- `src/app.py`
- `src/cli.py`
- `src/transfer/receiver.py`
- `src/transfer/sender.py`
- `src/storage/store.py`

### 6.2 Fungsi dan API

`src/app.py`:

- `cancel_transfer(self)`: kembalikan `False` bila tidak ada sesi aktif atau `_active_direction != "incoming"`. Untuk sesi incoming: set `control["cancel_event"]`; bila receiver sedang menunggu keputusan, set `decision="cancel"`; kembalikan `True`. Sesi outgoing tidak dapat dibatalkan di MVP.
- Tambah field `self._control` dan reset di `_release`.

`src/transfer/receiver.py`:

- Konstruktor menerima `control` (dict berisi `cancel_event` dan `decision`).
- `_check_cancel()` membaca `control["cancel_event"].is_set()`.
- `_cancel_session(transfer_id)`: untuk setiap file sesi yang bukan `Completed`, pindahkan ke `Cancelled` lewat `FileEvent.Cancel` dari state aktual, hapus `.part`, panggil `storage.discard_file_partial`. Lalu sesi ke `Cancelled` lewat `SessionEvent.Cancel`.
- Di `_receive_one`, sebelum `_send_ack`, bila `_check_cancel()`: kirim `CANCEL`, panggil `_cancel_session`, return hasil batal.
- Receiver hanya mengirim `CANCEL`; receiver tidak menerima `CANCEL`.

`src/transfer/sender.py`:

- Tambah exception `SenderCancelled(SenderError)` dengan `transfer_id`.
- Sender tidak menginisiasi cancel dan tidak menerima parameter `should_stop`.
- `_require_ack`: bila header `type == "CANCEL"` dan `transfer_id` cocok, raise `SenderCancelled`.
- `_handle_offer_response`: tangani `CANCEL` sebelum `ACCEPT`/`REJECT`.
- `_cancel_session(transfer_id)`: file non-`Completed` ke `Cancelled` lewat `FileEvent.Cancel` dari state aktual, lalu sesi ke `Cancelled` lewat `SessionEvent.Cancel`.

`src/storage/store.py`:

- `discard_file_partial(self, file_id, *, updated_at_ns)`: validasi file ada dan `file_state` di `{Cancelled, Skipped}`, set `offset_bytes=0`, `part_path=NULL`, kosongkan `last_error_code`/`last_error_message`, update `updated_at_ns`.

`src/cli.py`:

- Perintah `cancel`: panggil `app.cancel_transfer()`, tulis "cancelled" atau "no active transfer".
- Tambah ke `HELP`.

### 6.3 Alur sender

1. `send` mengirim chunk dan menunggu `ACK` seperti sekarang.
2. Bila `ACK` yang diterima ternyata `CANCEL` dengan `transfer_id` cocok, sender memanggil `_cancel_session` lalu raise `SenderCancelled`.
3. `_send_worker` di app menangkap `SenderCancelled`, mencatat status batal, dan mengirim event `transfer_finished` dengan `direction=outgoing` dan status sesi `Cancelled`.
4. Bila `CANCEL` diterima saat `AwaitingApproval`, sesi `AwaitingApproval` ke `Cancelled` lewat `SessionEvent.Cancel`.

### 6.4 Alur receiver

1. User memanggil `cancel_transfer`.
2. Bila `AwaitingApproval`: receiver menolak penawaran (jalur `REJECT` yang ada), sesi tidak dibuat.
3. Bila transfer berjalan: pada batas chunk berikutnya, sebelum `ACK`, receiver melihat `cancel_event`, mengirim `CANCEL` sebagai ganti `ACK`, lalu menjalankan `_cancel_session`.
4. `_cancel_session` menandai file non-`Completed` `Cancelled`, menghapus `.part`, memanggil `discard_file_partial`, menandai sesi `Cancelled`, menutup koneksi.
5. Event `transfer_finished` membawa ringkasan dari `_summarize` yang sudah ada.

### 6.5 State dan storage

- File: `Pending`/`Transferring`/`Paused`/`Interrupted`/`Verifying`/`Failed` ke `Cancelled` lewat `FileEvent.Cancel`. `Completed` tidak punya edge keluar, jadi otomatis aman.
- Sesi: `AwaitingApproval`/`Transferring`/`Paused`/`Interrupted`/`Failed` ke `Cancelled` lewat `SessionEvent.Cancel`.
- Storage: `update_file_state`, `update_session_state`, `discard_file_partial`. `.part` dihapus oleh receiver, bukan oleh storage.

### 6.6 Error dan kondisi invalid

- Tidak ada sesi aktif: `cancel_transfer` mengembalikan `False` tanpa efek.
- `StorageError` saat `_cancel_session`: fail closed, error naik ke app dan tercatat di `last_error`; `.part` tetap dihapus untuk file yang sudah ditandai.
- `CANCEL` yang diterima sender saat state sudah terminal: diabaikan, tidak menulis state.
- Cancel sesi outgoing: `cancel_transfer` mengembalikan `False`, tidak ada `CANCEL` yang dikirim.
- Cancel saat receiver idle (sender diam, tidak mengirim chunk): tidak terdeteksi sampai pesan berikutnya. Dicatat sebagai batasan di Q-3.

### 6.7 Test 2A

Unit dan integration:

- `test_app_cancel_incoming_sets_cancel`: `cancel_transfer` pada sesi incoming mengembalikan `True` dan menyetel `cancel_event`.
- `test_receiver_cancel_sends_cancel_instead_of_ack`: receiver dengan `cancel_event` aktif mengirim `CANCEL` dan tidak mengirim `ACK` untuk chunk berikutnya; file `Cancelled`, `.part` hilang, `offset_bytes=0`, sesi `Cancelled`.
- `test_sender_handles_cancel_while_waiting_ack`: sender menerima `CANCEL` di posisi `ACK`, raise `SenderCancelled`, sesi `Cancelled`.
- `test_cancel_preserves_completed_file`: dua file, file pertama `Completed`, cancel, file pertama tetap `Completed`, file kedua `Cancelled`, file final pertama tidak terhapus.
- `test_cancel_multi_file_marks_pending_and_active_cancelled`: file aktif dan file `Pending` menjadi `Cancelled`.
- `test_cancel_outgoing_not_supported`: `cancel_transfer` pada sesi outgoing mengembalikan `False` dan tidak mengirim pesan apa pun.

## 7. Sub-tahap 2B - Retry dan Skip

### 7.1 Modul dan file

- `src/app.py`
- `src/cli.py`
- `src/transfer/receiver.py`
- `src/transfer/sender.py`
- `src/transfer/state.py` (tanpa perubahan, hanya memakai guard `_retry`)
- `src/storage/store.py` (memakai `reset_file_for_retry` dan `discard_file_partial`)

### 7.2 Fungsi dan API

`src/app.py`:

- `retry_file(self)`: hanya berlaku untuk sesi incoming yang sedang menunggu keputusan; set `decision="retry"`, bangun `Event`. Kembalikan `False` bila tidak ada file `Failed` aktif.
- `skip_file(self)`: set `decision="skip"`. Kembalikan `False` bila tidak ada file `Failed` aktif.
- Keduanya membaca status file aktif dari storage sesi aktif untuk memastikan file yang menunggu memang `Failed`.

`src/cli.py`:

- `retry`: panggil `app.retry_file()`.
- `skip`: panggil `app.skip_file()`.
- Tambah ke `HELP`.

`src/transfer/receiver.py`:

- Refactor badan penerima chunk di `_receive_one` menjadi `_receive_chunks(conn, transfer_id, f, writer)` yang bisa dipanggil lagi dari offset mana pun.
- `_await_decision(conn, transfer_id, f, part_path, session_dir, policies)`: loop menunggu `control["decision"]`. Bila cancel aktif, jalur cancel.
  - `retry`: `_prepare_retry` memeriksa checkpoint dan `.part`. Jika tidak ada SHA mismatch dan `.part` konsisten, offset = checkpoint; sebaliknya offset = 0. Panggil `storage.reset_file_for_retry(f.file_id, updated_at_ns, reset_offset_bytes=offset)`. Kirim `RESUME` berisi identitas, `file_id`, `receiver_offset=offset`, `expected_sha256`. Tunggu `RESUME_ACCEPT`/`RESUME_REJECT`. Bila accept: transisi `Failed` ke `Transferring` lewat `FileEvent.Retry` dengan kondisi `source_valid=True`, `checkpoint_valid=True`, `resume_negotiated=True`, `offset=offset`, `sha256_mismatch=(penyebab mismatch)`. Buka `PartFileWriter`, lanjutkan `_receive_chunks`, lalu verifikasi dan finalisasi. Bila reject: tetap `Failed`, simpan error, kembali menunggu keputusan.
  - `skip`: hapus `.part`, transisi `Failed` ke `Skipped`, `discard_file_partial`, kirim `SKIP`, return "skip" agar `_receive_files` lanjut.
  - `cancel`: jalur `_cancel_session`, return "cancel".
- `_receive_files` menangani hasil: "completed" lanjut file berikutnya, "skip" lanjut, "cancel" berhenti, "interrupted" berhenti.

`src/transfer/sender.py`:

- Refactor loop chunk menjadi `_send_chunks(conn, transfer_id, outgoing, start_offset)` yang mengirim dari `start_offset` sampai selesai lalu `COMPLETE` dan menunggu hasil.
- `_await_file_decision(conn, transfer_id, outgoing, reason)`: loop `recv_message` dengan `RESUME_TIMEOUT`/penungguan keputusan.
  - `SKIP`: transisi `Failed` ke `Skipped`, return "skip" agar `send` lanjut ke file berikutnya.
  - `CANCEL`: jalur cancel.
  - `RESUME`: validasi sumber dengan `validate_source(outgoing.path, expected_size, expected_mtime_ns, expected_sha256)`. Bila gagal, kirim `RESUME_REJECT` dengan `SOURCE_MISSING`/`SOURCE_CHANGED` dan tetap `Failed`. Bila lolos, transisi `Failed` ke `Transferring` lewat `FileEvent.Retry` (`source_valid=True`, `checkpoint_valid=True`, `resume_negotiated=True`, `offset=receiver_offset`, `sha256_mismatch=False` bila offset>0), kirim `RESUME_ACCEPT` dengan `offset`, lalu `_send_chunks` dari `offset`.
- `send` menangani hasil per file: "completed" lanjut, "skip" lanjut, "cancel" raise `SenderCancelled`.

`src/storage/store.py`:

- Tidak ada fungsi baru. `reset_file_for_retry` dan `discard_file_partial` dipakai ulang.

### 7.3 Alur sender

1. Sender mengirim chunk. Setelah `COMPLETE`, bila menerima `COMPLETE_ACK`, file `Completed` dan lanjut.
2. Bila menerima `FILE_FAILED`, sender transisi file `Transferring` ke `Failed` (`FileError`) dan sesi ke `Failed` (`FileFailed`), lalu masuk `_await_file_decision`.
3. `SKIP` dari receiver: file `Failed` ke `Skipped`, lanjut ke file berikutnya.
4. `RESUME` dari receiver: validasi sumber. Gagal validasi: kirim `RESUME_REJECT`, tetap `Failed`, tunggu keputusan lagi. Lolos: kirim `RESUME_ACCEPT`, kirim ulang dari offset.
5. `CANCEL`: jalur cancel.

### 7.4 Alur receiver

1. Verifikasi file gagal (misal SHA mismatch lewat `_fail_verifying`) atau error definitif lain. File dan sesi menjadi `Failed`.
2. Receiver masuk `_await_decision`, koneksi tetap terbuka.
3. User memilih `retry` atau `skip` lewat CLI atau API.
4. Retry: siapkan offset, kirim `RESUME`, tunggu jawaban sender, lanjutkan atau tetap `Failed`.
5. Skip: bersihkan, kirim `SKIP`, lanjut ke file berikutnya.
6. Setelah semua file diproses, sesi menjadi `Completed` walau ada file `Skipped`. Ringkasan menyebut jumlah `Completed` dan `Skipped` agar partial success terlihat.

### 7.5 State dan storage

- File `Failed` ke `Transferring` lewat `FileEvent.Retry`. Guard `_retry` di `state.py` menolak offset bukan nol bila `sha256_mismatch` bukan `False`, dan menuntut `source_valid`, `checkpoint_valid`, `resume_negotiated`.
- File `Failed` ke `Skipped` lewat `FileEvent.Skip`.
- Sesi `Failed` ke `Transferring` lewat `SessionEvent.Retry`/`Skip`, atau ke `Cancelled`.
- `reset_file_for_retry` hanya dipanggil saat file masih `Failed`. `discard_file_partial` hanya saat `Cancelled`/`Skipped`.
- `.part` untuk retry dari 0 dipotong oleh `PartFileWriter.open` karena checkpoint 0.

### 7.6 Error dan kondisi invalid

- Retry/Skip saat file bukan `Failed`: `app.retry_file`/`skip_file` mengembalikan `False`; storage juga menolak transisi ilegal dengan `StorageConflictError`.
- Sumber berubah saat retry: sender kirim `RESUME_REJECT` dengan `SOURCE_CHANGED`/`SOURCE_MISSING`, file tetap `Failed`.
- `.part` lebih kecil dari checkpoint: receiver menolak melanjutkan, file tetap `Failed`, error code `CHECKPOINT_INVALID`.
- File `Completed` tidak bisa di-reset: `reset_file_for_retry` menolak, dan file itu juga tidak masuk daftar yang dibatalkan.
- `SKIP` untuk file yang bukan gagal: diabaikan oleh sender, tidak menulis state.
- `SKIP` hanya dikirim receiver. Sender tidak mengirim `SKIP`.

### 7.7 Test 2B

- `test_retry_rejected_when_file_not_failed`: `retry_file` pada file `Completed`/`Transferring` mengembalikan `False`, state tidak berubah.
- `test_skip_rejected_when_file_not_failed`: sama untuk `skip_file`.
- `test_retry_after_sha_mismatch_starts_at_zero`: file `Verifying` gagal SHA, retry, `reset_file_for_retry(reset_offset_bytes=0)`, `RESUME` dikirim dengan `receiver_offset=0`, `.part` dipotong ke 0.
- `test_retry_with_changed_source_stays_failed`: sender menolak `validate_source`, kirim `RESUME_REJECT SOURCE_CHANGED`, file tetap `Failed`.
- `test_skip_advances_queue`: file pertama `Failed`, skip, file kedua `Pending` ke `Transferring`, file pertama `Skipped`.
- `test_skip_removes_part_and_clears_offset`: `.part` hilang, `offset_bytes=0`, `part_path=NULL`.
- `test_retry_continues_from_checkpoint_when_valid`: kegagalan non-hash dengan `.part` konsisten melanjutkan dari checkpoint.
- `test_retry_source_invalid_keeps_failed`: validate_source gagal, file tetap `Failed`.

## 8. Sub-tahap 2C - Protocol Integration dan Testing

### 8.1 Modul dan file

- `src/network/protocol.py`
- `docs/PROTOCOL_CONTRACT.md`
- `tests/test_protocol.py`
- `tests/test_application_integration.py`
- `tests/test_sender.py`
- `tests/test_receiver.py`

### 8.2 Fungsi dan API

`src/network/protocol.py`:

- Tambah ke `MESSAGE_TYPES`: `FILE_FAILED`, `SKIP`.
- Tambah ke `REQUIRED_FIELDS`: `FILE_FAILED` = (`transfer_id`, `file_id`, `reason`); `SKIP` = (`transfer_id`, `file_id`).
- `validate`: untuk `FILE_FAILED`, `reason` harus salah satu `HASH_MISMATCH`, `SOURCE_INVALID`, `FILE_ERROR`.
- `PROTOCOL_VERSION` tetap `1`. Ini bukan asumsi kompatibilitas otomatis: spec 11.3 mengunci nilai 1, tidak ada version negotiation, dan tidak ada backward compatibility. Menambah jenis pesan adalah perubahan wire contract yang hanya kompatibel antar build identik. `validate` harus mengenali `FILE_FAILED` dan `SKIP` sebelum engine memakainya; build lama menolak keduanya dan menutup koneksi, sesuai spec.

`docs/PROTOCOL_CONTRACT.md`:

- Tambah baris `FILE_FAILED` dan `SKIP` di tabel field wajib.
- Catat bahwa `RESUME`/`RESUME_ACCEPT`/`RESUME_REJECT` dipakai juga untuk Retry dalam satu sesi.
- Catat alasan `protocol_version` tetap 1 dan syarat kedua peer memakai build identik.
- Catat bahwa `CANCEL` hanya dikirim receiver.

### 8.3 Alur integrasi sender dan receiver

1. Sender dan receiver memakai koneksi yang sama sepanjang sesi, termasuk setelah file gagal.
2. Urutan pesan untuk file gagal: `COMPLETE` dari sender, lalu `FILE_FAILED` dari receiver, lalu salah satu dari `SKIP`, `RESUME`, `CANCEL`.
3. Retry: `RESUME` dari receiver, `RESUME_ACCEPT`/`RESUME_REJECT` dari sender, lalu chunk lagi, lalu `COMPLETE`.
4. Cancel hanya datang dari receiver: sebagai ganti `ACK`, atau di posisi keputusan. Sender tidak pernah mengirim `CANCEL`.

### 8.4 State dan storage

Tidak ada perubahan tambahan di luar 2A dan 2B. 2C memastikan pesan baru divalidasi sebelum menyentuh state atau disk, sesuai aturan `protocol.py`.

### 8.5 Error dan kondisi invalid

- `FILE_FAILED`/`SKIP`/`RESUME` dengan `transfer_id`/`file_id` yang tidak cocok: `ProtocolViolation`, koneksi ditutup, state tidak berubah.
- Pesan tidak dikenal atau field wajib hilang: `ProtocolError` dari `validate`, pesan ditolak sebelum menulis.
- `RESUME_REJECT` dengan reason di luar himpunan: ditolak `validate`.

### 8.6 Test 2C

- `test_protocol_accepts_file_failed_and_skip`: header valid lolos `validate`.
- `test_protocol_rejects_unknown_file_failed_reason`: reason salah ditolak.
- `test_protocol_skip_requires_file_id`: field hilang ditolak.
- Integration (sender nyata dan receiver nyata lewat loopback, pola `test_sender` yang sudah ada):
  - `test_integration_cancel_while_waiting_ack`: cancel saat sender menunggu `ACK`; kedua peer `Cancelled`; `.part` bersih; file `Completed` sebelumnya utuh.
  - `test_integration_cancel_multi_file`: tiga file, cancel saat file kedua; file pertama `Completed`, file kedua dan ketiga `Cancelled`.
  - `test_integration_retry_after_sha_mismatch`: receiver menerima `.part` yang salah, verifikasi gagal, retry dari 0, file akhirnya `Completed` dengan sha benar.
  - `test_integration_retry_changed_source_stays_failed`: sumber diubah setelah penawaran, retry ditolak `SOURCE_CHANGED`, kedua peer melaporkan file `Failed`.
  - `test_integration_skip_advances_queue`: file pertama gagal, skip, file kedua `Completed`.
  - `test_integration_peers_in_sync_after_skip`: status file kedua peer sama setelah skip.
  - `test_integration_peers_in_sync_after_cancel`: status sesi dan file kedua peer sama setelah cancel.

### 8.7 Risiko dan dependensi 2C

- Bergantung pada 2A dan 2B selesai. Pesan baru harus ditambahkan sebelum engine memakainya.
- Menambah jenis pesan tanpa menaikkan `protocol_version` tidak otomatis kompatibel. Dua peer wajib memakai build identik. Peer lama menolak jenis pesan baru lewat `validate` dan menutup koneksi; ini sesuai spec 11.3 yang menyatakan tidak ada backward compatibility.
- Risiko urutan: receiver bisa mengirim `FILE_FAILED` saat sender masih di dalam `_send_file` menunggu `COMPLETE_ACK`. Dispatch di sender harus menerima `FILE_FAILED` di posisi itu.

## 9. Daftar file terdampak

| File | Perubahan | Sub-tahap |
|---|---|---|
| `src/app.py` | `cancel_transfer` (incoming saja), `retry_file`, `skip_file`, bridge kontrol, penanganan `SenderCancelled` di `_send_worker` | 2A, 2B |
| `src/cli.py` | perintah `cancel`, `retry`, `skip`, `HELP` | 2A, 2B |
| `src/transfer/receiver.py` | `control`, `_check_cancel`, `_cancel_session`, `_cancel_file`, `_await_decision`, `_receive_chunks` (refactor), `_prepare_retry`, penanganan `CANCEL`/`SKIP`/`RESUME` | 2A, 2B |
| `src/transfer/sender.py` | `SenderCancelled`, `_cancel_session`, `_send_chunks` (refactor), `_await_file_decision`, penanganan `CANCEL`/`SKIP`/`FILE_FAILED`/`RESUME`; sender tidak mengirim `CANCEL` | 2A, 2B |
| `src/storage/store.py` | `discard_file_partial` | 2A |
| `src/network/protocol.py` | `FILE_FAILED`, `SKIP` di `MESSAGE_TYPES`, `REQUIRED_FIELDS`, `validate` | 2C |
| `docs/PROTOCOL_CONTRACT.md` | baris pesan baru, catatan retry via RESUME | 2C |
| `docs/storage-contract.md` | `discard_file_partial`, catatan offset retry dan cleanup cancel/skip | 2A, 2B |
| `tests/test_app.py` | test cancel/retry/skip API | 2A, 2B |
| `tests/test_receiver.py` | test cancel, retry, skip receiver | 2A, 2B |
| `tests/test_sender.py` | test cancel, retry, skip sender | 2A, 2B |
| `tests/test_protocol.py` | test `FILE_FAILED`, `SKIP` | 2C |
| `tests/test_application_integration.py` | skenario end-to-end | 2C |
| `-project-progress.md` | centang item Cancel/Retry/Skip dan integration test saat build | build |

`docs/struktur-file.md` tidak berubah karena tidak ada modul atau file `src/` baru. `plans/` sudah terdaftar.

## 10. Matriks test wajib

| Skenario wajib | Sub-tahap | Lokasi test |
|---|---|---|
| Cancel ketika transfer berlangsung | 2A | `test_receiver_cancel_sends_cancel_instead_of_ack`, `test_integration_cancel_multi_file` |
| Cancel ketika sender menunggu ACK | 2A | `test_sender_handles_cancel_while_waiting_ack`, `test_integration_cancel_while_waiting_ack` |
| Cancel pada sesi multi-file | 2A | `test_cancel_multi_file_marks_pending_and_active_cancelled`, `test_integration_cancel_multi_file` |
| File Completed tetap utuh setelah Cancel | 2A | `test_cancel_preserves_completed_file` |
| Retry setelah SHA-256 mismatch mulai offset 0 | 2B | `test_retry_after_sha_mismatch_starts_at_zero`, `test_integration_retry_after_sha_mismatch` |
| Retry dengan sumber berubah tetap gagal | 2B | `test_retry_with_changed_source_stays_failed`, `test_integration_retry_changed_source_stays_failed` |
| Skip membuat antrean lanjut | 2B | `test_skip_advances_queue`, `test_integration_skip_advances_queue` |
| Retry dan Skip ditolak bila file bukan Failed | 2B | `test_retry_rejected_when_file_not_failed`, `test_skip_rejected_when_file_not_failed` |
| Kedua peer tetap sinkron setelah Skip atau Cancel | 2C | `test_integration_peers_in_sync_after_skip`, `test_integration_peers_in_sync_after_cancel` |

## 11. Acceptance criteria

- `cancel_transfer`, `retry_file`, `skip_file` tersedia di Application dan CLI.
- `CANCEL` hanya dikirim receiver. Sender menerima dan memprosesnya saat menunggu ACK, saat menunggu `COMPLETE_ACK`, dan saat menunggu keputusan; kedua peer berakhir di state konsisten.
- File non-`Completed` menjadi `Cancelled`/`Skipped`, `.part` terhapus, `offset_bytes=0`, `part_path=NULL`.
- File `Completed` tidak berubah dan tidak terhapus oleh Cancel/Skip.
- Retry hanya dari `Failed`; SHA mismatch mulai offset 0; sumber divalidasi ulang di sender; sumber berubah membuat file tetap `Failed`.
- Skip melanjutkan antrean ke file berikutnya tanpa konfirmasi tambahan.
- `cancel_transfer` pada sesi outgoing mengembalikan `False`; cancel outgoing tidak didukung di MVP.
- Sesi tetap `Completed` walau ada file `Skipped`, dan ringkasan menampilkan jumlah `Completed` dan `Skipped`.
- Semua test wajib di bagian 10 lulus, ditambah suite lama.
- `docs/PROTOCOL_CONTRACT.md`, `docs/storage-contract.md`, dan `docs/struktur-file.md` konsisten dengan kode.
- Tidak ada `git add`, `git commit`, `git push`.

## 12. Urutan implementasi

1. ACC keputusan di bagian 13.
2. 2A: `store.discard_file_partial` dan test storage, lalu receiver cancel, lalu penanganan `CANCEL` di sender, lalu app `cancel_transfer` (incoming), lalu CLI `cancel`.
3. 2B: refactor `_receive_chunks` dan `_send_chunks`, lalu loop keputusan receiver dan sender, lalu `retry_file`/`skip_file`, lalu CLI.
4. 2C: `protocol.py` pesan `FILE_FAILED`/`SKIP`, lalu docs, lalu integration test.
5. Perbarui `-project-progress.md` saat build.
6. Jalankan `python -m unittest discover -s tests -v` sampai hijau.

## 13. Keputusan yang sudah di-ACC

Semua pertanyaan lama sudah dijawab user dan sudah diterapkan pada dokumen ini.

| # | Keputusan |
|---|---|
| Q-1 | Tambah `FILE_FAILED` dan `SKIP`. Retry memakai `RESUME`/`RESUME_ACCEPT`/`RESUME_REJECT`. |
| Q-2 | `CANCEL` hanya receiver. Sender tidak menginisiasi cancel. |
| Q-3 | Cancel dicek pada batas antar-pesan, tanpa polling `select`. |
| Q-4 | SHA-256 mismatch mulai dari 0 dan partial dibersihkan. Kegagalan lain lanjut dari checkpoint bila `.part` konsisten. |
| Q-5 | Tambah helper `discard_file_partial`; `reset_file_for_retry` tidak dipakai untuk cleanup. |
| Q-6 | `retry` dan `skip` tanpa argumen, berlaku pada file `Failed` aktif. |
| Q-7 | Sesi tetap `Completed` walau ada `Skipped`, dengan ringkasan partial success. |

Detail implementasi yang masih perlu dikonfirmasi saat build, bukan keputusan desain baru:

- O-1. Himpunan `reason` untuk `FILE_FAILED`: usulan `HASH_MISMATCH`, `SOURCE_INVALID`, `FILE_ERROR`.
- O-2. Apakah receiver mengirim `FILE_FAILED` untuk setiap kegagalan definitif, termasuk error filesystem, sebelum menunggu keputusan. Usulan ya.

## 14. Catatan implementasi

- `CHECKPOINT_INVALID` dan reason `RESUME_REJECT` belum bisa dipersist. Storage belum punya API untuk menulis `last_error_code` tanpa transisi state, jadi file tetap `Failed` dan receiver menunggu keputusan lagi.
- `_send_chunks` mengembalikan `(outcome, reason)`, bukan satu nilai, agar `FILE_FAILED` bisa meneruskan alasan kegagalan ke loop keputusan.

## 15. Risiko

- Menambah jenis pesan protokol menyentuh kontrak jaringan. Kedua peer harus memakai build yang sama. Dicatat di `docs/PROTOCOL_CONTRACT.md`.
- Receiver dan sender berubah cukup besar karena loop keputusan. Suite lama harus tetap hijau.
- Potensi bentrok dengan sesi lain yang mengedit `sender.py`, `receiver.py`, `app.py`, `store.py`, `state.py`. Pastikan Tahap 0/1 stabil dan di-commit lebih dulu.
- Cancel saat peer diam tidak terdeteksi sampai pesan berikutnya (Q-3).
- Penungguan keputusan user memakai thread listener per koneksi. Selama menunggu, sesi tetap busy sehingga `OFFER` baru ditolak `BUSY`.
