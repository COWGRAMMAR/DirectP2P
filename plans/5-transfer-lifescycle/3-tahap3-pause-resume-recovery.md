---
status: complete
phase: 3
updated: 2026-12-13
---

# Tahap 3 - Pause, Resume, dan Recovery Lintas Restart

Status: Selesai diimplementasikan dan diverifikasi pada 2026-12-13. Suite penuh lulus 309 test, 0 failure, 0 error. Hanya dokumen yang diperbarui; tidak ada git add, commit, atau push.

Acuan: `docs/DirectP2P-MVP-v4.md` bagian 8.9, 9.5, 11; `docs/PROTOCOL_CONTRACT.md`; `docs/storage-contract.md`; `docs/struktur-file.md`; `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md`; `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md`; `-handoff-ai.md`.

## 1. Tujuan, scope, dan status keputusan

Tahap 3 menghubungkan pesan kontrol yang sudah didefinisikan di protokol dengan mesin transfer, storage, dan Application Layer. Hasilnya: transfer bisa dijeda dan dilanjutkan dalam satu sesi aktif, dan bisa dilanjutkan setelah proses atau koneksi terputus. Receiver memegang offset sebagai sumber kebenaran, sesuai `docs/DirectP2P-MVP-v4.md:644-658`.

Keputusan D-1 sampai D-7 dan Q-1 sampai Q-7 sudah disetujui user pada 2026-12-12. Bagian 4 mencatatnya sebagai acuan implementasi yang sudah disetujui.

Dalam scope:

- 3A: PAUSE dan PAUSE_ACK saat transfer berjalan, lalu RESUME, RESUME_ACCEPT, dan RESUME_REJECT dalam sesi yang masih aktif.
- 3B: resume lintas restart dengan identitas sesi dan file yang stabil, validasi sumber, dan perlakuan file `Completed`.
- 3C: API Application untuk daftar sesi yang bisa dilanjutkan, satu entry point resume, dan rekonsiliasi state saat startup.

Di luar scope:

- UI, popup, dan perubahan Discovery. `src/cli.py` hanya memanggil Application API seperti saat ini.
- Perubahan format pesan, field wajib, atau schema database. Semua field yang dipakai sudah ada di `docs/PROTOCOL_CONTRACT.md:24-28` dan `src/network/protocol.py:27-52`.
- File baru. Semua perubahan memakai modul yang sudah ada. `docs/struktur-file.md` hanya diubah bila file `src/` atau `tests/` baru terpaksa dibuat.
- Retry dan Skip untuk file gagal dalam satu sesi. Itu jalur Tahap 2 di `plans/5#-transfer-lifescycle/2#-tahap2-transfer-lifecycle-controls.md`. Handler RESUME Tahap 2 dipakai ulang untuk jalur Paused dan Interrupted, bukan diduplikasi.
- Cancel Session end-to-end. Narasinya ada di `-handoff-ai.md:168-181`.

## 2. Hasil audit implementasi saat ini

### Dokumen dan plan

| Lokasi | Temuan |
|---|---|
| `docs/struktur-file.md:1-3` | File ini dinyatakan sebagai sumber kebenaran struktur repo dan wajib diperbarui pada perubahan yang sama. |
| `docs/struktur-file.md:5-21` | Daftar Root belum mencantumkan `.github/`, `-project-progress.md`, dan `-task-for-ai.md`. |
| `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md:3` | Menyatakan Tahap 0 selesai dengan 229 test. Klaim ini tidak diverifikasi di audit ini. |
| `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md:23-31`, `:113`, `:125` | Keputusan D-1 sampai D-4 masih perlu ACC. |
| `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md:123` | Pause, Resume, Retry, Skip, dan Cancel end-to-end dinyatakan di luar scope Tahap 0. |
| `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md:3` | Menyatakan Tahap 1 selesai dengan 243 test. Klaim ini tidak diverifikasi di audit ini. |
| `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md:204-212` | Keputusan Q-1 sampai Q-4 masih perlu ACC. |
| `docs/storage-contract.md:222-223`, `:231`, `:248` | Aturan transisi Storage sudah masuk dokumen kontrak sesuai Tahap 1. |
| `-handoff-ai.md:168-181` | Narasi "Tahap 2: Cancel Session end-to-end", spec 8.8. Tahap 2 sudah selesai dan diverifikasi ulang 2026-12-12 menurut `plans/5#-transfer-lifescycle/2#-tahap2-transfer-lifecycle-controls.md:3`. `-project-progress.md:195-206` menandai Retry, Skip, dan Cancel sudah `[x]`; `:180-194` Resume/Recovery masih unchecked; `:210-214` RESUME_TIMEOUT masih `[ ]`; `:310-316` integration test pause, resume, dan restart masih unchecked. |
| `docs/DirectP2P-MVP-v4.md:882-895` | Mendefinisikan PAUSE, PAUSE_ACK, RESUME, RESUME_ACCEPT, dan RESUME_REJECT. |
| `docs/PROTOCOL_CONTRACT.md:24-28` | Field wajib: PAUSE(transfer_id); PAUSE_ACK(transfer_id, file_id, offset); RESUME(sender_device_id, receiver_device_id, transfer_id, file_id, receiver_offset, expected_sha256); RESUME_ACCEPT(transfer_id, file_id, offset); RESUME_REJECT(transfer_id, file_id, reason). |
| `docs/PROTOCOL_CONTRACT.md:37` | Reason RESUME_REJECT: SOURCE_MISSING, SOURCE_CHANGED, SESSION_MISMATCH. |
| `docs/DirectP2P-MVP-v4.md:729` | RESUME_TIMEOUT = 20 detik di spesifikasi. Di kode ada dua definisi lokal: `src/transfer/sender.py:37` (dipakai `:405`) dan `src/transfer/receiver.py:29` (dipakai `:578`). `src/network/protocol.py` tidak memilikinya. |
| `docs/DirectP2P-MVP-v4.md:500-503`, `:655-656`, `:1008-1012` | Peer offline atau timeout menghasilkan `Interrupted`; `.part` dan metadata dipertahankan. |
| `docs/DirectP2P-MVP-v4.md:604-609` | `PartiallyCompleted` bukan state. |
| `docs/storage-contract.md:3`, `:18` | Teks "Belum ada implementasi Storage" dan "device_id belum persisten" sudah usang terhadap kode. |
| `docs/storage-contract.md:306-316` | Aturan `.part`: offset sama lanjut, lebih besar dipotong ke checkpoint, lebih kecil jangan resume dan tandai gagal. |
| `docs/storage-contract.md:216`, `:345-362` | `get_resumable_sessions` tersedia; metadata sesi `Interrupted` dan resumable tidak boleh dihapus oleh cleanup. |
| `docs/storage-contract.md:434-446` | D1 sampai D9 masih menunggu persetujuan, bertentangan dengan `-task-for-ai.md:5`. |
| `-task-for-ai.md:5` | Item verifikasi final Storage Contract masih bercentang kosong `[ ]`. |

Saat audit awal, glob `**/*tahap2*` mengembalikan 0 file plan. `plans/5#-transfer-lifescycle/2#-tahap2-transfer-lifecycle-controls.md:3` sekarang menyatakan Tahap 2 selesai diimplementasikan dan diverifikasi ulang 2026-12-12, dengan klaim 283 test. Angka 283 cocok dengan hitungan statis 283 metode `def test_`, bukan hasil eksekusi yang diverifikasi di sesi ini. File `aturan-membuat-prompt-ai.txt` tidak ditemukan di repo; user menyetujui lanjut tanpa file itu.

