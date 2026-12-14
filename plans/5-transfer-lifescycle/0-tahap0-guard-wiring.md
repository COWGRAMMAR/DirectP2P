# Tahap 0 - Guard Wiring dan Bug Dasar Transfer Lifecycle

Status: Tahap 0 selesai diimplementasikan dan terverifikasi (229 test lulus, 0 failure, 0 error, project venv Python 3.14.8). Menunggu audit manual user.
Acuan: `-handoff-ai.md` temuan L-2, L-3, L-4, L-11, L-18 dan bagian 7 Tahap 0; `docs/DirectP2P-MVP-v4.md` bagian 8 dan 9; `docs/struktur-file.md`.
Ruang lingkup: hanya item 1-5 pada task Tahap 0. Tidak ada Pause/Resume/Retry/Skip/Cancel end-to-end, tidak ada perubahan protokol, UI, atau Network Discovery.

## 1. Verifikasi ulang temuan terhadap kode saat ini

| Temuan | Status | Bukti di kode |
|---|---|---|
| L-2 path traversal `transfer_id` | Terkonfirmasi | `receiver.py:184` membentuk `session_dir`, `receiver.py:200` memanggil `mkdir`, validasi UUID baru terjadi di storage saat `receiver.py:206`. `_is_inside` hanya dipakai untuk destination akhir (`receiver.py:452`) |
| L-3 guard memakai state literal | Terkonfirmasi | `sender.py:207`, `sender.py:215`, `sender.py:234-242`, `sender.py:281`, `sender.py:285`, `sender.py:315`; `receiver.py:289`, `receiver.py:339-347`, `receiver.py:431`, `receiver.py:497`, `receiver.py:504`, `receiver.py:514`, `receiver.py:525`, `receiver.py:539`, `receiver.py:546`. `store.py:608-678` tidak memvalidasi state saat ini |
| L-4 `FileIntegrityError` tidak tertangkap | Terkonfirmasi | `FileIntegrityError` diimpor di `sender.py:9`, tetapi tuple handler `sender.py:289-294` hanya menangkap `SenderProtocolViolation`, `ProtocolError`, `OSError`, `StateTransitionError`, `StorageError` |
| L-11 `StorageError` ditelan | Terkonfirmasi | `sender.py:323-359`; `receiver.py:494-559` (termasuk `_fail_session_if_created`) |
| L-18 `_retry` fail-open | Terkonfirmasi | `state.py:65-73`: `conditions.get("sha256_mismatch")` bernilai None saat tidak dikirim, sehingga `not None` adalah True |

Temuan tambahan dari pemeriksaan ini:

- `file_id` juga dipakai membentuk path (`receiver.py:310`, `receiver.py:319`, destination di `receiver.py:481`) dan tidak divalidasi UUID. Kelas bug yang sama dengan L-2.
- `store.py:148-154` menormalkan UUID ke bentuk kanonik (`str(uuid.UUID(text))`), sedangkan receiver membentuk path dari string mentah. UUID non-kanonik (misalnya tanpa dash atau dengan braces) membuat path di disk berbeda dari nilai yang tersimpan di DB.
- `app.py` tidak memanggil transisi state sama sekali (hasil grep `file_transition`, `session_transition`, `FileEvent`, `SessionEvent`). Item 1 di `app.py` tidak punya pemanggilan untuk diubah; app hanya menyediakan accept/reject dan klaim sesi.

## 2. Keputusan yang perlu di-ACC

D-1. Aturan `_retry`. Instruksi task: offset bukan nol hanya diizinkan jika `sha256_mismatch` eksplisit `True`, dan jika tidak diberikan atau `False` harus ditolak. Ini bertentangan dengan spec 8.2 baris 493-498 (mismatch berarti mulai dari offset 0) dan dengan test `test_retry_without_mismatch_accepts_nonzero_offset` (`test_state.py:271-279`). Usulan: offset bukan nol hanya diizinkan jika `sha256_mismatch` eksplisit `False`; nilai tidak diberikan diperlakukan belum aman dan ditolak; `True` mewajibkan offset 0. Ini memenuhi test wajib 3 dan 4, spec, dan test lama. Perlu konfirmasi.

