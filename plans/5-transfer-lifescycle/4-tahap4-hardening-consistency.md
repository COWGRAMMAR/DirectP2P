# Tahap 4 - Hardening dan Konsistensi

Status: Tahap 4 selesai dan terverifikasi (4D, 4B, 4C, 4A). 331 test lulus dengan `-W error::ResourceWarning` per 2026-12-13.
Acuan: `docs/DirectP2P-MVP-v4.md` bagian 8.10, 9.1, 9.5, 12; `docs/PROTOCOL_CONTRACT.md`; `docs/storage-contract.md`; `docs/struktur-file.md`; `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md`; `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md`; `plans/5#-transfer-lifescycle/2#-tahap2-transfer-lifecycle-controls.md`; `plans/5#-transfer-lifescycle/3#-tahap3-pause-resume-recovery.md`.

## 1. Tujuan dan scope

Tahap 4 menutup sisa masalah teknis setelah fitur utama tersedia. Fokusnya konsistensi state, ketahanan terhadap timeout dan error, keamanan penggunaan storage dari banyak thread, ketepatan metadata dan riwayat, serta keandalan test.

Tahap 2 dan Tahap 3 sudah mendarat di disk. Karena itu 4A tidak lagi terblokir, dan `RESUME_TIMEOUT` yang sudah ada di `src/network/protocol.py:8` cukup diverifikasi, bukan ditambah.

Sub-tahap:

- 4A Timeout dan connection error handling.
- 4B Storage dan thread safety.
- 4C Status, metadata, dan riwayat transfer.
- 4D Code cleanup dan test reliability.

Dalam scope:

- Perbaikan perilaku timeout dan pemetaan error ke state `Interrupted` atau `Failed`.
- Verifikasi perilaku `RESUME_TIMEOUT` yang sudah ada di jalur resume.
- Penjagaan thread affinity SQLite dan atomisitas pembuatan sesi.
- Progress outgoing dan `transfer_id` yang tersedia sejak awal.
- Pencatatan sesi `Rejected` sisi penerima, file `Pending`-nya, dan baris riwayat tingkat sesi.
- Penyimpanan nama peer dari Discovery.
- Reset `_last_error` pada awal sesi.
- Perbaikan ResourceWarning dan penambahan test error path.

Di luar scope:

- Implementasi Cancel, Retry, Skip, Pause, Resume, dan recovery lintas restart. Itu sudah selesai di Tahap 2 dan Tahap 3 dan tidak diubah lagi di sini.
- Perubahan UI atau Network Discovery.
- Refactoring besar storage layer.
- Automatic retry atau backoff, sesuai `docs/DirectP2P-MVP-v4.md:735`.

## 2. Hasil audit kode saat rewrite

Audit dilakukan pada working tree 2026-12-13. Tahap 0 sampai Tahap 3 sudah ada di disk. Simbol yang dulu dianggap belum ada sekarang tersedia: `cancel_transfer`, `retry_file`, `skip_file`, `_await_decision`, `_skip_file`, `_retry_file`, `_send_chunks`, `FILE_FAILED`, `RESUME_TIMEOUT`, `resume_transfer`, dan `_serve_resume`.