### Protokol dan engine

| Lokasi | Temuan |
|---|---|
| `src/network/protocol.py:9-25` | `MESSAGE_TYPES` memuat PAUSE, PAUSE_ACK, RESUME, RESUME_ACCEPT, RESUME_REJECT, dan CANCEL. |
| `src/network/protocol.py:27-48`, `:50-52` | `REQUIRED_FIELDS`, `UUID_FIELDS`, `OFFSET_FIELDS`, dan `REJECT_REASONS` sudah mencakup field pesan kontrol. |
| `src/network/protocol.py:90-123`, `:136-160` | `validate`, `send_message`, dan `recv_message` sudah ada. |
| `src/network/listener.py:63-78` | Listener hanya menerima OFFER. Belum ada dispatch pesan kontrol. PAUSE dan PAUSE_ACK tidak masuk lewat listener karena dikirim pada koneksi aktif; RESUME reconnect masuk lewat jalur offer connection. |
| `src/transfer/receiver.py:545-633` | `_retry_file` mengirim RESUME di `:565-577` dan memproses RESUME_ACCEPT/REJECT di `:583-588`. Ini jalur Retry dari `FileState.Failed` lewat `FileEvent.Retry`, bukan jalur Paused atau Interrupted. Selain itu receiver memproses CANCEL (`:869-877`, dipanggil `:855`, `:491`, `:501`), SKIP (`:513-534`), dan FILE_FAILED (`:879-889`). PAUSE dan PAUSE_ACK belum diproses. |
| `src/transfer/sender.py:382-435` | `_await_file_decision` memproses RESUME, memanggil `validate_source` di `:385`, mengirim RESUME_ACCEPT/REJECT di `:392-415`, lalu lanjut `_send_chunks` di `:435`. Jalur ini dipakai Retry dari `FileState.Failed`, bukan Paused atau Interrupted. Sender juga memproses CANCEL (`:229-233`, `:328-332`, `:367-371`, `:441-445`), SKIP (`:354-357`, `:379-381`), dan FILE_FAILED (`:352-353`). PAUSE dan PAUSE_ACK belum diproses. |
| `src/transfer/sender.py:32-35`, `src/network/listener.py:12`, `src/app.py:49` | Timeout aktual: TCP_CONNECT, OFFER, ACK, dan COMPLETE = 20 detik; CLIENT_TIMEOUT = 20; APPROVAL_TIMEOUT = 20. `RESUME_TIMEOUT = 20` ada dua definisi lokal: `src/transfer/sender.py:37` (dipakai `:405`) dan `src/transfer/receiver.py:29` (dipakai `:578`). `src/network/protocol.py` tidak memilikinya. |
| `src/transfer/state.py:8-29`, `:31-59`, `:61-74` | Enum `SessionState` dan `FileState`, event, dan guard sudah ada. |
| `src/transfer/state.py:77-116`, `:119-153`, `:168-196` | Transisi sesi, transisi file, dan helper pembaca guard sudah ada. |
| `src/transfer/state.py` | Transferring ke Paused lewat Pause tanpa guard (`:87`); Paused ke Transferring lewat Resume dengan `resume_negotiated` (`:98-111`); Interrupted ke Transferring lewat Resume dengan `peer_available` dan `resume_negotiated` untuk sesi serta `source_valid` dan `offset_agreed` untuk file (`:134-145`); Interrupted ke Interrupted lewat ResumeUnavailable tanpa guard (`:108-111`); Failed ke Transferring lewat Retry dengan `source_valid`, `checkpoint_valid`, `resume_negotiated`, dan offset 0 atau `sha256_mismatch` False (`:65-74`, `:150`). Guard Pause file: `chunk_finished` dan `pause_confirmed` (`:126-129`). |
| `src/transfer/state.py` | Edge Retry dipanggil runtime oleh jalur RESUME Tahap 2 (`sender.py:360-438`, `receiver.py:545-633`). Edge Pause, Resume, dan ResumeUnavailable belum dipanggil runtime. Yang dipanggil runtime: Start, AllBytesReceived, VerifySuccess, FileError, Interrupt, FileFailed, QueueComplete, Accept, Reject, Retry. |
| `src/transfer/sender.py:134`, `:87`, `:189-225` | `transfer_id` dibuat dengan `uuid4()` di `:134`, `file_id` di `:87`. `_create_session` di `:189-225` selalu INSERT baru. Belum ada opsi reuse ID saat resume. |
| `src/transfer/sender.py:189-225`, `:156-163` | Sesi dan file dibuat di setiap pengiriman. Loop antrean di `:156-163` belum melewati `Completed` secara eksplisit. |
| `src/transfer/sender.py:293-296` | Checkpoint akhir ditulis ke ukuran file oleh sender. |
| `src/transfer/sender.py:440-445` | `_require_ack` mencocokkan `transfer_id`, `file_id`, dan offset, dan menerima CANCEL di `:441-445`. |
| `src/transfer/sender.py:308-319`, `:373-388` | `_mark_interrupted` menulis state `Interrupted`. |
| `src/transfer/sender.py:349-351`, `:243-245` | `_mark_session_failed` memakai `FileFailed` dari `AwaitingApproval` dan `_mark_file_failed` dari `Pending`, sehingga edge tidak ada dan state bisa stuck. |
| `src/transfer/receiver.py:252-295`, `:237`, `:312-326` | `_parse_offer` melakukan dedup `file_id` hanya dalam satu OFFER; receiver selalu memanggil `_create_session` di `:237` dan `create_transfer_session` di `:312-326`. |
| `src/transfer/receiver.py:238-240` | Duplikat `transfer_id` ditolak lewat `StorageConstraintError`, lalu REJECT dengan `RECEIVER_ERROR`. |
| `src/transfer/receiver.py:361-444`, `:381-428` | `_receive_one` dan loop chunk menulis `.part` dan checkpoint. |
| `src/transfer/receiver.py:415-417`, `:419-420` | Chunk lama atau duplikat di-ACK tanpa ditulis; gap atau overlap memicu `ProtocolViolation`. |
| `src/transfer/receiver.py:441`, `:446-513` | Writer ditutup, lalu verifikasi dan finalisasi. |
| `src/transfer/receiver.py:487`, `:499-510` | `os.replace` berjalan sebelum `mark_file_completed`, sehingga ada jendela file final tanpa record `Completed`. |
| `src/transfer/receiver.py:455-457` | Ketidaksesuaian stat memicu interrupt. |
| `src/transfer/part_file.py:39-73` | `open` membaca checkpoint dari `get_latest_checkpoint`; offset lebih besar dari ukuran atau negatif memicu `PartFileRecoveryError`; file lebih kecil dari offset menolak resume; file lebih besar dipotong lalu flush dan fsync. |
| `src/transfer/part_file.py:79-126` | `write_chunk` menulis, flush, fsync, lalu `update_file_checkpoint` dengan CAS `expected_previous_offset_bytes`; offset internal maju setelah itu. |
| `src/transfer/part_file.py:128-137` | `close` dan context manager sudah ada. |
| `src/storage/store.py:38-108`, `:51-55`, `:74-79` | Schema `transfers` dan `transfer_files` dengan CHECK state. |
| `src/storage/store.py:635-662` | `get_resumable_sessions`: sesi Paused, Interrupted, atau Failed beserta file aktif; `local_device_id` opsional. Filter hanya berdasarkan state, tidak memeriksa keberadaan `.part`. Belum dipanggil dari `src/transfer/` maupun `src/app.py`. |
| `src/storage/store.py:791-856`, `:858-873` | `update_file_checkpoint` dengan CAS, monotonic, dan penolakan offset lebih besar dari ukuran; `get_latest_checkpoint`. |
| `src/storage/store.py:945-982` | `reset_file_for_retry` hanya dari `Failed`. |
| `src/storage/store.py:984-1018`, `:1123-1180` | `discard_file_partial(file_id, *, updated_at_ns)` ada sejak Tahap 2, schema tidak berubah. `cleanup` memakai mode `rejected_session`, `cancelled_session`, `retire_unresumable`; mode terakhir menolak sesi Paused, Interrupted, Transferring, dan AwaitingApproval di `:1158-1171`. |
| `src/storage/store.py:30-36`, `:351-361` | Pragma WAL, FULL, busy_timeout, dan mapping error. |
| `src/storage/models.py:6-70` | Dataclass record storage. |
| `src/app.py:92-146`, `:222`, `:626` | `start()` di `:92-146` masih tanpa rekonsiliasi; `get_devices()` di `:222`; `_summarize()` di `:626`. Storage dibuka per thread atau konteks; WAL dan busy_timeout menangani konkurensi. |
| `src/app.py:472-489`, `:491-495`, `:497-514`; `src/cli.py:169-178` | `cancel_transfer` di `:472-489`, `retry_file` dan `skip_file` di `:491-495`, `_request_decision` di `:497-514`. CLI memuat perintah cancel, retry, skip di `src/cli.py:169-178`. Tidak ada API pause, resume, recovery, atau `get_resumable_sessions`. |
| `src/cli.py` | Hanya memanggil Application API. |
| `src/file_integrity.py:92-146` | `validate_source`, `source_fingerprint`, `sha256_file`, dan `read_chunk` sudah ada. |