D-2. Sumber invalid saat file masih `Pending`. Sekarang sender menulis `Pending` ke `Failed` (`sender.py:229-231`, `sender.py:331-344`), transisi yang tidak ada di `state.py`. Spec 8.2 menyatakan sumber berubah sebelum giliran file membuat pengguna memilih Skip atau Cancel. Usulan Tahap 0: file tetap `Pending`, sesi `Transferring` ke `Failed` lewat `FileFailed` (legal), dan assertion `test_source_changed_after_fingerprint_fails` (`test_sender.py:369-381`) disesuaikan. Alternatif: menambah transisi `Pending` ke `Failed` di model (tidak disarankan, menyimpang dari spec).

D-3. Connect gagal atau OFFER timeout saat sesi `AwaitingApproval`. Tidak ada transisi `AwaitingApproval` ke `Failed` atau `Interrupted` di spec maupun `state.py`. Usulan: fail closed, tidak menulis state, error naik ke app dan tercatat di `last_error`. Sesi tertinggal di `AwaitingApproval` sampai tahap recovery (L-5). Alternatif: menambah transisi baru, yang berarti mengubah spec.

D-4. Observability `StorageError` di jalur incoming. `on_offer` menelan semua exception (`receiver.py:166-168`), dan `app.py:369-370` juga menelan, sehingga error storage tidak pernah sampai ke application layer. Usulan: `on_offer` mengembalikan exception (None jika sukses) dan `app.py` memasukkannya ke event `transfer_finished` yang sudah ada. Tidak ada API atau kelas error baru. Alternatif: tetap tertelan seperti sekarang, tetapi item 4 tidak terpenuhi untuk jalur incoming.

## 3. Perubahan per item

### Item 1: state guard memakai state aktual

- Tambah helper kecil di `Sender` dan `Receiver` (bukan modul baru):
  - `_file_state(file_id)` membaca `storage.get_transfer_file(file_id).file_state`.
  - `_session_state(transfer_id)` membaca `storage.get_transfer_session(transfer_id).transfer.session_state`.
  - `_next_file_state(file_id, event, **conditions)` memanggil `file_transition(current, event, **conditions)`.
  - `_next_session_state(transfer_id, event, **conditions)` memanggil `session_transition(current, event, **conditions)`.
- Ganti pemanggilan dengan state literal:
  - sender: `_handle_offer_response` (`sender.py:207`, `sender.py:215`), `_send_file` (`sender.py:234-242`, `sender.py:281`, `sender.py:285`), `_complete_session` (`sender.py:315`).
  - receiver: `_persist` (`receiver.py:289`), `_receive_one` (`receiver.py:339-347`), `_verify_and_finalize` (`receiver.py:431`), `_receive_files` (`receiver.py:325`).
- Kondisi guard juga diambil dari state aktual: `session_active` diisi `self._session_state(transfer_id) == SessionState.Transferring`, bukan literal `True`.
- Error path memakai mapping dari state aktual, bukan event tetap:
  - `_interrupt`: file `Transferring` atau `Paused` ke `Interrupted` lewat `Interrupt`. File `Verifying` tidak ditulis karena spec hanya mengizinkan `VerifySuccess`, `VerifyFailed`, dan `Cancel` dari `Verifying`. State terminal tidak ditulis. Sesi `Transferring` atau `Paused` ke `Interrupted`.
  - `_fail`: file `Transferring` ke `Failed` lewat `FileError`. File `Verifying` didelegasikan ke `_fail_verifying`. File `Pending` atau terminal tidak ditulis (lihat D-2). Sesi `Transferring` ke `Failed` lewat `FileFailed`.
  - `_fail_verifying`: file `Verifying` ke `Failed` lewat `VerifyFailed`; state lain tidak ditulis.
  - `_mark_session_failed`, `_mark_file_failed`, `_mark_interrupted` di sender memakai mapping yang sama.