| Modul | Kondisi saat ini | Bukti |
|---|---|---|
| `src/transfer/sender.py` | Empat konstanta timeout: `TCP_CONNECT_TIMEOUT`, `OFFER_TIMEOUT`, `ACK_TIMEOUT`, `COMPLETE_TIMEOUT`, semua 20. `RESUME_TIMEOUT` diimpor dari `protocol.py:8` dan dipakai di jalur resume. `_send_chunks` dan `_resume_file` sudah ada. `peer_device_name` diisi `receiver_device_id`. Sesi dan file dibuat di dua transaksi. | `sender.py:34-37`, `sender.py:340`, `sender.py:444`, `sender.py:337-372`, `sender.py:234`, `sender.py:229` lalu `sender.py:263` |
| `src/transfer/receiver.py` | Chunk timeout dan connection error menandai `Interrupted`, `.part` dipertahankan. `_await_decision`, `_skip_file`, `_retry_file`, `_serve_resume` sudah ada. Sesi dibuat setelah approval, dan `_reject` tidak mencatat apa pun. `session_dir.mkdir` berjalan sebelum `_create_session`. `peer_device_name` diisi `offer.sender_device_id`. | `receiver.py:655-665`, `receiver.py:673`, `receiver.py:700`, `receiver.py:732`, `receiver.py:264`, `receiver.py:239`, `receiver.py:1113-1122`, `receiver.py:243` lalu `receiver.py:249`, `receiver.py:361` |
| `src/transfer/part_file.py` | Urutan durability: tulis, flush, fsync, commit checkpoint. Receiver mengirim ACK setelah langkah ini. `close` hanya menutup handle. | `part_file.py:107-126`, `part_file.py:128-131`, `receiver.py:652` |
| `src/app.py` | `APPROVAL_TIMEOUT=20`. `resume_transfer`, `cancel_transfer`, `retry_file`, `skip_file` sudah ada. `_active_transfer_id` hanya terisi di jalur resume sebelum transfer berjalan; jalur fresh mengisinya setelah `sender.send` kembali. `_last_error` direset hanya di jalur sukses dan batal outgoing. `_on_offer` tidak mereset. `self._storage` dipakai dari thread pemanggil. | `app.py:50`, `app.py:309`, `app.py:572`, `app.py:591`, `app.py:594`, `app.py:374-376`, `app.py:392-395`, `app.py:400`, `app.py:471-507`, `app.py:602` dan `app.py:606`, `app.py:622`, `app.py:650`, `app.py:657` |
| `src/storage/store.py` | `sqlite3.connect(..., isolation_level=None)` tanpa `check_same_thread`. `create_transfer_session` dan `add_transfer_files` transaksi terpisah. `list_transfer_history` memilih `peer_device_name` dan hanya memfilter file terminal. `cleanup_transfer_metadata` punya mode `rejected_session`. | `store.py:1220`, `store.py:427`, `store.py:483`, `store.py:1045-1103`, `store.py:1057`, `store.py:1148-1175` |
| `src/storage/models.py`, `src/cli.py` | History record membawa `peer_device_name`, dan CLI mencetaknya. Nilai yang disimpan masih device id. | `models.py:61-68`, `cli.py:118-127` |
| `src/network/protocol.py` | `OFFER` membawa `sender_device_id`, bukan nama pengirim. `RESUME_TIMEOUT` dan `FILE_FAILED` sudah ada. | `protocol.py:31`, `protocol.py:8`, `protocol.py:22` |
| `src/network/listener.py` | Satu thread per koneksi, `CLIENT_TIMEOUT=20`. Tidak diubah Tahap 4. | `listener.py:12`, `listener.py:66` |
| `tests/` | Ada test sender untuk resume dan reject, dan test receiver untuk lifecycle. Tidak ada test progress outgoing, `transfer_id` awal, reset `_last_error`, riwayat `Rejected` per sesi, nama peer manusia, threading storage, atomisitas sesi, dan timeout `RESUME`. | `tests/test_sender.py:383-390`, `tests/test_receiver.py:402`, `tests/test_storage.py:735` |

## 3. Daftar temuan yang masih relevan

### 4A Timeout dan connection error