### Test

| Lokasi | Temuan |
|---|---|
| `tests/` | Tidak ada test PAUSE positif, PAUSE_ACK, RESUME_TIMEOUT, SESSION_MISMATCH, stabilitas ID lintas restart, restart lalu resume, `.part` besar atau kecil lewat receiver, atau file `Completed` tidak dikirim ulang saat resume. Jalur Retry lewat RESUME sudah diuji di `tests/test_sender.py:650`, `:692`, `:727`, `tests/test_receiver.py:945`, `:966`, `:998`, dan `tests/test_application_integration.py:681`, `:701`. |
| `tests/test_state.py:114`, `:127-135`, `:152`, `:157-162`, `:212-240`, `:305-327` | Transisi dan guard Pause dan Resume diuji secara murni. |
| `tests/test_state.py:247-303` | Retry dan `sha256_mismatch` diuji secara murni. |
| `tests/test_protocol.py:116-125` | Hanya menguji reason `RESUME_REJECT` yang invalid. |
| `tests/test_part_file.py:158`, `:171`, `:165`, `:215` | `RecoveryTests`: file lebih besar dipotong ke checkpoint, file lebih kecil ditolak, fsync, dan recovery tidak mengubah checkpoint. |
| `tests/test_part_file.py:443-459` | Tulisan ke DB nyata, tetapi writer belum dibuka ulang dari DB nyata setelah restart. |
| `tests/test_storage.py:229-298`, `:599`, `:584-596` | Checkpoint CAS, query `get_resumable_sessions` di `:599`, dan `device_id` persisten. |
| `tests/test_sender.py:284-306`, `:419-437` | PAUSE dikunci sebagai pelanggaran protokol (assert di `:298` dan `:433`). Nomor lama `:215-237` dan `:350-368` sudah usang. Test ini diubah saat handler PAUSE ditambahkan. |
| `tests/test_sender.py:108`, `:124`, `:185`, `:207`, `:219`, `:225`, `:817-866` | Helper `send_resume`, `ScriptedPeer`, `run_send`, `force_checkpoint`, `last_transfer_id`, `assert_interrupted`; integrasi loopback nyata di `:817-866`. Retry resume dari offset (`:650`), sumber berubah (`:692`), sumber hilang (`:727`). |
| `tests/test_receiver.py:945`, `:966`, `:998`, `:185`, `:198`, `:247`, `:1032-1077` | Test RESUME-related; helper `resume_accept_frame`, `resume_reject_frame`, `control`, `socketpair`. Penolakan duplikat `transfer_id` dan `file_id`; `transfer_id` yang sudah ada tidak di-flip. |
| `tests/test_receiver.py:392-420`, `:581-594`, `:609-624` | Sisa `.part` sudah diuji. |
| `tests/test_receiver.py:700-709` | Name-conflict skip, bukan `FileState.Skipped`. |
| `tests/test_application_integration.py:86`, `:218`, `:244`, `:250`, `:264`, `:275`, `:312-323`, `:681`, `:701`, `:720`, `:729`, `:625`, `:646`, `:664`, `:738` | Helper `make_node`, `begin_transfer`, `wait_session_state`, `wait_file_state`, `corrupt_first_verification`, `run_skip_flow`; `device_id` persisten di `:312-323`. Retry setelah SHA mismatch (`:681`), retry sumber berubah (`:701`), skip (`:720`, `:729`), cancel (`:625`, `:646`, `:664`, `:738`). Semua Storage memakai file DB di tempdir, tidak ada `:memory:`. |
| `tests/` | Pola: `unittest.TestCase`, nama `test_<aksi>_<hasil>`, `subTest`, `addCleanup`, double Fake, Scripted, Recording, Failing, dan asserted wire ditambah DB ditambah filesystem. |

## 3. Gap antara implementasi dan kebutuhan

1. PAUSE dan PAUSE_ACK belum ada pengirim maupun penerima di engine. Definisi pesan hanya ada di `src/network/protocol.py:16-17` dan `:35-36`; `src/network/listener.py:63-78` masih hanya menerima OFFER. PAUSE akan mengikuti pola CANCEL, bukan pola ACK biasa, karena CANCEL menggantikan ACK di `src/transfer/receiver.py:853-867` dan diterima di `src/transfer/sender.py:440-445`.
2. Guard Pause dan Resume sudah murni dan teruji, tetapi belum dipanggil runtime (`src/transfer/state.py:87`, `:98-111`, `:126-129`, `:134-145`). Kondisi `chunk_finished`, `pause_confirmed`, `resume_negotiated`, `peer_available`, `source_valid`, dan `offset_agreed` belum diisi dari hasil jaringan atau storage.
3. `RESUME_TIMEOUT` memiliki dua definisi lokal, `src/transfer/sender.py:37` (dipakai `:405`) dan `src/transfer/receiver.py:29` (dipakai `:578`). `src/network/protocol.py` tidak memilikinya. Keputusan Q-2 menetapkan satu definisi di protocol.py yang diimpor kedua engine.
4. Identitas berubah di setiap pengiriman: `transfer_id` di `src/transfer/sender.py:134`, `file_id` di `:87`, dan `_create_session` di `:189-225` selalu INSERT baru. Receiver menolak duplikat `transfer_id` di `src/transfer/receiver.py:238-240`. Resume lintas restart belum bisa mencocokkan sesi lama.
5. Receiver belum mencocokkan sesi lama saat reconnect. `src/transfer/receiver.py:237` selalu `_create_session`, `:312-326` memanggil `create_transfer_session`, dedup `file_id` hanya dalam satu OFFER di `:252-295`, dan duplikat ditolak di `:238-240`. `get_resumable_sessions` (`src/storage/store.py:635`) belum dipanggil dari `src/transfer/` maupun `src/app.py`.
6. Application belum mengekspos `get_resumable_sessions` dan satu entry point resume. `src/app.py:472-514` hanya memuat kontrol Retry, Skip, dan Cancel; `src/cli.py:169-178` hanya memanggil kontrol itu.
7. `src/app.py:92-146` menjalankan `start()` tanpa rekonsiliasi. Sesi `Transferring` dari proses sebelumnya tidak berubah menjadi `Interrupted`, padahal spesifikasi menuntut `.part` dan metadata dipertahankan (`docs/DirectP2P-MVP-v4.md:500-503`, `:655-656`, `:1008-1012`).
8. File `Completed` belum dilewati secara eksplisit di loop antrean `src/transfer/sender.py:156-163` dan `src/transfer/receiver.py:360-368`, juga tidak di jalur resume `src/transfer/sender.py:425-429` dan `src/transfer/receiver.py:560-562`. Pengecekan eksplisit baru ada di jalur CANCEL, `src/transfer/sender.py:517` dan `src/transfer/receiver.py:784`.
9. Test lama masih mengunci PAUSE sebagai pelanggaran di `tests/test_sender.py:284-306` (assert `:298`) dan `:419-437` (assert `:433`). Keduanya dimigrasi saat handler PAUSE ditambahkan.
10. `docs/storage-contract.md:3` masih menyatakan Storage belum diimplementasikan dan `:18` menyatakan `device_id` belum persisten. Keduanya bertentangan dengan kode.
11. Jendela finalisasi `os.replace` sebelum commit DB (`src/transfer/receiver.py:487`, `:499-510`) dan jalur error yang bisa stuck (`src/transfer/sender.py:349-351`, `:243-245`) belum ditutup.

