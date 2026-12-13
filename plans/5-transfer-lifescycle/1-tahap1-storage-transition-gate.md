# Tahap 1 - Storage sebagai Penjaga Transisi

Status: Tahap 1 selesai diimplementasikan dan terverifikasi (243 test lulus, 0 failure, 0 error, project venv Python 3.14.8). Menunggu audit manual user.
Acuan: `-handoff-ai.md` L-3, L-13, L-14; `docs/DirectP2P-MVP-v4.md` bagian 8.9 dan 9.5; `docs/storage-contract.md`; `docs/struktur-file.md`.
Catatan paralel: Tahap 0 sedang diimplementasikan dan menyentuh `src/transfer/state.py`, `sender.py`, `receiver.py`, `app.py`, serta test terkait. Tahap 1 juga menambah fungsi ke `state.py`, jadi file itu berpotensi bentrok. Implementasi Tahap 1 harus dimulai setelah Tahap 0 selesai dan di-ACC, lalu baseline test dijalankan ulang.

## 1. Temuan kondisi kode saat ini

| Lokasi | Kondisi | Konsekuensi |
|---|---|---|
| `store.py:608-639` `update_session_state` | SELECT hanya `transfer_id` (`store.py:618-620`), tidak membaca state saat ini. UPDATE selalu menulis `completed_at_ns = ?` (`store.py:623-631`) | Transisi sesi apa pun diterima, dan `completed_at_ns` terhapus saat argumen tidak diberikan |
| `store.py:641-678` `update_file_state` | Membaca baris lengkap, tetapi satu-satunya pemeriksaan state adalah `Completed` dengan `offset_bytes != size_bytes` (`store.py:658-661`) | `Completed -> Transferring`, `Skipped -> Failed`, `Cancelled -> Transferring`, `Pending -> Failed` semuanya lolos |
| `store.py:756-806` `mark_file_completed` | Memeriksa size, offset, dan hash (`store.py:774-779`), tidak memeriksa `file_state` | File dari state mana pun bisa menjadi `Completed` selama offset sama dengan size |
| `store.py:808-840` `reset_file_for_retry` | Tidak memeriksa state. Hanya mereset offset, `completed_at_ns`, dan error. `sha256_verified`, `final_name`, `destination_path` dibiarkan | Reset pada file `Completed` diizinkan, dan reset parsial meninggalkan metadata tidak konsisten. Tidak ada pemanggil di `src/` |
| `store.py:464-541` `add_transfer_files` | Mewajibkan `offset_bytes == 0` (`store.py:489-490`), tetapi menerima `FileState` apa pun (`store.py:487`) | File bisa lahir dalam state yang seharusnya hanya dicapai lewat transfer |
| `state.py:76-152` | Tabel transisi privat. Fungsi publik (`state.py:167-176`) membutuhkan event, bukan target state | Storage tidak punya cara publik untuk bertanya apakah target state dapat dicapai dari state saat ini |

Ketidaksesuaian kontrak yang harus diputuskan:

- `docs/storage-contract.md:222-223` menyatakan Storage tidak menggantikan state machine dan Transfer Engine wajib memvalidasi transisi dengan `state.py` sebelum memanggil. Tahap 1 justru menjadikan Storage sebagai penjaga terakhir. Plan ini mengubah kontrak itu secara sadar: Storage memvalidasi keterjangkauan graph transisi, sedangkan guard kontekstual (`source_valid`, `resume_negotiated`, `sha256_mismatch`, dan sejenisnya) tetap tanggung jawab Transfer Engine. Dokumen kontrak harus diperbarui pada baris 222-223, 231, dan 248.

Pemanggil yang terdampak (`src/`):

| Pemanggil | Transisi yang ditulis |
|---|---|
| `sender.py:168`, `sender.py:202` | Buat sesi `AwaitingApproval`, file `Pending` |
| `sender.py:208-218` | `AwaitingApproval -> Rejected` atau `AwaitingApproval -> Transferring` |
| `sender.py:240-242`, `sender.py:282-284`, `sender.py:286-288` | `Pending -> Transferring`, `Transferring -> Verifying`, `Verifying -> Completed` |
| `sender.py:316-321` | `Transferring -> Completed` |
| `sender.py:323-359` | Error path; setelah Tahap 0 hanya transisi legal dari state aktual |
| `receiver.py:273-315` | Buat sesi `AwaitingApproval`, `AwaitingApproval -> Transferring`, file `Pending` |
| `receiver.py:327-332` | `Transferring -> Completed` |
| `receiver.py:345-347`, `receiver.py:432-434` | `Pending -> Transferring`, `Transferring -> Verifying` |
| `receiver.py:464-475` | `mark_file_completed` dari `Verifying` |
| `receiver.py:498-559` | Error path; setelah Tahap 0 hanya transisi legal dari state aktual |
| `app.py` | Tidak menulis state |
| `part_file.py` | Hanya `update_file_checkpoint`, tidak menulis state |