- A-1. `RESUME_TIMEOUT` sudah ada di `protocol.py:8` dan dipakai `sender.py:340` lewat `conn.settimeout(RESUME_TIMEOUT)`. Tidak ada test yang mengunci perilakunya. Sisa pekerjaan 4A: verifikasi bahwa timeout ini menandai `Interrupted` dan tidak menghapus `.part`, lalu dokumentasikan.
- A-2. Race approval dan offer. `OFFER_TIMEOUT=20` (`sender.py:35`) sama dengan `APPROVAL_TIMEOUT=20` (`app.py:50`). Sender bisa timeout tepat saat user masih memutuskan, lalu receiver menerima `ACCEPT` ke socket yang sudah ditutup. ACC Q-1 menurunkan `APPROVAL_TIMEOUT` ke 15 detik.
- A-3. ACK dikirim setelah fsync dan commit checkpoint (`part_file.py:107-126`, lalu `receiver.py:652`). Pada storage lambat, satu chunk bisa melewati `ACK_TIMEOUT=20`, sender menandai `Interrupted`, receiver tetap menulis dan mengirim ACK ke koneksi yang sudah putus. ACC Q-2 mempertahankan urutan ini.
- A-4. Pemetaan timeout ke state sudah benar: sender menandai `Interrupted` pada `OSError`/`socket.timeout` (`sender.py:330-335`), receiver menandai `Interrupted` pada `socket.timeout`/`ConnectionError`/`OSError` (`receiver.py:655-665`). `.part` dan checkpoint dipertahankan karena `close` hanya menutup handle (`part_file.py:128-131`). Perilaku ini dikunci oleh test 4A: `test_offer_timeout_marks_interrupted`, `test_ack_timeout_marks_interrupted`, `test_ack_timeout_both_peers_end_interrupted`, `test_resume_timeout_marks_interrupted`, dan `test_connection_drop_preserves_part`.
- A-5. `_fail_session_if_created` menelan `StateTransitionError` tanpa jejak (`receiver.py:1098-1105`). Pola yang sama ada di `sender.py:764-779` (`_mark_interrupted` memakai `pass` pada `StateTransitionError`). Bila edge tidak valid, file dan sesi bisa berbeda state tanpa log. Ini risiko konsistensi, bukan bug yang terbukti.
- A-6. Tidak ada automatic retry atau backoff. Ini sesuai spec, tidak diubah.

### 4B Storage dan thread safety

- B-1. `open_storage` tidak memakai `check_same_thread=False` (`store.py:1220`). Aplikasi membuka satu koneksi per thread pekerja, tetapi `self._storage` yang dibuka di thread `start()` dipakai dari thread pemanggil di empat tempat: `_request_decision` (`app.py:602` lalu `app.py:606`), `get_transfer_status` (`app.py:622`), `get_transfer_history` (`app.py:650`), dan `get_resumable_sessions` (`app.py:657`). Aman untuk CLI sekarang karena pemanggilnya thread yang sama, tetapi menjadi `sqlite3.ProgrammingError` bila UI masa depan memanggil dari thread lain.
- B-2. `create_transfer_session` dan `add_transfer_files` adalah dua transaksi terpisah: `sender.py:229` lalu `sender.py:263`, dan `receiver.py:356` lalu `receiver.py:399`. Crash di antaranya meninggalkan sesi tanpa file. ACC Q-6 menambah `create_transfer_with_files`.
- B-3. Receiver membuat sesi hanya setelah approval (`receiver.py:234-252`). Penolakan mengirim `REJECT` tanpa menyimpan record apa pun (`receiver.py:239`, `receiver.py:1113-1122`). Ini juga temuan 4C.
- B-4. `session_dir.mkdir` dilakukan sebelum `_create_session` (`receiver.py:243` lalu `receiver.py:249`). Crash setelah mkdir meninggalkan direktori kosong. `.part` dibuat lazy oleh `PartFileWriter`, jadi tidak ada `.part` yatim pada jalur normal.
- B-5. Konsistensi `.part` dengan state sudah benar: file `Completed` dihasilkan lewat `os.replace`, file `Failed`/`Interrupted` mempertahankan `.part` untuk retry atau resume. Tidak diubah.
- B-6. Pemetaan error database sudah konsisten lewat `_map_db_error`. Tidak perlu mengganti storage layer.

### 4C Status, metadata, dan riwayat

- C-1. Progress outgoing tidak tersedia selama transfer. `_active_transfer_id` baru diisi setelah `sender.send` kembali (`app.py:392-394`), sementara sesi sudah dibuat di awal `send`. Hanya jalur resume yang mengisi lebih awal (`app.py:374-376`). Poller melewati sesi karena `transfer_id` masih `None`.
- C-2. `_last_error` direset hanya setelah `sender.send` sukses (`app.py:395`) dan setelah `SenderCancelled` (`app.py:400`). Jalur incoming di `_on_offer` (`app.py:471-507`) tidak pernah mereset, jadi sesi baru bisa menampilkan error lama.
- C-3. Sesi `Rejected` sisi penerima tidak tercatat (`receiver.py:239`, `receiver.py:1113-1122`). `docs/storage-contract.md:354` mengizinkan sesi `Rejected` ada tanpa `.part`. ACC Q-3 memutuskan sesi dan file `Pending`-nya dicatat, dan riwayat menampilkannya sebagai baris tingkat sesi.
- C-4. Nama peer disimpan sebagai device id: `peer_device_name=receiver_device_id` (`sender.py:234`) dan `peer_device_name=offer.sender_device_id` (`receiver.py:361`). History dan CLI sudah membaca field itu (`store.py:1067`, `cli.py:118-127`), jadi yang salah hanya nilai yang disimpan.
- C-5. `OFFER` tidak membawa nama pengirim (`protocol.py:31`). ACC Q-5 memutuskan nama peer diambil dari Discovery, tanpa perubahan protokol.