## 4. Keputusan desain yang sudah disetujui

### D-1: PAUSE menggunakan PAUSE_ACK sebagai konfirmasi chunk terakhir yang sudah committed

Receiver mengirim PAUSE menggantikan ACK untuk chunk terakhir saat sesi aktif. Sender menerima PAUSE saat menunggu ACK, berhenti sebelum mengirim CHUNK berikutnya, dan membalas dengan PAUSE_ACK berisi `transfer_id`, `file_id`, dan offset checkpoint terakhir. Sender memakai offset pada PAUSE_ACK sebagai ACK untuk chunk itu.

Receiver membandingkan offset PAUSE_ACK dengan `writer.offset` dan `get_latest_checkpoint` (`src/storage/store.py:858-873`). Sama berarti transisi ke `Paused` lewat guard `chunk_finished` dan `pause_confirmed`. Beda atau timeout 20 detik berarti `Interrupted` tanpa mengubah checkpoint.

Alasan: Receiver adalah sumber kebenaran offset (`docs/DirectP2P-MVP-v4.md:644-658`). PAUSE_ACK menggantikan ACK biasa untuk chunk itu, menghindari race condition antara pause dan chunk berikutnya.

### D-2: RESUME_TIMEOUT didefinisikan sekali di src/network/protocol.py

Konstanta RESUME_TIMEOUT = 20 (detik) ditempatkan di src/network/protocol.py dekat MESSAGE_TYPES dan REQUIRED_FIELDS (baris 9-52). Kedua engine (`src/transfer/sender.py`, `src/transfer/receiver.py`) mengimpor dari sana. Definisi lokal di `src/transfer/sender.py:37` dan `src/transfer/receiver.py:29` dihapus.

Alasan: Single source of truth untuk timeout negosiasi resume. Menghindari drift nilai.

### D-3: Resume menggunakan kembali transfer_id dan file_id dari storage

Sender memakai ulang transfer_id dan file_id yang tersimpan di storage saat resume (baik dalam sesi aktif maupun lintas restart). uuid4() hanya untuk transfer baru. Receiver mencocokkan sesi lama di storage saat reconnect, bukan membuat sesi baru dan menolak duplikat.

Alasan: Identitas stabil diperlukan agar resume lintas restart bisa mencocokkan metadata, checkpoint, dan file .part yang benar.

### D-4: Receiver menjadi pihak yang memulai resume

Resume (baik dalam sesi aktif maupun saat reconnect) selalu diinisiasi oleh receiver dengan mengirim RESUME. Sender hanya merespons dengan RESUME_ACCEPT atau RESUME_REJECT. Receiver menentukan receiver_offset dan expected_sha256 dari storage/checkpoint lokal.

Alasan: sesuai `docs/DirectP2P-MVP-v4.md:644-658`, receiver adalah sumber kebenaran offset. Receiver juga mengetahui kapan file .part dan checkpoint siap untuk dilanjutkan.

### D-5: Application menyediakan get_resumable_sessions() dan satu entry point resume

Application.get_resumable_sessions() mendelegasikan ke Storage.get_resumable_sessions() dengan filter local_device_id. Mengembalikan daftar sesi Paused, Interrupted, atau Failed yang masih punya file aktif non-terminal.

Satu entry point resume `resume_transfer(transfer_id, file_id=None)` menerima `transfer_id` (dan opsional `file_id`), mengubah `peer_device_id` menjadi alamat lewat `get_devices()`, dan memanggil jalur resume engine (3B). CLI hanya memanggil Application API.

### D-6: Rekonsiliasi sesi Transferring tertinggal otomatis saat Application.start()

Di Application.start(), setelah storage siap dan **sebelum** listener aktif: query sesi dengan session_state = 'Transferring' dari proses sebelumnya, ubah menjadi Interrupted lewat update_session_state dan update_file_state dengan now_ns. Checkpoint dan file .part **tidak disentuh**. Pemotongan .part ditentukan oleh PartFileWriter.open saat resume dimulai.

Alasan: `docs/DirectP2P-MVP-v4.md:500-503` dan `:1008-1012` mensyaratkan aplikasi crash atau stop menjadi Interrupted dengan data dipertahankan. Rekonsiliasi hanya mengubah state, bukan data.

### D-7: Perbarui test lama yang bertentangan dengan perilaku baru

Test di tests/test_sender.py:284-306 dan :419-437 (assert PAUSE = pelanggaran protokol) serta test penolakan duplikat ID di tests/test_receiver.py dimigrasi saat handler PAUSE/RESUME ditambahkan. Test baru menguji round-trip PAUSE/PAUSE_ACK/RESUME/RESUME_ACCEPT, identitas stabil, dan reason penolakan.

Alasan: Test harus mencerminkan spesifikasi, bukan implementasi lama yang salah.

### Q-1 sampai Q-7 (sudah disetujui 2026-12-12)

| Q | Pertanyaan | Keputusan |
|---|---|---|
| Q-1 | Apakah PAUSE dikirim receiver menggantikan ACK atau sebagai pesan terpisah? | **Menggantikan ACK** untuk chunk terakhir (D-1). |
| Q-2 | Di mana RESUME_TIMEOUT didefinisikan? | **src/network/protocol.py** sekali (D-2). |
| Q-3 | Apakah transfer_id/file_id dibuat baru saat resume? | **Tidak**, pakai ulang dari storage (D-3). |
| Q-4 | Siapa yang memulai resume? | **Receiver** (D-4). |
| Q-5 | Bentuk API entry point resume? | **Satu method resume_transfer(transfer_id, file_id=None)** di Application yang resolve peer address via get_devices() dan trigger engine. |
| Q-6 | Rekonsiliasi startup otomatis atau manual? | **Otomatis** di Application.start() (D-6). |
| Q-7 | Apakah file Completed dikirim ulang saat resume? | **Tidak**, dilewati eksplisit di loop antrean dan jalur resume (D-3, D-7). |