Kesimpulan: setelah Tahap 0, pemanggil di `src/` seharusnya sudah mematuhi graph transisi. Tahap 1 adalah lapisan pertahanan kedua, bukan pengganti guard engine.

## 2. File dan fungsi yang diubah

| File | Fungsi/ bagian | Perubahan |
|---|---|---|
| `src/transfer/state.py` | Fungsi baru `session_transition_allowed(current, target)` dan `file_transition_allowed(current, target)` | Predikat keterjangkauan yang diturunkan dari tabel transisi yang sudah ada |
| `src/storage/store.py` | `update_session_state`, `update_file_state` | Validasi transisi dari state tersimpan, `COALESCE` untuk `completed_at_ns` |
| `src/storage/store.py` | `mark_file_completed` | Wajib state saat ini `Verifying` |
| `src/storage/store.py` | `reset_file_for_retry` | Wajib state saat ini `Failed`, reset metadata secara konsisten |
| `src/storage/store.py` | `add_transfer_files` | State awal wajib `Pending` |
| `tests/test_storage.py` | Setup dan test | Migrasi setup ke transisi legal, tambah test wajib |
| `tests/test_part_file.py` | Setup `StorageIntegrationTests` (`test_part_file.py:404-434`) | File dibuat `Pending` lalu diubah ke `Transferring` |
| `tests/test_receiver.py` | `test_existing_transfer_id_is_not_flipped_to_failed` (`test_receiver.py:304-369`) | Seed file harus melewati `Verifying` sebelum `mark_file_completed` |
| `docs/storage-contract.md` | Baris 222-223, 231, 248 | Nyatakan validasi graph transisi di Storage; guard tetap di engine |

`docs/struktur-file.md` tidak berubah karena tidak ada modul atau file baru di `src/` atau `tests/`.

## 3. Strategi implementasi per item

### Item 1: validasi transisi state

`state.py`:

```python
def _reachable(table, current, target):
    return any(
        state == current and next_state == target
        for (state, _event), (next_state, _guard) in table.items()
    )

def session_transition_allowed(current, target):
    if not isinstance(current, SessionState) or not isinstance(target, SessionState):
        return False
    return _reachable(_SESSION_TRANSITIONS, current, target)

def file_transition_allowed(current, target):
    if not isinstance(current, FileState) or not isinstance(target, FileState):
        return False
    return _reachable(_FILE_TRANSITIONS, current, target)
```

Ini bukan sistem validasi baru: sumber kebenarannya tetap `_SESSION_TRANSITIONS` dan `_FILE_TRANSITIONS`. Guard tidak dievaluasi karena Storage tidak memiliki konteks operasi.

`store.py`:

- `update_session_state`: ganti SELECT menjadi `_SESSION_COLUMNS`, bangun `current = _row_session(row)`, lalu sebelum UPDATE:
  - jika `not session_transition_allowed(current.session_state, state)`: `raise StorageConflictError(f"illegal session transition: {current.session_state.value} -> {state.value}")`.
- `update_file_state`: setelah `current = _row_file(row)` dan sebelum cek offset:
  - jika `not file_transition_allowed(current.file_state, state)`: `raise StorageConflictError(...)` dengan format yang sama.
- Pemeriksaan tetap di dalam transaksi `immediate` yang sudah ada (`store.py:616`, `store.py:649`), jadi tidak ada jendela race antara baca dan tulis.
- State terminal otomatis terlindungi karena tidak punya edge keluar di tabel: `Completed`, `Skipped`, `Cancelled` untuk file; `Completed`, `Cancelled`, `Rejected` untuk sesi.

### Item 2: validasi finalisasi

`mark_file_completed`: setelah `current = _row_file(row)` (`store.py:773`):