### 4D Code cleanup dan test reliability

- D-1. Selesai. Dua sumber ResourceWarning ada di `tests/test_part_file.py`: `test_call_order_is_write_flush_fsync_checkpoint` (baris 327) dan `test_checkpoint_not_called_when_write_fails` (baris 340). Keduanya mengganti `writer._handle` dengan `mock.Mock`, sehingga handle `BufferedRandom` asli yatim dan ditutup saat finalisasi interpreter. Perbaikan: panggil `writer._handle.close()` sebelum mengganti handle. Kandidat lama (factory di test receiver, socket probe di test app) tidak menghasilkan warning.
- D-2. `SendResult.completed_file_ids` (`sender.py:74`) tidak dipakai `app.py` maupun `cli.py`, tetapi dipakai lima assertion di `tests/test_sender.py`. Field ini dipertahankan; menghapusnya bukan pekerjaan Tahap 4.
- D-3. Logika `_mark_failed`, `_mark_interrupted`, `_fail`, `_interrupt` terduplikasi di sender dan receiver. Tidak direfactor pada Tahap 4 karena bukan manfaat teknis langsung.
- D-4. Coverage kurang: tidak ada test untuk progress outgoing, `transfer_id` awal, reset `_last_error`, riwayat `Rejected` per sesi, nama peer manusia, threading storage, atomisitas sesi, dan `RESUME_TIMEOUT`.

## 4. Prioritas dan tingkat risiko

| Temuan | Dampak | Prioritas | Risiko |
|---|---|---|---|
| A-2 race approval/offer | Sender timeout padahal user menerima; state peer tidak sinkron | Tinggi | Sedang, hanya mengubah konstanta dan urutan |
| C-1 progress outgoing | Status transfer tidak terlihat selama berjalan | Tinggi | Sedang, menyentuh signature `Sender.send` |
| C-3 Rejected tidak tercatat | Riwayat penerimaan tidak lengkap | Tinggi | Sedang, menyentuh query history dan CLI |
| C-4 nama peer salah | Riwayat menampilkan UUID | Tinggi | Rendah, plumbing nama |
| B-1 thread affinity | `ProgrammingError` bila dipanggil dari thread lain | Sedang | Rendah bila pakai koneksi per panggilan |
| B-2 sesi tanpa file | Record setengah jadi setelah crash | Sedang | Sedang, perlu transaksi atomik |
| C-2 `_last_error` lama | Status menyesatkan | Sedang | Rendah |
| A-1 `RESUME_TIMEOUT` | Perilaku belum terkunci test | Sedang | Rendah, konstanta dan jalur sudah ada |
| A-3 ACK vs fsync | Interrupted palsu pada storage lambat | Sedang | Rendah, dokumentasi dan test |
| A-5 edge invalid tanpa log | File dan sesi bisa berbeda state | Rendah | Rendah |
| D-1 ResourceWarning | Test bising, potensi handle bocor | Rendah | Rendah |
| D-2 dead data | Kebingungan kecil | Rendah | Rendah |

## 5. Keputusan desain