- Jika tidak ada edge yang legal, helper tidak menulis apa pun dan exception asli tetap naik. Ini fail closed tanpa menebak state.
- Finalisasi receiver: validasi `Verifying` ke `Completed` sebelum `mark_file_completed` (`receiver.py:462-475`), tanpa menulis state `Completed` dua kali.
- `_receive_files` menghapus `except (StateTransitionError, StorageError): pass` (`receiver.py:333-334`) agar kegagalan state tidak hilang.

### Item 2: `FileIntegrityError` di sender

- Tambahkan `FileIntegrityError` ke tuple `except` di `sender.py:292`, sehingga `ChunkReadError` dan `ChunkOffsetError` dari `read_chunk` memicu `_mark_interrupted` lalu re-raise.
- `validate_source` tetap di luar try (`sender.py:222-231`) agar perilakunya tidak berubah selain D-2.

### Item 3: validasi `transfer_id` dan `file_id`

- Di `_parse_offer` (`receiver.py:221-254`), validasi `transfer_id` (`receiver.py:224-226`) dan setiap `file_id` (`receiver.py:241-243`) dengan `uuid.UUID`, lalu simpan bentuk kanonik `str(uuid.UUID(value))`.
- Alasan `file_id` ikut: nilainya dipakai untuk `part_path` (`receiver.py:310`, `receiver.py:319`) dan destination (`receiver.py:481`), sama-sama berasal dari wire.
- Sebelum `mkdir`, cek `_is_inside(session_dir, self._base_dir)`; jika tidak, tolak `INVALID_OFFER`. Ini lapisan kedua yang murah.
- Tidak mengubah `protocol.py`.

### Item 4: jangan menelan `StorageError`

- Hapus semua `except StorageError: pass` di `sender.py:328-329`, `sender.py:337-338`, `sender.py:343-344`, `sender.py:352-353`, `sender.py:358-359` dan `receiver.py:501-502`, `receiver.py:508-509`, `receiver.py:522-523`, `receiver.py:533-534`, `receiver.py:543-544`, `receiver.py:550-551`, `receiver.py:558-559`.
- `StorageError` naik ke pemanggil. Di sender, `_send_worker` sudah menangkap `Exception` dan menulis `_last_error` (`app.py:285-289`). Di receiver, ikuti D-4.
- Tidak menambah logger, kelas error, atau modul baru.

### Item 5: `_retry`

- `state.py:65-73` sesuai D-1. Usulan kode:
  - `ready` tetap memeriksa `source_valid`, `checkpoint_valid`, `resume_negotiated`.
  - Jika `conditions.get("offset") != 0` dan `conditions.get("sha256_mismatch") is not False`, kembalikan False.
  - Selain itu kembalikan `ready`.

## 4. File yang berubah

| File | Perubahan |
|---|---|
| `src/transfer/state.py` | `_retry` (item 5) |
| `src/transfer/sender.py` | Helper state aktual, mapping error path, `FileIntegrityError`, hapus swallow `StorageError` (item 1, 2, 4) |
| `src/transfer/receiver.py` | Helper state aktual, validasi UUID, `_is_inside` sebelum mkdir, hapus swallow `StorageError`, kembalikan exception dari `on_offer` (item 1, 3, 4) |
| `src/app.py` | Masukkan error incoming ke event `transfer_finished` (D-4) |
| `tests/test_state.py` | Test retry (item 5) |
| `tests/test_sender.py` | Test `read_chunk` gagal, test guard terminal |
| `tests/test_receiver.py` | Test UUID non-kanonik dan non-UUID sebelum mkdir |
| `tests/test_app.py` | Test `StorageError` terlihat di `last_error` dan event |

`docs/struktur-file.md` tidak berubah karena tidak ada modul atau file test baru; `plans/` sudah terdaftar sebagai folder dan file plan tidak masuk daftar struktur.