Handler RESUME Tahap 2 melayani Failed lewat FileEvent.Retry di src/transfer/sender.py:360-438 dan src/transfer/receiver.py:545-633. Tahap 3 menambah jalur Paused dan Interrupted lewat SessionEvent.Resume dan FileEvent.Resume dengan guard di src/transfer/state.py:98-111 dan :134-145. Keduanya memakai satu kerangka RESUME, bukan dua implementasi.

## 5. Daftar modul dan file yang terdampak

| File | Bagian yang disentuh | Sub-tahap |
|---|---|---|
| `src/network/protocol.py` | `RESUME_TIMEOUT` tunggal di dekat `MESSAGE_TYPES` dan `REQUIRED_FIELDS` (`:9-52`) | 3A |
| `src/network/listener.py` | Dispatch pesan kontrol selain OFFER (`:63-78`) | 3A, 3B |
| `src/transfer/receiver.py` | Handler PAUSE, PAUSE_ACK, RESUME; pengirim PAUSE dan RESUME; pencocokan sesi lama (`:237`, `:238-240`, `:252-295`, `:312-326`, `:420-484`) | 3A, 3B |
| `src/transfer/sender.py` | Handler PAUSE dan RESUME; pengirim PAUSE_ACK, RESUME_ACCEPT, RESUME_REJECT; identitas stabil; `_mark_session_failed` (`:87`, `:134`, `:189-225`, `:349-351`, `:360-445`) | 3A, 3B, 3C |
| `src/transfer/state.py` | Tidak diubah. Helper guard `:168-196` dipakai apa adanya | 3A, 3B |
| `src/transfer/part_file.py` | Tidak diubah. `open` dan `write_chunk` `:39-126` dipakai ulang | 3A, 3B, 3C |
| `src/file_integrity.py` | Tidak diubah. `validate_source` `:92-146` dipanggil sender | 3B |
| `src/storage/store.py` | Tidak ada schema baru. Pakai `get_resumable_sessions` `:635-662`, checkpoint `:791-873`, `get_latest_checkpoint` `:858-873`, dan `update_session_state`/`update_file_state` | 3A, 3B, 3C |
| `src/app.py` | `get_resumable_sessions()`, entry point resume, rekonsiliasi di `start()` (`:92-146`, `:472-514`) | 3C |
| `src/cli.py` | Perintah resume opsional bila diperlukan; hanya memanggil Application API | 3C |
| `tests/test_protocol.py` | Test konstanta timeout dan reason yang sudah ada (`:139`) | 3A |
| `tests/test_sender.py` | Ubah ekspektasi PAUSE, tambah PAUSE_ACK, RESUME_ACCEPT, RESUME_REJECT, identitas stabil (`:284-306`, `:419-437`, `:817-866`) | 3A, 3B |
| `tests/test_receiver.py` | Handler PAUSE dan RESUME, pencocokan sesi lama (`:945`, `:966`, `:998`) | 3A, 3B |
| `tests/test_part_file.py` | Buka writer ulang dari DB nyata setelah restart (`:443-459`) | 3B |
| `tests/test_storage.py` | Pakai `get_resumable_sessions` dan checkpoint untuk seed resume (`:599`) | 3B, 3C |
| `tests/test_app.py`, `tests/test_application_integration.py` | API baru dan integrasi restart (`:25`, `:34`, `:312-323`) | 3C |
| `docs/storage-contract.md` | Baris `:3`, `:18`, `:306-316`, `:345-362` agar sesuai kode; D1 sampai D9 `:434-446` menunggu ACC terpisah | 3B, 3C |
| `docs/PROTOCOL_CONTRACT.md` | Tidak ada field baru; catatan pemakaian RESUME_TIMEOUT (Q-2) | 3A |
| `-project-progress.md` | Centang Resume/Recovery `:180-206`, RESUME_TIMEOUT `:210-214`, integration test `:310-316` saat build | 3C |
| `docs/struktur-file.md` | Wajib diubah hanya bila ada file `src/` atau `tests/` baru (`:1-3`, `:5-21`) | 3C |

## 6. Urutan implementasi sub-tahap 3A, 3B, dan 3C

### 3A: Pause dan Resume dalam sesi aktif

3A.1. Pindahkan `RESUME_TIMEOUT = 20` dari `src/transfer/sender.py:37` dan `src/transfer/receiver.py:29` menjadi satu definisi di `src/network/protocol.py` dekat `MESSAGE_TYPES` (`:9-52`), lalu impor di kedua engine. Perubahan test lama masuk task 3A.7.

3A.2. Tambah handler PAUSE di `src/transfer/receiver.py`: setelah chunk ditulis dan checkpoint di-commit, kirim PAUSE menggantikan ACK biasa mengikuti pola CANCEL di `:853-867`, lalu hentikan CHUNK berikutnya sampai RESUME diterima.

3A.3. Tambah handler PAUSE di `src/transfer/sender.py` saat menunggu ACK: hentikan pengiriman CHUNK berikutnya, kirim PAUSE_ACK berisi offset checkpoint yang diterima dari receiver dan cocokkan memakai pola `:440-452`.

3A.4. Di receiver, bandingkan offset PAUSE_ACK dengan `writer.offset` dan `src/storage/store.py:858-873`. Cocok berarti transisi ke `Paused` lewat guard `chunk_finished` dan `pause_confirmed` (`src/transfer/state.py:119-153`). Beda atau timeout berarti `Interrupted` dan checkpoint tidak diubah.

3A.5. Perpanjang jalur RESUME yang sudah ada di `src/transfer/sender.py:382-435` dan `src/transfer/receiver.py:545-633` agar melayani state `Paused` dan `Interrupted` lewat `SessionEvent.Resume` dan `FileEvent.Resume`. Receiver mengirim RESUME dengan field `docs/PROTOCOL_CONTRACT.md:24-28`; sender membalas memakai offset dari checkpoint. Jangan membuat handler paralel.

3A.6. Perluas dispatch di `src/network/listener.py:63-78` untuk RESUME reconnect, dan di `src/transfer/receiver.py:420-484` serta `src/transfer/sender.py:294-358`, `:440-452` untuk PAUSE, PAUSE_ACK, RESUME, RESUME_ACCEPT, dan RESUME_REJECT pada koneksi aktif. PAUSE dan PAUSE_ACK tidak lewat listener karena dikirim pada koneksi aktif. Jangan mengubah `validate` di `src/network/protocol.py:95`.

3A.7. Ubah ekspektasi PAUSE di `tests/test_sender.py:284-306` dan `:419-437`, lalu tambah unit test round-trip PAUSE, PAUSE_ACK, RESUME, RESUME_ACCEPT di `tests/test_sender.py` dan `tests/test_receiver.py`.

### 3B: Resume lintas restart

3B.1. Ubah `src/transfer/sender.py:134` dan `:87` agar memakai ulang `transfer_id` dan `file_id` dari Storage saat resume; `uuid4()` tetap untuk transfer baru. Perluas signature `send` agar menerima data sesi lama; schema tidak berubah.

3B.2. Ubah jalur OFFER di `src/transfer/receiver.py:252-295`, `:237`, `:312-326` agar RESUME saat reconnect mencocokkan sesi lama lewat `get_transfer_session`, bukan memanggil `create_transfer_session` dan menolak duplikat lewat `:238-240`.

3B.3. Di sender, validasi sumber memakai `src/file_integrity.py:92-146` dengan `source_path`, `sha256_expected`, dan `mtime_ns` dari Storage. File `Completed` dilewati di loop antrean `src/transfer/sender.py:156-163` dan `src/transfer/receiver.py:360-368` serta di jalur resume.