```python
if current.file_state != FileState.Verifying:
    raise StorageConflictError(
        f"mark_file_completed requires Verifying, got {current.file_state.value}"
    )
```

Pemeriksaan size, offset, dan hash yang sudah ada tetap dipertahankan.

### Item 3: validasi retry

`reset_file_for_retry`: setelah `current = _row_file(row)` (`store.py:821`):

- Tolak jika `current.file_state != FileState.Failed` dengan `StorageConflictError`. Ini menutup `Completed`, `Skipped`, `Cancelled`, dan state aktif lain sekaligus. Spec 8.2 hanya mengizinkan Retry dari `Failed`.
- UPDATE menjadi:

```sql
UPDATE transfer_files
SET offset_bytes = ?, updated_at_ns = ?,
    sha256_verified = NULL, final_name = NULL, destination_path = NULL,
    completed_at_ns = NULL, last_error_code = NULL, last_error_message = NULL
WHERE file_id = ?
```

- `part_path` sengaja tidak diubah karena engine masih membutuhkannya untuk menghapus `.part`.
- Urutan kontrak untuk retry: engine memanggil `reset_file_for_retry` saat file masih `Failed`, baru kemudian `update_file_state(..., Transferring)`. Dengan urutan ini, `completed_at_ns` lama sudah bersih sebelum transisi keluar dari `Failed`.

### Item 4: validasi state awal

`add_transfer_files`: setelah `file_state = _require_file_state(f.file_state)` (`store.py:487`):

```python
if file_state != FileState.Pending:
    raise StorageValidationError("new file state must be Pending")
```

Tidak membatasi `create_transfer_session` karena pembuatan sesi dengan state awal berbeda dipakai untuk seed test dan tidak diminta pada tahap ini. Batasan itu dicatat sebagai celah yang tersisa.

### Item 5: timestamp

- `update_session_state` dan `update_file_state`: ganti `completed_at_ns = ?` menjadi `completed_at_ns = COALESCE(?, completed_at_ns)` pada SQL dan parameter. Artinya:
  - argumen `None` mempertahankan nilai lama,
  - argumen terisi menimpa.
- `reset_file_for_retry` tetap menulis `completed_at_ns = NULL` secara eksplisit karena retry memang membuka ulang siklus file. Ini bukan "update berikutnya" yang dilarang, melainkan reset lifecycle yang disengaja.
- `mark_file_completed` tetap menulis `completed_at_ns` wajib.

## 4. Potensi dampak terhadap pemanggil

- `src/` (sender, receiver, app, part_file): setelah Tahap 0, semua transisi harus legal terhadap graph. Yang perlu diverifikasi ulang saat implementasi: `receiver._persist` menulis sesi `Transferring` sebelum file ditambahkan (legal), dan `receiver.mark_file_completed` hanya dipanggil setelah state `Verifying` (`receiver.py:430-434`).
- Test yang saat ini melakukan seed ilegal dan harus dimigrasi:
  - `test_storage.py:268-271` (`Completed` dari `Pending`).
  - `test_storage.py:273-316` (`mark_file_completed` dari `Pending`).
  - `test_storage.py:318-324` (reset dari `Pending`).
  - `test_storage.py:328-347` (seed `Interrupted`, `Completed`, `Paused`).
  - `test_storage.py:367-431` (seed dan update state terminal).
  - `test_part_file.py:416-434` (file `Transferring` saat dibuat).
  - `test_receiver.py:304-369` (`mark_file_completed` dari `Pending`).
- Helper test yang diusulkan di `test_storage.py`: `start_file(fid)`, `verify_file(fid, offset)`, `fail_file(fid)`, dan `complete_file(fid)`, masing-masing menjalankan langkah transisi legal secara eksplisit. Map langkah ditulis manual, bukan BFS.
- Test di `test_receiver.py:304-369` tidak bisa memakai helper `test_storage.py`; tambahkan langkah lokal `Pending -> Transferring -> Verifying` sebelum `mark_file_completed`.
- `test_sender.py`, `test_app.py`, dan `test_application_integration.py` tidak menulis state storage secara langsung (hasil grep), jadi tidak terdampak selain efek tidak langsung.

## 5. Test case dan expected result

Test wajib (di `tests/test_storage.py`):