- D-1. Timeout tetap dipetakan ke `Interrupted` untuk kegagalan yang dapat dipulihkan, sesuai `docs/DirectP2P-MVP-v4.md:736-739`. Kegagalan sebelum transfer memerlukan tiga transisi baru: `AwaitingApproval + Interrupt -> Interrupted` dan `Pending + Interrupt -> Interrupted` untuk OFFER timeout (sesi dan file yang belum mulai berhenti bersama), serta `AwaitingApproval + FileFailed -> Failed` untuk connect gagal. Tanpa ketiganya `_mark_offer_interrupted`/`_mark_session_failed` menelan `StateTransitionError`, sehingga sesi tertinggal di `AwaitingApproval` dan file di `Pending`; `AwaitingApproval` tidak pernah dipilih `get_resumable_sessions` dan file `Pending` menahan cleanup. Tabel transisi `docs/DirectP2P-MVP-v4.md` bagian 8.4 belum memuat ketiga edge ini.
- D-2. `APPROVAL_TIMEOUT` receiver turun dari 20 ke 15 detik. `OFFER_TIMEOUT` tetap 20. Receiver menolak sebelum sender timeout (ACC Q-1).
- D-3. Urutan durability dipertahankan: ACK dikirim setelah fsync dan commit checkpoint. `ACK_TIMEOUT` tetap 20 dan didokumentasikan harus melebihi waktu fsync terburuk (ACC Q-2).
- D-4. Hapus ketergantungan `self._storage` lintas thread untuk baca. `_request_decision`, `get_transfer_status`, `get_transfer_history`, dan `get_resumable_sessions` membuka koneksi singkat per panggilan dan menutupnya. Pola satu koneksi per thread dipertahankan.
- D-5. Tambah satu helper atomik `create_transfer_with_files(record, files)` di Storage, dipakai sender dan receiver (ACC Q-6).
- D-6. Sesi `Rejected` disimpan saat penerima menolak, beserta file `Pending`-nya. Riwayat menampilkan sesi `Rejected` sebagai baris tingkat sesi, bukan baris file terminal (ACC Q-3).
- D-7. Nama peer diambil dari Discovery dan diteruskan ke engine. Sender menerima `receiver_device_name`; receiver menerima resolver `peer_name(sender_device_id)`. Tidak ada perubahan protokol (ACC Q-5).
- D-8. Progress outgoing memakai callback `on_session_started(transfer_id)` di `Sender.send`. Application mengisi `_active_transfer_id` saat sesi dibuat (ACC Q-4).
- D-9. `_last_error` direset di awal setiap sesi, baik outgoing (`send_files`) maupun incoming (`_on_offer`).
- D-10. Perbaikan 4D hanya menutup resource dan menambah test. Tidak ada refactoring kosmetik.

## 6. Dependensi dan urutan

Tahap 2 dan Tahap 3 sudah mendarat. Tidak ada lagi item Tahap 4 yang terblokir.

| Item Tahap 4 | Dependensi | Status |
|---|---|---|
| A-1 verifikasi `RESUME_TIMEOUT` | Jalur resume Tahap 3 | Siap. Konstanta sudah ada, test belum. |
| A-2 race approval | Tidak ada | Siap. |
| A-3 test ACK vs fsync | Tidak ada | Siap. |
| B-1 thread safety storage | Tidak ada | Siap. Menyentuh `app.py` dan `store.py`. |
| B-2 helper atomik | Tidak ada | Siap. Menyentuh `store.py` dan kedua engine. |
| C-1 progress outgoing | `_send_chunks` Tahap 3 (sudah ada) | Siap. |
| C-3 Rejected | Jalur keputusan receiver Tahap 2 (sudah ada) | Siap. Menyentuh `store.py`, `cli.py`, `receiver.py`. |
| C-4 nama peer | Tidak ada | Siap. |
| D-1..D-4 | Sebagian menyentuh test engine | Siap. |

Urutan ACC Q-7: 4D, lalu 4B, lalu 4C, lalu 4A. 4A dijalankan sekarang karena Tahap 3 sudah selesai, termasuk verifikasi `RESUME_TIMEOUT`.

## 7. Modul dan file terdampak