3B.4. Kirim RESUME_REJECT dengan SOURCE_MISSING, SOURCE_CHANGED, atau SESSION_MISMATCH sesuai `docs/PROTOCOL_CONTRACT.md:37`. Peer offline atau timeout menghasilkan `Interrupted` dan mempertahankan `.part` serta metadata.

3B.5. Buka ulang `PartFileWriter` dari checkpoint DB nyata setelah restart memakai `src/transfer/part_file.py:39-73`, lalu lanjutkan `write_chunk` `:79-126`.

3B.6. Unit test stabilitas ID lintas restart, file `Completed` dilewati, dan ketiga reason RESUME_REJECT.

### 3C: Application dan rekonsiliasi startup

3C.1. Tambah `get_resumable_sessions()` di Application (acuan lokasi API kontrol `src/app.py:472-514`) yang mendelegasi ke `src/storage/store.py:635-662` dan memfilter `local_device_id`.

3C.2. Tambah satu entry point resume yang mengubah `peer_device_id` menjadi alamat lewat `get_devices()` dan memanggil jalur 3B. API `resume_transfer(transfer_id, file_id=None)` sesuai Q-5.

3C.3. Tambah rekonsiliasi di `src/app.py:92-146` setelah storage init dan sebelum listener: sesi `Transferring` tertinggal menjadi `Interrupted` lewat `update_session_state` dan `update_file_state` dengan `now_ns`; checkpoint dan `.part` tidak disentuh. Rekonsiliasi berjalan otomatis saat start sesuai Q-6.

3C.4. Tambah perintah CLI resume (opsional, lihat Q-5), tetap lewat Application API seperti `src/cli.py` saat ini.

3C.5. Integrasi test restart lalu resume memakai helper `tests/test_application_integration.py:22-37`, `:238-249`, dengan file DB di tempdir.

3C.6. Perbarui `-project-progress.md:180-206`, `:210-214`, `:310-316`, dan `docs/storage-contract.md:3`, `:18` pada perubahan yang sama. Perbarui `docs/struktur-file.md` hanya bila ada file baru.

### Status sub-tahap

| Task | Ringkasan | Status |
|---|---|---|
| 3A.1 | `RESUME_TIMEOUT` dan test PAUSE lama | [COMPLETE] |
| 3A.2 | Pengirim PAUSE di receiver | [COMPLETE] |
| 3A.3 | PAUSE_ACK dari sender | [COMPLETE] |
| 3A.4 | Transisi Paused atau Interrupted | [COMPLETE] |
| 3A.5 | RESUME, RESUME_ACCEPT, RESUME_REJECT | [COMPLETE] |
| 3A.6 | Dispatch pesan kontrol | [COMPLETE] |
| 3A.7 | Unit test round-trip 3A | [COMPLETE] |
| 3B.1 | Identitas stabil di sender | [COMPLETE] |
| 3B.2 | Pencocokan sesi lama di receiver | [COMPLETE] |
| 3B.3 | Validasi sumber | [COMPLETE] |
| 3B.4 | Reason penolakan dan state Interrupted | [COMPLETE] |
| 3B.5 | Writer dari checkpoint DB nyata | [COMPLETE] |
| 3B.6 | Unit test 3B | [COMPLETE] |
| 3C.1 | `get_resumable_sessions()` | [COMPLETE] |
| 3C.2 | Entry point resume | [COMPLETE] |
| 3C.3 | Rekonsiliasi di `Application.start()` | [COMPLETE] |
| 3C.4 | Perintah CLI resume | [COMPLETE] |
| 3C.5 | Integrasi restart lalu resume | [COMPLETE] |
| 3C.6 | Pembaruan dokumen progres | [COMPLETE] |

## 7. Alur komunikasi sender dan receiver

### PAUSE dalam sesi aktif

1. Receiver menerima CHUNK, menulisnya lewat `src/transfer/part_file.py:79-126`, lalu melakukan flush, fsync, dan commit checkpoint.
2. Receiver mengirim PAUSE berisi `transfer_id` (`docs/PROTOCOL_CONTRACT.md:24`) menggantikan ACK biasa untuk chunk itu.
3. Sender menerima PAUSE saat menunggu ACK, berhenti sebelum mengirim CHUNK berikutnya, lalu mengirim PAUSE_ACK berisi `transfer_id`, `file_id`, dan `offset` (`docs/PROTOCOL_CONTRACT.md:25`).
4. Sender memakai `offset` pada PAUSE_ACK sebagai ACK untuk chunk terakhir. Receiver membandingkan nilai itu dengan `writer.offset` dan `get_latest_checkpoint` (`src/storage/store.py:858-873`). Sama berarti `Paused`. Beda atau melewati 20 detik berarti `Interrupted` tanpa perubahan checkpoint.
5. Guard file `chunk_finished` dan `pause_confirmed` dipetakan ke commit checkpoint dan PAUSE_ACK (`src/transfer/state.py:126-129`). Sesi memakai `SessionEvent.Pause` tanpa guard (`src/transfer/state.py:87`).
6. Sender tidak mengirim CHUNK sampai menerima RESUME.

### RESUME dalam sesi aktif

1. Receiver mengirim RESUME dengan `sender_device_id`, `receiver_device_id`, `transfer_id`, `file_id`, `receiver_offset`, dan `expected_sha256` (`docs/PROTOCOL_CONTRACT.md:26`).
2. Sender mencocokkan `transfer_id` dan `file_id`, lalu memvalidasi sumber memakai `src/file_integrity.py:92-146`.
3. Valid: sender mengirim RESUME_ACCEPT berisi `transfer_id`, `file_id`, dan `offset` (`docs/PROTOCOL_CONTRACT.md:27`), lalu mengirim ulang chunk dari offset itu lewat loop `src/transfer/sender.py:260-278`.
4. Tidak valid: sender mengirim RESUME_REJECT dengan reason dari `docs/PROTOCOL_CONTRACT.md:37`; file tetap `Interrupted` atau `Failed` sesuai state awal.
5. Receiver mengirim ACK untuk setiap chunk seperti jalur normal dan menyimpan checkpoint lewat `src/transfer/part_file.py:79-126`.

### RESUME saat reconnect setelah restart

1. Receiver membuka daftar dari `src/storage/store.py:635-662` melalui `Application.get_resumable_sessions()`.
2. Receiver menghubungi alamat peer dari `get_devices()` dan mengirim RESUME sebagai pengganti OFFER.
3. Receiver mencocokkan sesi lama di storage, bukan membuat sesi baru lewat `src/transfer/receiver.py:299-313`, dan bukan menolak duplikat lewat `:223-227`.
4. Sender mengulang langkah validasi dan jawaban seperti alur RESUME dalam sesi aktif.
5. File yang sudah `Completed` dilewati. Sisa file dilanjutkan dari offset yang disepakati.

### Skenario kegagalan