| Test | Setup | Expected |
|---|---|---|
| `test_update_file_state_rejects_completed_to_transferring` | `complete_file(fid)` lalu `update_file_state(fid, Transferring)` | `StorageConflictError` |
| `test_update_file_state_rejects_skipped_to_failed` | `update_file_state(fid, Skipped)` dari `Pending`, lalu `Failed` | `StorageConflictError` |
| `test_update_file_state_rejects_cancelled_to_transferring` | `update_file_state(fid, Cancelled)` dari `Pending`, lalu `Transferring` | `StorageConflictError` |
| `test_update_file_state_rejects_pending_to_failed` | File `Pending`, lalu `Failed` | `StorageConflictError` |
| `test_reset_file_for_retry_rejects_completed` | `complete_file(fid)` lalu `reset_file_for_retry` | `StorageConflictError` |
| `test_update_preserves_completed_at_ns` | Sesi `Interrupted` dengan `completed_at_ns` terisi, lalu `update_session_state(..., Interrupted)` (edge `ResumeUnavailable`) | `completed_at_ns` tidak berubah |
| `test_update_provided_completed_at_ns_overwrites` | Update dengan `completed_at_ns` baru | Nilai baru tersimpan |

Test tambahan yang disarankan:

| Test | Expected |
|---|---|
| `test_mark_file_completed_requires_verifying` | Dari `Transferring` dengan offset penuh, `StorageConflictError` |
| `test_reset_file_for_retry_clears_metadata` | Dari `Failed`, `sha256_verified`, `final_name`, `destination_path`, dan error menjadi NULL |
| `test_add_transfer_files_rejects_non_pending` | `Transferring` ditolak dengan `StorageValidationError` |
| `test_update_session_state_rejects_terminal_reentry` | `Completed -> Transferring` ditolak |
| `test_update_file_state_allows_interrupted_self_edge` | `Interrupted -> Interrupted` diterima |

Test lama yang harus tetap lulus setelah migrasi: seluruh `tests/test_storage.py`, `tests/test_part_file.py`, `tests/test_sender.py`, `tests/test_receiver.py`, `tests/test_app.py`, `tests/test_application_integration.py`, `tests/test_state.py`.

## 6. Urutan pengerjaan

1. Tunggu Tahap 0 selesai dan di-ACC. Jalankan baseline suite penuh.
2. Tambah predikat di `state.py` dan unit test kecil di `test_state.py` (opsional, tetapi murah).
3. Ubah `store.py`: `update_session_state`, `update_file_state` (item 1 dan 5), lalu `mark_file_completed` (item 2), `reset_file_for_retry` (item 3), `add_transfer_files` (item 4).
4. Migrasi seed test yang ilegal dengan helper transisi.
5. Tambah test wajib dan test tambahan.
6. Perbarui `docs/storage-contract.md`.
7. Jalankan suite penuh sampai lulus. Tidak ada `git add`, `git commit`, atau `git push`.

## 7. Definition of Done

- Semua operasi penulisan state (`update_session_state`, `update_file_state`, `mark_file_completed`, `reset_file_for_retry`, `add_transfer_files`) melewati validasi lifecycle.
- Transisi ilegal ditolak dengan `StorageConflictError` atau `StorageValidationError` sesuai konteks.
- File `Completed`, `Skipped`, dan `Cancelled` tidak dapat diproses ulang.
- `mark_file_completed` hanya dari `Verifying`.
- Reset retry hanya dari `Failed` dan tidak meninggalkan metadata parsial.
- `completed_at_ns` tidak terhapus oleh update biasa.
- Seluruh test wajib, test tambahan, dan test lama lulus.
- Kontrak storage diperbarui sesuai perilaku baru.

## 8. Keputusan yang perlu di-ACC

Q-1. `reset_file_for_retry` dibatasi ketat ke `Failed`, bukan sekadar "bukan terminal". Alasan: spec 8.2 hanya mengizinkan Retry dari `Failed`. Setuju?

Q-2. `add_transfer_files` dibatasi ke `Pending`, sedangkan `create_transfer_session` tetap menerima state awal apa pun. Setuju, atau sekalian batasi pembuatan sesi ke `AwaitingApproval`?

Q-3. Storage memvalidasi keterjangkauan graph saja, tanpa mengevaluasi guard kontekstual. Guard tetap di engine. Setuju?

Q-4. Kebijakan timestamp: `COALESCE` pada update, dan `reset_file_for_retry` menghapus `completed_at_ns` secara eksplisit. Setuju?