| File | Perubahan | Sub-tahap |
|---|---|---|
| `src/app.py` | `APPROVAL_TIMEOUT`, reset `_last_error`, progress outgoing, `self._storage` baca per panggilan, nama peer | 4A, 4B, 4C |
| `src/transfer/sender.py` | `on_session_started`, `receiver_device_name`, pemakaian helper atomik, test timeout | 4A, 4B, 4C |
| `src/transfer/receiver.py` | `APPROVAL_TIMEOUT`, nama peer via resolver, simpan `Rejected` beserta file `Pending`, pemakaian helper atomik, logika `_interrupt` | 4A, 4B, 4C |
| `src/storage/store.py` | helper `create_transfer_with_files`, dukungan sesi `Rejected`, query history untuk baris tingkat sesi | 4B, 4C |
| `src/storage/models.py` | bila helper atomik butuh signature baru | 4B |
| `src/cli.py` | render baris history sesi `Rejected` dan tampilan nama peer | 4C |
| `docs/storage-contract.md` | helper atomik, aturan sesi `Rejected`, bentuk baris history, catatan thread | 4B, 4C |
| `tests/test_app.py` | progress, reset error, race approval, thread | 4A, 4B, 4C |
| `tests/test_sender.py` | timeout, nama peer, callback awal, atomisitas | 4A, 4B, 4C |
| `tests/test_receiver.py` | timeout, Rejected, nama peer, `RESUME_TIMEOUT`, ResourceWarning | 4A, 4C, 4D |
| `tests/test_storage.py` | atomik sesi dan file, thread, history sesi `Rejected` | 4B, 4C |
| `tests/test_application_integration.py` | progress dan riwayat end-to-end | 4C |
| `tests/test_part_file.py` | penutupan writer | 4D |
| `-project-progress.md` | centang hardening saat build | build |

`docs/PROTOCOL_CONTRACT.md` tidak berubah karena ACC Q-5 menolak perubahan protokol. `docs/struktur-file.md` tidak berubah karena tidak ada modul `src/` baru.

## 8. Urutan implementasi sub-tahap

### 4D Test reliability (selesai)

1. Baseline suite: 309 test lulus. Dengan `-W error::ResourceWarning`, dua warning muncul di finalisasi.
2. Tutup handle asli sebelum `writer._handle` diganti mock di `tests/test_part_file.py:327` dan `tests/test_part_file.py:340`.
3. Hasil: 309 test lulus dengan dan tanpa `-W error::ResourceWarning`, tanpa output ResourceWarning. Kandidat lama di test receiver dan test app tidak menghasilkan warning dan tidak diubah.
4. `SendResult.completed_file_ids` dipertahankan karena dipakai lima assertion di `tests/test_sender.py`.

### 4B Storage dan thread safety (selesai)

1. Tambah helper atomik `create_transfer_with_files(record, files)` di `store.py` dalam satu transaksi `BEGIN IMMEDIATE`.
2. Ganti pemakaian `self._storage` di `_request_decision`, `get_transfer_status`, `get_transfer_history`, dan `get_resumable_sessions` menjadi koneksi singkat per panggilan.
3. Pakai helper atomik di `Sender._create_session` dan `Receiver._create_session`/`_persist`.
4. Perbarui `docs/storage-contract.md`.

### 4C Status, metadata, dan riwayat (selesai)

1. Reset `_last_error` di awal `send_files` dan `_on_offer`.
2. Tambah `on_session_started` di `Sender.send`; Application mengisi `_active_transfer_id` saat sesi dibuat.
3. Teruskan nama peer: `send_files` mengambil `device_name` dari peer, `Sender.send` menerima `receiver_device_name`, `Receiver` menerima resolver nama.
4. Simpan sesi `Rejected` beserta file `Pending` saat penolakan.
5. Tambah cabang query history untuk sesi `Rejected` sebagai baris tingkat sesi, dan render di CLI.
6. Tambah test progress, history, dan nama peer.
7. Hasil: 324 test lulus dengan `-W error::ResourceWarning`. Test baru: `test_transfer_id_available_at_start`, `test_outgoing_progress_visible_during_send`, `test_new_session_clears_last_error`, `test_incoming_rejected_recorded`, `test_history_shows_rejected_session_row`, `test_receiver_device_name_is_persisted`, `test_receiver_device_name_falls_back_to_id`, `test_on_session_started_receives_transfer_id`, `test_peer_name_resolver_used`, `test_peer_name_resolver_error_falls_back_to_id`.

### 4A Timeout dan connection error (selesai)