| Skenario | State akhir | Checkpoint | `.part` | Pesan atau perlakuan |
|---|---|---|---|---|
| Offset PAUSE_ACK berbeda | `Interrupted` | tidak diubah | dipertahankan | PAUSE diterima, konfirmasi ditolak |
| PAUSE timeout 20 detik | `Interrupted` | tidak diubah | dipertahankan | tidak ada PAUSE_ACK |
| RESUME timeout 20 detik | tetap `Paused` atau `Interrupted` | tidak diubah | dipertahankan | RESUME tanpa jawaban |
| Peer offline saat resume | `Interrupted` | tidak diubah | dipertahankan | koneksi gagal |
| Sumber hilang | tetap sesuai asal (`Interrupted` atau `Failed`) | tidak diubah | dipertahankan | `RESUME_REJECT` reason `SOURCE_MISSING` |
| Sumber berubah | sama | tidak diubah | dipertahankan | `RESUME_REJECT` reason `SOURCE_CHANGED` |
| Sesi atau file tidak cocok | sama | tidak diubah | dipertahankan | `RESUME_REJECT` reason `SESSION_MISMATCH` |
| `.part` lebih besar dari checkpoint | lanjut | dipakai | dipotong ke checkpoint | `RESUME_ACCEPT` |
| `.part` lebih kecil dari checkpoint | ditandai tidak konsisten, tidak lanjut | tidak diubah | tidak ditimpa | `PartFileRecoveryError` |
| File `Completed` saat resume | tetap `Completed` | tidak disentuh | tidak relevan | dilewati |
| Kombinasi `Completed`, `Interrupted`, `Pending` | per file | per file | per file | hanya file non-`Completed` diproses |

## 8. State transition yang terlibat

| Transisi | Pemicu | Guard yang dipakai | Sumber guard |
|---|---|---|---|
| Sesi Transferring ke Paused | PAUSE_ACK cocok | Tidak ada guard pada sesi; `SessionEvent.Pause` | `src/transfer/state.py:87` |
| File Transferring ke Paused | PAUSE_ACK cocok dengan writer dan checkpoint | `chunk_finished` dan `pause_confirmed` | `src/transfer/state.py:119-153` |
| Sesi Paused ke Transferring | RESUME_ACCEPT | `resume_negotiated` | `src/transfer/state.py:77-116` |
| File Paused ke Transferring | RESUME_ACCEPT | `resume_negotiated` | `src/transfer/state.py:119-153` |
| Sesi Interrupted ke Transferring | RESUME saat reconnect berhasil | `peer_available` dan `resume_negotiated` | `src/transfer/state.py:77-116` |
| File Interrupted ke Transferring | RESUME_ACCEPT | `source_valid` dan `offset_agreed` | `src/transfer/state.py:119-153` |
| Sesi Interrupted ke Interrupted | `ResumeUnavailable` setelah RESUME_REJECT, timeout, atau peer offline | Tidak ada guard | `src/transfer/state.py:108-111` |
| File Failed ke Transferring | `FileEvent.Retry`, dipakai Tahap 2 untuk Retry | `source_valid`, `checkpoint_valid`, `resume_negotiated`, dan offset 0 atau `sha256_mismatch` False | `src/transfer/state.py:65-74`, `:150`, `tests/test_state.py:247-303` |

Status terminal tidak mendapat edge keluar. `PartiallyCompleted` tidak dipakai sebagai state (`docs/DirectP2P-MVP-v4.md:604-609`). Semua penulisan state tetap melewati validasi Storage dari Tahap 1 (`docs/storage-contract.md:222-223`, `:231`, `:248`).

## 9. Strategi recovery dan konsistensi storage

- Offset sumber kebenaran ada di receiver. Nilai berasal dari `writer.offset` dan `get_latest_checkpoint` (`src/transfer/part_file.py:39-73`, `src/storage/store.py:858-873`), bukan dari memori sender. `docs/DirectP2P-MVP-v4.md:644-658` menetapkan ini.
- `PartFileWriter.open` menentukan kelanjutan: offset sama berarti lanjut, file lebih besar dipotong ke checkpoint lalu flush dan fsync, file lebih kecil menolak resume, offset negatif atau lebih besar dari ukuran memicu `PartFileRecoveryError` (`src/transfer/part_file.py:39-73`, `docs/storage-contract.md:306-316`).
- `write_chunk` menulis ke disk, flush, fsync, baru `update_file_checkpoint` dengan CAS `expected_previous_offset_bytes`, dan baru offset internal maju (`src/transfer/part_file.py:79-126`, `src/storage/store.py:791-856`). Urutan ini mencegah checkpoint mendahului byte yang tersimpan.
- Metadata `Interrupted` dan resumable tidak boleh dihapus cleanup (`docs/storage-contract.md:345-362`, `src/storage/store.py:1048-1144`). `get_resumable_sessions` memilih sesi Paused, Interrupted, atau Failed beserta file aktif (`:635-662`).
- Peer offline atau melewati 20 detik menghasilkan `Interrupted`. `.part` dan metadata dipertahankan (`docs/DirectP2P-MVP-v4.md:500-503`, `:655-656`, `:1008-1012`).
- Saat sesi `Interrupted`, resume ditolak, peer offline, atau timeout, checkpoint dan metadata tidak diubah dan file `.part` tidak dihapus atau ditimpa. `discard_file_partial` hanya dipakai untuk file `Cancelled` atau `Skipped`, seperti Tahap 2 (`src/storage/store.py:984-1018`).
- Rekonsiliasi startup hanya mengubah state. Checkpoint dan file `.part` tidak disentuh, agar pemotongan tetap diputuskan oleh `PartFileWriter.open` saat resume dimulai.
- Sumber divalidasi ulang dengan `sha256_expected` dan `mtime_ns` (`src/file_integrity.py:92-146`). File `Completed` dilewati agar tidak menimpa hasil yang sudah diverifikasi.
- Storage dibuka per thread dengan WAL dan busy_timeout (`src/app.py:95`, `:278`, `:359`, `:525`, `src/storage/store.py:30-36`). Tidak ada koneksi bersama lintas thread yang diperkenalkan.

## 10. Unit test dan integration test

Perpanjang file yang ada. File test baru hanya dibuat bila tidak bisa dihindari, dan saat itu `docs/struktur-file.md:5-21` diperbarui pada perubahan yang sama.

### Unit test

| Lokasi | Test yang ditambah atau diubah |
|---|---|
| `tests/test_protocol.py:139` | `test_resume_timeout_is_defined_once`, `test_pause_ack_requires_offset`, `test_resume_reject_known_reason` |
| `tests/test_sender.py:284-306`, `:419-437` | Ubah ekspektasi PAUSE dari pelanggaran menjadi diproses; `test_sender_sends_pause_ack_with_last_acked_offset`; `test_sender_rejects_resume_source_missing`; `test_sender_rejects_resume_source_changed`; `test_sender_rejects_resume_session_mismatch`; `test_sender_reuses_transfer_and_file_id_on_resume` |
| `tests/test_receiver.py:945`, `:966`, `:998` | `test_receiver_sends_pause_at_chunk_boundary`; `test_receiver_transitions_paused_when_offset_matches`; `test_receiver_stays_interrupted_when_offset_differs`; `test_resume_matches_existing_session`; `test_resume_skips_completed_file` |
| `tests/test_part_file.py:443-459` | `test_writer_reopens_from_real_db_checkpoint_after_restart` |
| `tests/test_storage.py:599` | `test_get_resumable_sessions_filters_local_device` |
| `tests/test_app.py` | `test_get_resumable_sessions_delegates_to_storage`; `test_start_marks_stale_transferring_as_interrupted` |
| `tests/test_state.py:114-240`, `:305-327` | Tetap dipakai sebagai acuan guard; tambah test yang memanggil helper `src/transfer/state.py:168-196` dari skenario 3A dan 3B bila belum tercakup |

### Integration test

| Lokasi | Skenario |
|---|---|
| `tests/test_sender.py:817-866` | PAUSE dan RESUME dalam satu koneksi loopback dengan receiver nyata; Storage dibuka ulang di callback receiver seperti pola yang ada |
| `tests/test_application_integration.py:179`, `:244-250`, `:312-323`, `:562` | `test_integration_pause_resume_same_session`; `test_integration_restart_then_resume_from_checkpoint`; `test_integration_resume_skips_completed_file`; `test_integration_resume_peer_offline_stays_interrupted`; `test_integration_source_changed_resume_rejected` |