## 5. Test yang wajib

| Test | Lokasi | Skenario | Assertion |
|---|---|---|---|
| `test_read_chunk_failure_interrupts` | `test_sender.py` | `mock.patch("src.transfer.sender.read_chunk", side_effect=ChunkReadError(...))` saat transfer berjalan | File `Interrupted`, sesi `Interrupted`, bukan `Transferring` |
| `test_non_uuid_transfer_id_rejected_before_mkdir` | `test_receiver.py` | `offer_header(transfer_id="../outside")` | `REJECT` dengan `INVALID_OFFER`, `base_dir` tidak dibuat, `tmp/outside` tidak ada |
| `test_non_uuid_file_id_rejected` | `test_receiver.py` | `offer_file(file_id="../../evil")` | `REJECT` dengan `INVALID_OFFER`, tidak ada file `.part` di luar session dir |
| `test_retry_without_mismatch_rejects_nonzero_offset` | `test_state.py` | `sha256_mismatch` tidak diberikan, `offset=4096` | `StateTransitionError` |
| `test_retry_with_mismatch_requires_offset_zero` | `test_state.py` | `sha256_mismatch=True`, offset 4096 dan 0 | 4096 ditolak, 0 diterima |
| `test_storage_error_is_reported` | `test_app.py` | Patch `Storage.update_session_state` agar melempar `StorageError` saat `new_state is SessionState.Interrupted`, lalu transfer outgoing diputus setelah accept | `get_transfer_status()["last_error"]` memuat `StorageError`, event `transfer_finished` punya `error` bukan None, status tidak melaporkan `Completed` |

Test tambahan untuk membuktikan guard:

- `test_sender.test_mark_interrupted_keeps_terminal_state`: file di-set `Completed` di storage, panggil `_mark_interrupted`, state tetap `Completed`.
- `test_receiver.test_fail_keeps_terminal_state`: file di-set `Failed`, panggil `_interrupt`, state tetap `Failed`.

## 6. Urutan pengerjaan

1. Menunggu ACC untuk D-1 sampai D-4.
2. Item 5 (`_retry`) dan test `test_state`.
3. Item 2 (`FileIntegrityError`) dan test `test_sender`.
4. Item 3 (UUID dan `_is_inside`) dan test `test_receiver`.
5. Item 1 (sender lalu receiver) dan test guard.
6. Item 4 (hapus swallow, event incoming) dan test `test_app`.
7. Jalankan `python -m unittest discover -s tests -v` sampai seluruh suite lulus.

## 7. Di luar scope dan risiko

- Di luar scope: Pause, Resume, Retry, Skip, Cancel Session end-to-end, resume setelah restart, rekonsiliasi crash, L-5, L-7, L-8, L-10, L-14, dan temuan lain di `-handoff-ai.md`.
- Risiko utama: guard yang benar bisa menolak transisi yang selama ini lolos. Seluruh suite harus dijalankan, dan transfer LAN yang sudah berhasil (satu file dan multi-file) harus diuji ulang manual setelah perubahan.
- Risiko D-1: usulan berbeda dari instruksi literal task. Menunggu konfirmasi.
- Risiko D-2: assertion test `test_source_changed_after_fingerprint_fails` berubah dari file `Failed` menjadi file `Pending` dengan sesi `Failed`.
- Risiko D-3: sesi connect gagal atau OFFER timeout tetap `AwaitingApproval` sampai tahap recovery.
- Risiko kanonikalisasi UUID: path session memakai bentuk kanonik. Sender di repo selalu memakai `uuid4` kanonik, jadi tidak ada peer yang terdampak.
- Tidak ada `git add`, `git commit`, atau `git push`.

## 8. Definition of done

- Enam test wajib dan dua test guard lulus.
- Tidak ada `except StorageError: pass` di sender atau receiver.
- Tidak ada pemanggilan transisi dengan state literal di sender atau receiver.
- Suite penuh lulus.
- Belum ada commit.