1. `APPROVAL_TIMEOUT` receiver turun dari 20 ke 15 detik. `OFFER_TIMEOUT` tetap 20. Test: `test_approval_timeout_below_offer_timeout`, `test_offer_timeout_after_slow_approval_sends_reject` (approval lewat `APPROVAL_TIMEOUT` tapi di bawah `OFFER_TIMEOUT`, sender menerima `REJECT`).
2. Tambah test eksplisit timeout di `tests/test_sender.py`: `test_offer_timeout_marks_interrupted`, `test_connect_timeout_marks_session_failed`, `test_ack_timeout_marks_interrupted`, `test_resume_timeout_marks_interrupted`. Test connection drop di `tests/test_receiver.py` (`test_connection_drop_preserves_part`) diperluas dengan assertion checkpoint sama dengan isi `.part`.
3. Test ACK timeout memakai peer yang menunda ACK melewati `ACK_TIMEOUT`, mewakili fsync plus commit checkpoint yang lambat. Tidak ada test duplikat terpisah.
4. `RESUME_TIMEOUT=20` di `protocol.py:8` diverifikasi: test mem-patch `src.transfer.sender.RESUME_TIMEOUT`, memastikan timeout menandai `Interrupted` dan checkpoint tetap. Tidak ada konstanta baru.
5. Transisi state yang kurang untuk kegagalan sebelum transfer: `AwaitingApproval + Interrupt -> Interrupted`, `AwaitingApproval + FileFailed -> Failed`, `Pending + Interrupt -> Interrupted`.

## 9. Unit test dan integration test

### 4A

- `test_offer_timeout_marks_interrupted`: server tidak mengirim balasan, sender timeout, file dan sesi `Interrupted`, `.part` tidak ada karena belum menulis.
- `test_ack_timeout_marks_interrupted`: peer menunda ACK melewati `ACK_TIMEOUT` (mewakili fsync plus commit checkpoint yang lambat), sender `Interrupted`.
- `test_ack_timeout_both_peers_end_interrupted`: sender dan `Receiver` nyata lewat loopback; checkpoint penerima lambat melewati `ACK_TIMEOUT`, sender menutup koneksi, sesi dan file kedua peer `Interrupted`, `.part` dan checkpoint penerima utuh.
- `test_connect_timeout_marks_session_failed`: koneksi gagal, sesi `Failed`, tidak ada file aktif.
- `test_connection_drop_preserves_part`: koneksi putus saat chunk, `.part` dan checkpoint utuh, state `Interrupted`.
- `test_resume_timeout_marks_interrupted`: sender memakai `settimeout(RESUME_TIMEOUT)`, timeout dari state sesi `Paused` dan file `Transferring` menandai `Interrupted`, checkpoint dan `.part` dipertahankan.
- `test_approval_timeout_below_offer_timeout`: `APPROVAL_TIMEOUT` penerima di bawah `OFFER_TIMEOUT`.
- `test_offer_timeout_after_slow_approval_sends_reject`: approval lewat `APPROVAL_TIMEOUT` tapi di bawah `OFFER_TIMEOUT`, sender menerima `REJECT`.

### 4B

- `test_create_transfer_with_files_is_atomic`: kegagalan saat insert file me-rollback sesi.
- `test_get_transfer_status_from_other_thread`: panggilan dari thread lain tidak melempar `ProgrammingError`.
- `test_get_transfer_history_from_other_thread`: sama untuk history.
- `test_get_resumable_sessions_from_other_thread`: sama untuk daftar resumable.
- `test_concurrent_workers_use_separate_connections`: sender, receiver, poller menulis tanpa `ProgrammingError`.
- `test_storage_transaction_failure_maps_error`: `OperationalError locked` menjadi `StorageTransactionError`.

### 4C

- `test_outgoing_progress_visible_during_send`: saat transfer berjalan, `get_transfer_status` mengembalikan `transfer_id` dan offset bertambah.
- `test_transfer_id_available_at_start`: `_active_transfer_id` terisi sebelum `send` selesai.
- `test_incoming_rejected_recorded`: penolakan menyimpan sesi `Rejected` dan file `Pending`.
- `test_history_shows_rejected_session_row`: riwayat memuat satu baris tingkat sesi `Rejected`, bukan baris file terminal.
- `test_history_uses_peer_name`: history menampilkan nama peer, bukan UUID.
- `test_new_session_clears_last_error`: error sesi lama tidak terbawa.
- `test_history_lists_terminal_file_states`: `Completed`, `Failed`, `Cancelled`, `Skipped` tetap tampil.