Semua integration test memakai file DB di tempdir, bukan `:memory:`, mengikuti `tests/test_application_integration.py:25` dan `:34`. Pola assert mencakup wire, baris DB, dan isi filesystem. Setiap test memakai `addCleanup` untuk thread dan port di IntegrationTestCase.

## 11. Acceptance criteria

- PAUSE dikirim receiver menggantikan ACK untuk chunk terakhir saat sesi aktif, diterima sender saat menunggu ACK, dan dijawab dengan PAUSE_ACK berisi offset checkpoint terakhir yang dipakai sender sebagai ACK chunk itu.
- Guard `chunk_finished` dan `pause_confirmed` dipanggil runtime dan menghasilkan `Paused` hanya bila offset PAUSE_ACK sama dengan writer dan checkpoint.
- RESUME, RESUME_ACCEPT, dan RESUME_REJECT melengkapi round-trip dalam sesi aktif dengan `RESUME_TIMEOUT` 20 detik yang didefinisikan sekali di `src/network/protocol.py`.
- Sesi dan file yang dilanjutkan memakai `transfer_id` dan `file_id` yang sama dengan sesi lama; file `Completed` dilewati.
- RESUME_REJECT memakai tiga reason dari `docs/PROTOCOL_CONTRACT.md:37`. Peer offline atau timeout menghasilkan `Interrupted`, dan `.part` serta metadata tetap ada.
- `Application.get_resumable_sessions()` mengembalikan sesi lokal yang bisa dilanjutkan sesuai `src/storage/store.py:635-662`.
- `Application.start()` menandai sesi `Transferring` tertinggal sebagai `Interrupted` tanpa mengubah checkpoint atau `.part`, sesuai Q-6.
- Semua test di bagian 10 lulus bersama suite lama. Angka 229, 243, dan 283 dari plan sebelumnya tidak dipakai sebagai acceptance number sebelum diverifikasi.
- `docs/storage-contract.md`, `docs/PROTOCOL_CONTRACT.md`, dan `docs/struktur-file.md` konsisten dengan kode. Tidak ada format pesan, field wajib, atau schema database baru.
- Tidak ada handler RESUME duplikat dan tidak ada konstanta RESUME_TIMEOUT duplikat; keduanya dipakai bersama oleh jalur `Failed`, `Paused`, dan `Interrupted`.
- File `Completed` tidak masuk loop kirim ulang saat resume.
- Saat sesi `Interrupted`, resume ditolak, peer offline, atau timeout, checkpoint dan metadata tidak berubah serta file `.part` tidak dihapus atau ditimpa.
- Test lama yang mengunci PAUSE sebagai pelanggaran dimigrasi.
- Tidak ada `git add`, `git commit`, atau `git push`.

## 12. Risiko dan dependensi terhadap tahap sebelumnya

- `RESUME_TIMEOUT` saat ini dua definisi (`src/transfer/sender.py:37`, `src/transfer/receiver.py:29`). Bila tidak disatukan, nilai bisa drift dan test 3A tidak bermakna.
- Klaim 229 test di `plans/5#-transfer-lifescycle/0#-tahap0-guard-wiring.md:3` dan 243 test di `plans/5#-transfer-lifescycle/1#-tahap1-storage-transition-gate.md:3` belum diverifikasi di audit ini. Baseline harus dijalankan ulang sebelum implementasi 3A.
- Keputusan D-1 sampai D-4 Tahap 0 (`0#-tahap0-guard-wiring.md:23-31`, `:113`, `:125`) dan Q-1 sampai Q-4 Tahap 1 (`1#-tahap1-storage-transition-gate.md:204-212`) masih menunggu ACC. Tahap 3 mengubah perilaku runtime yang dijelaskan kedua plan itu, terutama guard Pause dan Resume.
- Tahap 2 sudah selesai dan diverifikasi ulang 2026-12-12 menurut `plans/5#-transfer-lifescycle/2#-tahap2-transfer-lifecycle-controls.md:3` (klaim 283 test, belum diverifikasi eksekusinya di sesi ini). Jalur RESUME Tahap 2 untuk `Failed` (`src/transfer/sender.py:360-438`, `src/transfer/receiver.py:545-633`) menjadi dependensi dan harus dipakai ulang, bukan diduplikasi. `-project-progress.md:180-194`, `:210-214`, `:310-316` masih unchecked untuk resume dan recovery.
- `src/transfer/receiver.py:487` memanggil `os.replace` sebelum `mark_file_completed` di `:499-510`. Bila proses mati di antara keduanya, file final ada tanpa record `Completed`. Rencana ini tidak menutup jendela itu; pemulihannya termasuk rekonsiliasi di 3C.3 dan perlu keputusan terpisah bila ingin ada transaksi yang mencakup keduanya.
- `src/transfer/sender.py:349-351` memakai `FileFailed` dari `AwaitingApproval`, sehingga edge tidak ada dan state bisa stuck. Jalur ini belum diperbaiki di plan ini dan bisa mengganggu test 3B saat resume gagal di awal sesi. `:243-245` memiliki risiko sama dari `Pending`.
- `tests/test_sender.py:284-306`, `:419-437` dan test penolakan duplikat ID di tests/test_receiver.py mengunci perilaku lama. Perubahan handler akan menggagalkan test tersebut sampai test dimigrasi.
- `docs/storage-contract.md:434-446` D1 sampai D9 masih menunggu persetujuan, sementara `-task-for-ai.md:5` menandai verifikasi final belum selesai. Plan ini tidak mengubah schema atau field, tetapi menyentuh aturan `.part` `:306-316` dan cleanup `:345-362`.
- Storage dibuka per thread di `src/app.py:95`, `:278`, `:359`, `:525`. Menambah entry point resume tidak boleh memperkenalkan koneksi SQLite bersama lintas thread.
- Potensi bentrok file: `src/app.py`, `src/transfer/sender.py`, `src/transfer/receiver.py`, `src/network/listener.py`, `docs/struktur-file.md`, dan `-project-progress.md` juga disentuh plan Tahap 2 yang sudah selesai. Sebelum build, pastikan sesi lain tidak sedang mengedit file yang sama.

## Catatan implementasi

- 3A: `RESUME_TIMEOUT` didefinisikan sekali di `src/network/protocol.py`. PAUSE, PAUSE_ACK, dan jalur RESUME untuk `Paused`/`Interrupted` terpasang, test PAUSE lama dimigrasi.
- 3B: sender memakai ulang `transfer_id`/`file_id` dari storage, receiver mencocokkan sesi lama saat reconnect, sumber divalidasi, file `Completed` dilewati, writer dibuka ulang dari checkpoint DB nyata.
- 3C: `Application.get_resumable_sessions()` dan `resume_transfer()` tersedia. Rekonsiliasi startup memindahkan sesi `Transferring` tertinggal ke `Interrupted` tanpa menyentuh checkpoint atau `.part`. Query baru `Storage.get_sessions_by_state` ditambahkan.
- Keputusan: `resume_transfer` untuk sesi `incoming` mengembalikan `False` karena receiver tidak membuka koneksi tanpa perubahan protokol. Rekonsiliasi hanya mengubah file berstate `Transferring`; file `Verifying` dibiarkan dan diverifikasi ulang saat resume.
- Terbuka: pengujian LAN fisik belum dilakukan; semua pengujian lewat loopback. Resume dengan satu `file_id` mengandalkan penyelesaian sesi di Sender, dijaga di Application.