### 4D

- Suite dijalankan dengan `-W error::ResourceWarning` dan lulus tanpa warning.
- Semua socket dan writer ditutup lewat `addCleanup` atau context manager.
- Test lama tetap lulus.

## 10. Acceptance criteria

1. Semua timeout (`OFFER`, `ACK`, `RESUME`, `TCP_CONNECT`) punya perilaku state yang konsisten: `Interrupted` untuk kondisi yang dapat dipulihkan, `Failed` untuk kegagalan permanen.
2. Kegagalan koneksi tidak menghapus `.part` atau metadata resume yang valid.
3. Tidak ada dua peer yang berakhir di state bertentangan setelah timeout: keduanya `Interrupted` atau salah satu `Failed` dengan alasan yang sama. Dibuktikan oleh `test_ack_timeout_both_peers_end_interrupted`.
4. Storage aman dipakai sesuai pola threading aplikasi, tanpa `ProgrammingError`.
5. Sesi dan file dibuat secara atomik; tidak ada sesi tanpa file setelah crash.
6. State database dan kondisi `.part` konsisten pada state `Completed`, `Failed`, `Interrupted`, `Cancelled`, `Skipped`.
7. Progress outgoing dan `transfer_id` tersedia selama transfer berlangsung.
8. Sesi `Rejected` penerima tercatat beserta file `Pending`-nya, dan riwayat menampilkannya sebagai baris tingkat sesi.
9. Riwayat menampilkan nama peer.
10. `_last_error` tidak membawa error lama ke sesi baru.
11. Test suite mencakup jalur normal, error, dan recovery yang relevan, dan lulus dengan `-W error::ResourceWarning`.
12. Tidak ada regresi pada fitur transfer yang sudah selesai.
13. Tidak ada `git add`, `git commit`, atau `git push`.

## 11. Risiko regresi dan mitigasi

- Perubahan `Sender.send` dan `Receiver` menyentuh jalur utama. Mitigasi: tambah parameter opsional dengan default lama, jalankan suite penuh setiap langkah.
- Menurunkan `APPROVAL_TIMEOUT` mengubah pengalaman user. Mitigasi: 15 detik masih di atas waktu baca penawaran normal, dan tetap di bawah `OFFER_TIMEOUT`.
- Helper atomik mengubah cara sesi dibuat. Mitigasi: pertahankan API lama, tambah helper baru, migrasikan pemanggil satu per satu.
- Koneksi singkat per panggilan status menambah overhead kecil. Mitigasi: status dipanggil manual, bukan pada loop chunk; poller tetap memakai koneksinya sendiri.
- Menyimpan sesi `Rejected` menambah record dan mengubah bentuk query history. Mitigasi: `cleanup_transfer_metadata` mode `rejected_session` sudah tersedia (`store.py:1148-1175`), dan cabang history baru diuji dengan `test_history_shows_rejected_session_row`.
- Perubahan pada `sender.py`, `receiver.py`, `app.py`, `store.py`, dan `cli.py` berisiko bentrok dengan sesi paralel. Mitigasi: kerjakan berurutan 4D, 4B, 4C, 4A dan koordinasikan per file.

## 12. Keputusan yang sudah di-ACC (2026-12-13)

- Q-1: receiver `APPROVAL_TIMEOUT` 20 -> 15 detik, `OFFER_TIMEOUT` stays 20.
- Q-2: ACK stays after fsync and checkpoint commit.
- Q-3: record Rejected session plus its files as `Pending`, AND history must show a Rejected session as a **session-level row**, not as a terminal file row.
- Q-4: use callback `on_session_started(transfer_id)`.
- Q-5: peer name from Discovery, no protocol change.
- Q-6: new helper `create_transfer_with_files`.
- Q-7: order 4D -> 4B -> 4C -> 4A. 4A runs now that Tahap 3 has landed, including `RESUME_TIMEOUT` verification (the constant already exists in `protocol.py:8`; the task is to assert/document its behavior, not add it).
