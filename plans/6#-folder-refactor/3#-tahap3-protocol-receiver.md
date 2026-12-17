# Tahap 3: Protocol dan Receiver Planning

Status: planning only. Tidak ada kode yang diubah, dibuat, atau dihapus.
Basis: pembacaan kode aktual di `src/` dan `tests/`, dokumen Tahap 1 `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md`, dan dokumen Tahap 2 `plans/6#-folder-refactor/2#-tahap2-recursive-scanner-sender.md`.
Fakta verifikasi: grep `relative_path|root_name|directories|folder_scan` di `src/` tidak menemukan implementasi folder. Implementasi sender dan receiver baru berupa rencana. Semua referensi perilaku di bawah dibaca dari kode aktual.

## 1. Ringkasan Kondisi Implementasi Saat Ini

### 1.1 Protocol

- `MAX_HEADER = 32 * 1024` (`src/network/protocol.py:5`), `PROTOCOL_VERSION = 1` (`protocol.py:7`).
- `send_message` (`protocol.py:144-153`) memanggil `validate`, menolak payload pada pesan kontrol, lalu `json.dumps(header, separators=(",", ":")).encode()` dan menolak `len(raw) > MAX_HEADER` dengan `ProtocolError("header too large")` (`protocol.py:150-152`).
- `recv_message` (`protocol.py:156-168`) menolak length di luar 1 sampai `MAX_HEADER` dengan `ProtocolError("header length out of range")` (`protocol.py:158-159`). Batas berlaku sama untuk kedua arah: length == MAX_HEADER diterima, length > MAX_HEADER ditolak.
- `_validate_files` (`protocol.py:79-93`) menolak `files` kosong (`protocol.py:80`), mewajibkan `file_id`, `name`, `size`, `sha256`, dan memvalidasi tipe. `validate` tidak memakai whitelist kunci sehingga kunci tambahan diterima.
- `validate` menolak versi selain 1 (`protocol.py:99-103`). `REJECT_REASONS` (`protocol.py:57`) hanya diperiksa untuk `RESUME_REJECT` (`protocol.py:126-127`). `FILE_FAILED.reason` dibatasi `FILE_FAILED_REASONS = {HASH_MISMATCH, SOURCE_INVALID, FILE_ERROR}` (`protocol.py:58`, `protocol.py:128-129`). Pesan `REJECT` untuk OFFER tidak punya daftar reason terbatas.
- OFFER saat ini berisi `files` dengan `file_id`, `name`, `size`, `sha256` saja (`sender.py:233-249`). Belum ada `root_name`, `directories`, atau `relative_path` di mana pun di `src/`.

### 1.2 Listener dan batas header

- `TcpListener._handle` (`src/network/listener.py:109-124`) memanggil `recv_message` (`listener.py:113`). Bila `recv_message` melempar `ProtocolError` atau timeout, listener menutup koneksi tanpa mengirim balasan (`listener.py:114-116`).
- Konsekuensi: OFFER yang melewati `MAX_HEADER` gagal di `recv_message` sebelum `transfer_id` bisa dibaca. Receiver tidak bisa mengirim `REJECT` dengan transfer_id valid karena `validate` mewajibkan UUID transfer_id, dan UUID itu ada di dalam body yang tidak akan dibaca. Lihat bagian 5 butir 3 untuk konflik requirement.

### 1.3 Receiver: parsing dan resolusi

- `OfferFile` (`src/transfer/receiver.py:43-48`) dan `Offer` (`receiver.py:51-56`) hanya membawa `file_id`, `name`, `size`, `sha256`.
- `_parse_offer` (`receiver.py:329-372`): menolak `files` kosong (`receiver.py:345-346`), memvalidasi `transfer_id` dan `file_id` UUID, keunikan `file_id` (`receiver.py:360-361`), `sha256` 64 hex (`receiver.py:73-79`), `size` integer non negatif (`receiver.py:367-368`), dan `name` lewat `_validate_name`.
- `_validate_name` (`receiver.py:82-90`): menolak string kosong, `.`, `..`, `/`, `\`, NUL, dan `Path(value).name != value`.
- `_serve` (`receiver.py:237-296`) urutannya: parse (`241`), cek `_is_inside` session dir (`248`), cek sesi existing (`252`), `_resolve_conflicts` (`260`), approval (`266`), `session_dir.mkdir(parents=True, exist_ok=True)` dan `_write_metadata` (`275-280`), `_create_session` (`282-286`), `_persist` (`288-293`), ACCEPT lalu `_receive_files` (`295-296`).
- Kegagalan `mkdir` atau tulis metadata di `receiver.py:275-280` menghasilkan `REJECT` dengan reason `RECEIVER_ERROR` dan tidak membuat baris sesi (`receiver.py:278-280`).
- `_resolve_conflicts` (`receiver.py:374-387`) memakai `session_dir / f.name`. `session_dir` baru dari `_next_session_dir` (`receiver.py:209-219`) dijamin belum ada, sehingga untuk sesi baru konflik hanya bisa muncul dari duplikat di dalam OFFER yang sama atau dari FS case-insensitive.
- `_resolve_destination` (`receiver.py:1072-1082`) membuat nama `stem (n).ext` di `session_dir`.
- `_verify_and_finalize` (`receiver.py:1003-1070`) memeriksa `_is_inside(destination, session_dir)` (`receiver.py:1039`) sebelum `os.replace(part_path, destination)` (`receiver.py:1044`). `_is_inside` (`receiver.py:93-98`) memakai `Path.resolve().relative_to`.
- `.part` selalu datar: `session_dir / (file_id + ".part")` (`receiver.py:392-396`, `receiver.py:481`).
- `_file_records` (`receiver.py:389-417`) menyimpan `original_name=f.name`, `part_path` datar.
- `_serve_resume` (`receiver.py:298-327`) memeriksa arah, peer, device, state terminal (`receiver.py:300-308`), lalu membandingkan `size` dan `sha256` tiap file (`receiver.py:309-318`), memakai `session_dir` tersimpan (`receiver.py:319-320`), lalu `_receive_files` dengan `resume=True`.
- Resume tidak membandingkan `original_name` atau nama file.

### 1.4 Metadata file dan storage

- `TransferFileRecord` (`src/storage/models.py:23-42`): `original_name` (`models.py:27`), `final_name` (`models.py:28`), `source_path`, `destination_path`, `part_path`.
- Skema `transfer_files` (`src/storage/store.py:65-92`): `original_name TEXT NOT NULL` tanpa CHECK format, `final_name` nullable.
- `_validated_file_rows` (`store.py:491-577`) memeriksa `original_name` hanya lewat `_require_text` (`store.py:148-151`).
- `list_transfer_history` (`store.py:1078-1149`) memakai `final_name or original_name` (`store.py:1129`).
- Tidak ada tabel atau kolom `root_name`, `directories`, atau `relative_path` di mana pun.

### 1.5 State machine

- `state.py` tidak punya konsep direktori. Transisi yang relevan: `AwaitingApproval + Accept -> Transferring` (`src/transfer/state.py:78-80`), `Transferring + QueueComplete -> Completed` (`state.py:101-104`), `AwaitingApproval + Reject -> Rejected` (`state.py:82`), `AwaitingApproval + Cancel -> Cancelled` (`state.py:83-86`).
- Sesi dengan `files` kosong dapat berjalan lewat Accept lalu QueueComplete tanpa transisi baru.

### 1.6 Test yang ada

- `tests/test_protocol.py`: `test_oversize_header` (`test_protocol.py:121-125`), `test_offer_requires_file_metadata` (`:127-137`), `test_file_failed_reason_must_be_known` (`:173-175`), `test_bad_version` (`:99-101`).
- `tests/test_receiver.py` helper: `offer_file` (`:162`), `offer_header` (`:171`), `ReceiverTestBase` (`:268`) dengan `receiver`, `session_dir`, `seed_incoming` (`:312`), `assert_rejected` (`:386`). Test terkait: `test_unsafe_names_rejected` (`:510`), `test_non_uuid_transfer_id_rejected_before_mkdir` (`:519`), `test_duplicate_file_id_rejected` (`:540`), `test_storage_failure_while_persisting` (`:570`), `ChunkTests` (`:657`), `CompleteTests` (`:872`), `ConflictTests` (`:942`), `LifecycleTests` (`:1010`), `ResumeReconnectTests` (`:1286`), `IntegrationTests` (`:1351`).
- `tests/test_application_integration.py` punya helper `file_entry` yang belum memiliki `relative_path`.

### 1.7 Konflik dengan dokumen Tahap 1 dan 2

| # | Isi dokumen | Kondisi kode | Rekomendasi |
|---|---|---|---|
| K1 | Tahap 1 §4.3: OFFER melebihi 32 KiB ditolak dengan pesan error jelas | Receiver tidak dapat mengirim `REJECT` karena `recv_message` gagal sebelum transfer_id terbaca (`protocol.py:158-159`, `listener.py:114-116`) | Pesan error jelas hanya dapat dibuat di sisi sender lewat pre-flight Tahap 2 (`OfferTooLargeError`). Receiver memutus koneksi. Batas tidak diubah |
| K2 | Tahap 1 §3.2: `files` kosong diizinkan pada folder mode | `protocol.py:80` dan `receiver.py:345` menolak `files` kosong | Ubah kedua titik: tolak bila `root_name` tidak ada, izinkan bila ada |
| K3 | Tahap 1 §5 dan §7: persistensi `root_name` dan direktori kosong masih open question | Receiver tidak memerlukannya untuk resume karena metadata dikirim ulang di OFFER; sender memerlukannya untuk `_resume_files` (`sender.py:216`) | Tahap 1 memutuskan kolom nullable `root_name` pada `transfers` lewat ALTER TABLE terjaga dan tabel `transfer_directories`. Receiver tidak perlu perubahan DB di Tahap 3; persistensi dikerjakan di sisi sender dan storage |
| K4 | Tahap 1 §1.4: `_resume_files` memakai `original_name` sebagai `name` | Receiver akan menyimpan relative path di `original_name` | Sender wajib memisahkan basename (`Path(original_name).name`) di `_resume_files`. Ini pekerjaan sender, bukan receiver |

## 2. Daftar File dan Fungsi yang Perlu Diubah

| File | Fungsi atau bagian | Perubahan |
|---|---|---|
| `src/network/protocol.py` | `_validate_files` (`:79`), `validate` (`:96`) | Validasi tipe kunci opsional; atur `files` kosong khusus folder mode |
| `src/transfer/receiver.py` | `_validate_name` (`:82`) | Tetap untuk `name`. Tambah helper validasi path (fungsi baru, nama diusulkan `_validate_relative_path`, `_validate_root_name`) |
| `src/transfer/receiver.py` | `OfferFile` (`:43`), `Offer` (`:51`) | Tambah `relative_path` dan field folder lain |
| `src/transfer/receiver.py` | `_parse_offer` (`:329`) | Validasi path, invariant, default field |
| `src/transfer/receiver.py` | `_serve` (`:275-286`) | Buat root dan direktori setelah approval, sebelum `_create_session` |
| `src/transfer/receiver.py` | `_serve_resume` (`:298`) | Recreate direktori idempoten; cek konsistensi relative path |
| `src/transfer/receiver.py` | `_resolve_conflicts` (`:374`), `_resolve_destination` (`:1072`) | Destination berbasis root dan relative path |
| `src/transfer/receiver.py` | `_file_records` (`:389`) | Simpan relative path di `original_name` |
| `src/transfer/receiver.py` | `_verify_and_finalize` (`:1003`) | Buat parent directory sebelum `os.replace` |
| `src/transfer/receiver.py` | `_write_metadata` (`:221`) | Tulis relative path dan root (opsional) |
| `src/transfer/path_rules.py` | File baru, diusulkan | Validasi path wire dipakai receiver dan sender. Dipakai hanya bila aturan dipakai bersama; lihat bagian 4.6 |
| `src/storage/*` | - | Tidak perlu diubah. Lihat bagian 5 |
| `src/transfer/state.py` | - | Tidak diubah |
| `src/transfer/part_file.py` | - | Tidak diubah |
| `src/app.py` | `_approve` (`:632`), `_summarize` (`:922`) | Tampilkan relative path pada approval dan ringkasan (kecil) |
| `tests/test_protocol.py`, `tests/test_receiver.py`, `tests/test_application_integration.py` | - | Tambahan test. Lihat bagian 7 |
| `docs/struktur-file.md` | Blok `src/transfer/` | Tambah `path_rules.py` bila file itu dibuat |

## 3. Rencana Perubahan Protocol

### 3.1 Validasi tipe di `validate` dan `_validate_files`

- `root_name` opsional. Bila ada: harus string non kosong.
- `directories` opsional. Bila ada: harus list, setiap elemen string non kosong.
- `files[].relative_path` opsional. Bila ada: harus string non kosong.
- `files` kosong: tolak bila `root_name` tidak ada; izinkan bila ada. Penolakan lama di `protocol.py:80` dipindahkan ke pengecekan setelah loop file.
- Tidak ada batas jumlah entri dan tidak ada batas panjang khusus. Batas efektif adalah `MAX_HEADER`.
- Tidak mengubah `MAX_HEADER`, `PROTOCOL_VERSION`, `MESSAGE_TYPES`, `REQUIRED_FIELDS`, `FILE_FAILED_REASONS`.
- `validate` dipanggil di kedua arah (`send_message` dan `recv_message`), jadi sender juga mendapat pemeriksaan tipe dini.

### 3.2 Validasi semantik path

Validasi semantik dilakukan di `_parse_offer` sesuai Tahap 1 §4.2, bukan di `protocol.validate`. Alasan: `validate` menjaga bentuk dan tipe; aturan lintas entri dan aturan path butuh konteks.

Aturan yang diterapkan untuk `root_name`, setiap entri `directories`, dan `files[].relative_path`:

1. String UTF-8. Tolak lone surrogate dengan mencoba `.encode("utf-8")` dan menangkap `UnicodeEncodeError`.
2. Separator wire hanya `/`. Tolak backslash.
3. Tolak `/` di awal atau akhir.
4. Tolak segmen kosong (`//`) dan segmen hampa.
5. Tolak segmen `.` dan `..`.
6. Tolak prefix drive letter (`[A-Za-z]:`), UNC (`\\\\`), dan bentuk absolut lain.
7. Tolak NUL dan karakter kontrol di bawah 0x20.
8. Setiap segmen harus lolos aturan `_validate_name` (`receiver.py:82-90`): tidak kosong, bukan `.` atau `..`, tanpa separator, dan `Path(segmen).name == segmen`.
9. Untuk `relative_path`: segmen terakhir harus sama dengan `name`.
10. Untuk `root_name`: tepat satu segmen, bukan path.
11. Unicode selain lone surrogate diizinkan.
12. Setiap segmen maksimal 255 karakter dan total relative path maksimal 1024 karakter (keputusan Tahap 1 open question 2).
13. Reserved name Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1` sampai `COM9`, `LPT1` sampai `LPT9`), karakter `: * ? " < > |`, serta titik atau spasi di akhir komponen ditolak untuk field baru. Validasi `name` pada plain mode tidak diubah (keputusan Tahap 1 open question 1).

Invariant lintas entri di `_parse_offer`:

- `file_id` unik. Sudah ada (`receiver.py:348-361`).
- `relative_path` unik antar file. Bandingkan bentuk string setelah validasi.
- Tidak ada `relative_path` file yang sama dengan entri `directories`.
- Tidak ada `relative_path` file yang menjadi prefix segmen dari file lain, misalnya `a` dan `a/b`.
- Tidak ada entri `directories` duplikat.
- Path file tidak boleh sama dengan path direktori lain.
- Tidak ada dua path (antar file, antar `directories`, atau antara file dan direktori) yang sama setelah normalisasi case-insensitive. Tabrakan ditolak sebelum transfer dimulai dengan pesan konflik yang jelas, tanpa rename otomatis (keputusan Tahap 1 open question 8).

Catatan urutan: validasi path harus selesai sebelum nilai dipakai di operasi `Path`. Pada Windows, string seperti `C:/x` atau `a\b` ditafsirkan sebagai path absolut atau pemisah oleh `Path`, sehingga `session_dir / relative_path` bisa keluar dari `session_dir` bila belum divalidasi. Jangan gunakan `Path` pada string wire untuk keperluan validasi bentuk; pecah dengan `/` lalu validasi segmen.

### 3.3 Default field dan backward compatibility

| Input OFFER | Hasil di receiver |
|---|---|
| Tanpa `root_name`, tanpa `directories`, tanpa `relative_path` | Plain mode. Perilaku identik dengan sekarang. `relative_path` default `name` |
| Dengan `relative_path`, tanpa `root_name` | File ditulis `session_dir / relative_path`. Root tidak ditambahkan |
| Dengan `root_name`, tanpa `relative_path` | File ditulis `session_dir / root_name / name` |
| Dengan `root_name` dan `directories` | Struktur lengkap termasuk direktori kosong |
| `root_name` ada dan `files` kosong | Folder kosong atau hanya direktori kosong. Diizinkan |

- OFFER lama lolos `validate` dan `_parse_offer` tanpa perubahan karena tidak ada field wajib baru.
- `PROTOCOL_VERSION` tetap 1.
- `FILE_FAILED.reason` tetap tiga nilai lama. Kode error rinci tidak dikirim ke peer.

### 3.4 Batas 32 KiB

- Tidak ada batching dan tidak ada perubahan `MAX_HEADER`.
- Pemeriksaan ukuran dilakukan sender lewat pre-flight Tahap 2 sebelum `_create_session`. Receiver hanya punya batas framing `recv_message`.
- Perilaku receiver saat header di atas batas: `recv_message` melempar `ProtocolError`, listener menutup koneksi. Tidak ada `REJECT` karena transfer_id tidak terbaca. Ini diterima sebagai konsekuensi framing dan dicatat di bagian 6.
- Nilai batas yang diuji: tepat di bawah, sama dengan, dan di atas `MAX_HEADER`. Sama dengan `MAX_HEADER` diterima karena perbandingan memakai `>` di kedua sisi (`protocol.py:151`, `protocol.py:158`).

## 4. Rencana Perubahan Receiver

### 4.1 Perubahan data model

- `OfferFile` (`receiver.py:43`) tambah `relative_path: str | None = None`.
- `Offer` (`receiver.py:51`) tambah `root_name: str | None = None` dan `directories: tuple[str, ...] = ()`.
- Default `None` dan `()` menjaga pemakaian lama.

### 4.2 Perhitungan destination

- Fungsi baru (diusulkan `_destination_path`) menghitung `session_dir / root_name` bila `root_name` ada, lalu melanjutkan dengan tiap segmen `relative_path`, dan segment terakhir memakai `name` bila `relative_path` tidak ada.
- `_resolve_conflicts` (`receiver.py:374-387`) memakai hasil fungsi itu sebagai destination dan kunci konflik.
- `_resolve_destination` (`receiver.py:1072-1082`) menerima destination penuh, dan pemisahan `stem`/`suffix` dilakukan pada nama akhir di directory tujuan. Rename tetap `stem (n).ext`.
- `_verify_and_finalize` (`receiver.py:1003-1070`) memeriksa `_is_inside(destination, session_dir)` sebelum replace, lalu `destination.parent.mkdir(parents=True, exist_ok=True)` sebelum `os.replace` (`receiver.py:1044`).
- `.part` tetap datar di `session_dir` dengan nama `file_id + ".part"`. Alasan: tidak perlu membuat direktori tujuan sebelum verifikasi, path part tidak bergantung metadata folder, dan resume lama tetap berlaku.
- `destination_path` yang disimpan di DB menjadi path penuh termasuk root, sesuai definisi kolom saat ini.

### 4.3 Pembuatan direktori

Urutan di `_serve`:

1. Validasi offer (`receiver.py:241-245`).
2. Hitung `session_dir`, cek `_is_inside` (`receiver.py:247-250`).
3. Cek sesi existing (`receiver.py:252-258`).
4. `_resolve_conflicts` (`receiver.py:260-264`).
5. Approval (`receiver.py:266-273`).
6. `session_dir.mkdir`, lalu buat `session_dir / root_name` bila ada, lalu setiap entri `directories` dengan `mkdir(parents=True, exist_ok=True)`. Semua di dalam blok try yang sekarang mencakup `receiver.py:275-280`. Kegagalan menghasilkan `REJECT` `RECEIVER_ERROR` sebelum `_create_session`, sehingga tidak ada baris sesi.
7. `_write_metadata`, `_create_session`, `_persist`, ACCEPT, `_receive_files` seperti sekarang.

- Setiap path direktori diperiksa `_is_inside(path, session_dir)` sebelum `mkdir` sebagai pengaman tambahan.
- Direktori dibuat dengan `mkdir(parents=True, exist_ok=True)` sehingga entri induk tidak perlu dikirim sender.
- Tidak pernah membuat symlink. Receiver hanya membuat direktori nyata.
- `directories` tidak pernah masuk `offer.files`, sehingga tidak masuk loop `_receive_files`, `_receive_one`, atau CHUNK/ACK.

### 4.4 Resume

- `_serve_resume` (`receiver.py:298-327`) membuat ulang `session_dir / root_name` dan setiap entri `directories` dengan `exist_ok=True` sebelum `_accept` dan `_receive_files`. Ini membuat direktori yang terhapus di antara sesi terbentuk kembali.
- Penanganan path yang sudah ada sebagai file atau symlink pada resume: tolak sebelum `mkdir`. Deteksi dengan `Path.is_symlink()` dan `Path.is_file()` pada setiap komponen `root_name` dan `directories`. Alasan: `mkdir(parents=True, exist_ok=True)` pada symlink ke direktori akan sukses dan menulis keluar `session_dir`. Pengaman `_is_inside` (`receiver.py:93`) memakai `resolve()` sehingga akan melihat target, tetapi direktori anak bisa sudah dibuat setelah symlink. Keputusan: tolak bila ditemukan komponen symlink pada jalur tersebut. Validasi containment `_is_inside` tidak cukup.
- Konsistensi path pada resume: bandingkan `relative_path` (default `name`) tiap file yang ditawarkan dengan `record.original_name` yang tersimpan. Tolak dengan `SESSION_MISMATCH` bila berbeda. Data lama: `original_name` berisi basename, sedangkan OFFER lama tidak punya `relative_path`, sehingga default `name` sama dengan `original_name` dan tetap cocok. Keputusan: perbandingan ini dilakukan tanpa perubahan skema database.
- `_serve_resume` tidak menyimpan `root_name`. Perubahan root pada resume tidak terdeteksi tanpa kolom baru. Keputusan: receiver tidak menambah kolom di Tahap 3; persistensi root dikerjakan sender lewat kolom nullable `root_name` pada `transfers` (keputusan Tahap 1 open question 4).

### 4.5 Konflik dan penamaan

- Duplikat path di dalam satu OFFER ditolak di `_parse_offer` (invariant bagian 3.2), jadi konflik di `_resolve_conflicts` tidak terpicu untuk duplikat.
- `_resolve_conflicts` tetap dipertahankan untuk kompatibilitas dan untuk sesi baru yang `session_dir`-nya sudah berisi (kondisi jarang). Kuncinya berpindah ke destination penuh.
- Penanganan `overwrite`, `rename`, `skip` tetap sama. `skip` tetap menolak seluruh offer (`receiver.py:384-385`).
- `_on_conflict` di Application menampilkan `name`; label destination sudah ada (`app.py:668`), jadi pengguna melihat path tujuan penuh.

### 4.6 Validasi path bersama

- Receiver wajib memvalidasi penuh sesuai bagian 3.2.
- Tahap 2 menyebut scanner juga perlu menolak entri yang melanggar aturan yang dipilih. Bila aturan validasi yang sama dipakai sender dan receiver, taruh di modul baru `src/transfer/path_rules.py`. Bila aturan hanya dipakai receiver, cukup di `receiver.py`.
- Kedua pilihan benar. Rekomendasi: modul bersama supaya aturan tidak ditulis dua kali, dengan catatan `docs/struktur-file.md` diperbarui saat file dibuat.
- Nama fungsi baru belum ada di kode. Semua nama fungsi di dokumen ini adalah usulan.

### 4.7 Output metadata dan approval

- `_write_metadata` (`receiver.py:221-235`) menulis `root_name` bila ada dan memakai `relative_path` bila ada, agar file metadata sesi sesuai struktur. Keputusan: teks dan payload diubah agar menampilkan `relative_path`.
- `Application._approve` (`src/app.py:632-663`) membangun daftar `files` dengan `f.name`. Keputusan: tambahkan `relative_path` bila ada supaya UI dan CLI menampilkan path.
- `Application._summarize` (`app.py:922-943`) sudah mengirim `original_name`. Dengan path relatif tersimpan di `original_name`, ringkasan menampilkan path. Tidak perlu perubahan struktur data.
- `_file_records` (`receiver.py:389-417`): ketika `_record_rejected` dipanggil untuk offer yang ditolak karena approval, gunakan `relative_path` sebagai `original_name` agar pencatatan offer diterima dan ditolak konsisten (keputusan Tahap 3 open question 15).

## 5. Dampak terhadap Storage dan Transfer State

### 5.1 Kesimpulan

Tidak ada perubahan skema database dan tidak ada perubahan state machine untuk receiver.

### 5.2 Per file

- Relative path disimpan di `original_name` lewat `_file_records` (`receiver.py:389-417`).
- Kolom `original_name` tidak punya CHECK format (`store.py:69`), dan validasi storage hanya `_require_text` (`store.py:148-151`).
- `final_name` tetap basename (`receiver.py:1058`). `list_transfer_history` memprioritaskan `final_name` (`store.py:1129`), sehingga history file selesai tetap menampilkan basename.
- File gagal, dibatalkan, atau dilewati menampilkan path relatif di history.
- `destination_path` tetap path penuh.

### 5.3 Root dan direktori

- Root dan direktori tidak perlu disimpan receiver. Resume menerima OFFER ulang dari sender yang berisi `root_name` dan `directories`, lalu membuat ulang direktori yang belum ada.
- Konsekuensi yang disadari: bila sender melakukan resume tanpa menyertakan `root_name` atau `directories`, receiver membuat layout datar atau tanpa direktori kosong. Persistensi di sender adalah dependency Tahap 2 dan Tahap 5.
- Bila di kemudian hari ada kebutuhan menampilkan root pada history atau mendeteksi perubahan root saat resume, kolom atau tabel baru diperlukan. Itu di luar cakupan Tahap 3.

### 5.4 State, checkpoint, dan resume

- Tidak ada state untuk direktori. Direktori bukan file, bukan `TransferFileRecord`, dan tidak punya transisi.
- Sesi dengan `files` kosong: `AwaitingApproval + Accept` lalu `QueueComplete` ke `Completed`, tanpa transisi baru (`state.py:78-80`, `state.py:101-104`).
- `.part` dan checkpoint tidak berubah.
- Resume memakai `session_dir` tersimpan (`receiver.py:319-320`) dan `part_path` datar yang sama (`receiver.py:392-396`, `receiver.py:481`).
- Sesi lama di DB (tanpa relative path, `original_name` basename) tetap kompatibel: OFFER lama tidak punya `relative_path`, default `name`, perbandingan di bagian 4.4 cocok.

### 5.5 Kompatibilitas data lama

- Tidak ada migrasi.
- `original_name` lama tetap dibaca apa adanya.
- `destination_path` lama tetap path penuh.
- Tidak ada query yang mengasumsikan `original_name` tidak berisi `/` (pemeriksaan apa pun tidak ditemukan di `store.py`).

## 6. Strategi Error Handling

| Kondisi | Titik deteksi | Perilaku | Pesan atau state |
|---|---|---|---|
| Metadata tipe atau struktur salah (misalnya `files[].size` hilang) | `validate` di `recv_message` (`protocol.py:164`) | `ProtocolError`, koneksi ditutup listener (`listener.py:114-116`) | Tidak ada REJECT, tidak ada sesi |
| Metadata semantik tidak valid (traversal, duplikat, nama salah) | `_parse_offer` (`receiver.py:329`) | `OfferValidationError` ditangkap di `_serve` (`receiver.py:241-245`) | `REJECT` reason `INVALID_OFFER`, tanpa sesi dan tanpa mkdir |
| Path traversal terdeteksi | `_validate_relative_path` di `_parse_offer` | Sama seperti di atas, ditambah `_is_inside` sebagai pengaman akhir | `REJECT` `INVALID_OFFER` |
| OFFER melebihi 32 KiB | `recv_message` (`protocol.py:158-159`) di receiver; pre-flight sender | Receiver menutup koneksi, tidak ada REJECT. Sender menolak lokal dengan `OfferTooLargeError` (Tahap 2) | Pesan jelas hanya di sisi sender. Lihat K1 |
| Direktori gagal dibuat pada sesi baru | `mkdir` root atau `directories` di `_serve` | Blok try `receiver.py:275-280` menangkap `OSError` | `REJECT` `RECEIVER_ERROR`, tanpa baris sesi. `session_dir` yang sudah dibuat tetap ada, sama seperti perilaku sekarang |
| Direktori gagal dibuat pada resume | `mkdir` di `_serve_resume` | `OSError` ditangkap, kirim REJECT | `REJECT` `RECEIVER_ERROR`, state sesi tersimpan tidak diubah, sender menerima penolakan |
| Path pada resume berupa symlink atau file | cek komponen di `_serve_resume` | Tolak sebelum `mkdir` | `REJECT` `RECEIVER_ERROR` atau `INVALID_OFFER` |
| File gagal ditulis (termasuk disk penuh) | `PartFileWriter.write_chunk` (`part_file.py:79-126`), ditangkap di `_receive_chunks` (`receiver.py:723-729`) | `writer.close`, `_fail`, lanjut ke decision | `FILE_FAILED` reason `FILE_ERROR`, file `Failed`, sesi `Failed`, `.part` tetap ada |
| Disk penuh saat `mkdir` atau tulis metadata | `_serve` blok `receiver.py:275-280` | Sama seperti direktori gagal dibuat | `REJECT` `RECEIVER_ERROR` |
| Disk penuh saat `os.replace` | `_verify_and_finalize` (`receiver.py:1044-1047`) | `_fail_verifying` | `FILE_FAILED` reason `FILE_ERROR`, state file `Failed` |
| Transfer dibatalkan di tengah proses | `_cancel_session` (`receiver.py:1149-1175`) | Sudah ada: part dihapus, file `Completed` dipertahankan, state sesi `Cancelled` | Direktori yang sudah dibuat dan file selesai tetap ada. Tidak ada pembersihan direktori |
| Koneksi terputus saat transfer | `_receive_chunks` menangkap socket error (`receiver.py:744-754`) | `_interrupt`, sesi dan file menjadi `Interrupted`, `.part` dipertahankan | Resume membuat ulang direktori yang hilang. Direktori yang sudah ada tetap |
| Sebagian direktori atau file sudah dibuat sebelum kegagalan | - | Tidak ada rollback. Artifact tetap di `session_dir` | Perilaku sama dengan transfer file biasa. Resume melanjutkan; cancel tidak menghapus direktori |

Catatan tambahan:

- `FILE_FAILED.reason` dibatasi tiga nilai (`protocol.py:58`). Keputusan: `FILE_ERROR` dan `RECEIVER_ERROR` dipertahankan pada wire protocol. Kode lokal tambahan di `last_error_code` (`store.py:230-235`) bersifat opsional untuk diagnosis internal.
- `REJECT` untuk OFFER tidak punya daftar reason terbatas, jadi `RECEIVER_ERROR` dan `INVALID_OFFER` yang sudah ada dapat dipakai.
- Keputusan: direktori yang sudah dibuat saat cancel atau gagal dibiarkan, sama seperti perilaku file biasa. Tidak ada cleanup yang berpotensi menghapus data yang sudah ada.

## 7. Testing Plan

Semua test memakai `FakeConnection` dan helper yang sudah ada di `tests/test_receiver.py` (`offer_header` `:171`, `offer_file` `:162`, `encode` `:249`, `read_all` `:260`, `assert_rejected` `:386`). Tambahan field pada helper dilakukan dengan parameter opsional.

### 7.1 Protocol, `tests/test_protocol.py`

- OFFER folder mode dengan `root_name`, `directories`, `relative_path` lolos `validate`.
- `root_name` bukan string atau string kosong ditolak.
- `directories` bukan list, berisi non-string, atau berisi string kosong ditolak.
- `relative_path` bukan string atau string kosong ditolak.
- `files` kosong tanpa `root_name` ditolak.
- `files` kosong dengan `root_name` diterima, termasuk tanpa `directories`.
- OFFER plain tanpa kunci baru tetap lolos, test lama `test_offer_requires_file_metadata` (`:127`) tetap lulus.
- Batas ukuran: header tepat di bawah `MAX_HEADER`, tepat sama dengan `MAX_HEADER`, dan `MAX_HEADER + 1`. Dua kasus pertama lolos `send_message` dan `recv_message`, kasus ketiga ditolak. Untuk mencapai ukuran tepat, gunakan kunci tambahan berisi padding karena `validate` menerima kunci tambahan, atau hitung dengan helper ukuran header Tahap 2.
- Verifikasi `PROTOCOL_VERSION` tetap 1: test `test_bad_version` (`:99`) tetap lulus.

### 7.2 Receiver parsing, `tests/test_receiver.py`

Kelas baru di samping `OfferTests` (`:413`):

- Folder offer membuat root dan menulis file di `session_dir / root / relative_path`.
- Nested directory dua atau tiga tingkat terbentuk.
- Direktori kosong terbentuk.
- Folder yang hanya berisi direktori kosong: `files` kosong, offer diterima, sesi berakhir `Completed`, direktori ada.
- Dua file dengan basename sama di subdirektori berbeda berhasil tanpa rename.
- Nama dengan spasi, unicode, `#`, `&`, `%` diterima.
- Path traversal dan bentuk terlarang ditolak dengan `INVALID_OFFER`, tanpa sesi dan tanpa direktori dibuat: `../x`, `a/../../x`, `/abs`, `C:/x`, `C:x`, `\\\\server\\share`, `a\\b`, `a//b`, `./a`, `a/./b`, `a/`, `a/\x00b`, string kosong, lone surrogate, segmen terakhir tidak sama dengan `name`, duplikat `relative_path`, path file sama dengan `directories`, prefix file `a` dan `a/b`, duplikat `directories`.
- `root_name` tidak valid ditolak: `../x`, `a/b`, `C:`, kosong, lone surrogate.
- Nama file dengan reserved name Windows ditolak untuk field baru (keputusan Tahap 1). Test mencakup reserved name dan batas panjang 255 karakter per komponen serta 1024 karakter total relative path.
- Kegagalan `mkdir` direktori root atau direktori kosong: `REJECT` `RECEIVER_ERROR`, `assert_no_session`.
- Kegagalan tulis metadata: sudah ada `test_storage_failure_while_persisting` (`:570`) sebagai pola.
- Kegagalan parent directory pada `_verify_and_finalize`: file `Failed`, `FILE_FAILED`, file lama tidak tertimpa.
- Symlink: receiver tidak membuat symlink. Struktur tujuan hanya direktori nyata dan file biasa.
- `_write_metadata` memuat root dan relative path bila diminta.
- Approval callback menerima `OfferFile` dengan `relative_path`.

### 7.3 Receiver resume, kelas `ResumeReconnectTests` (`:1286`)

Pakai `seed_incoming` (`:312`) yang diperluas untuk `original_name` berisi relative path.

- Resume folder: `root_name` dan `directories` dibuat ulang; file yang belum selesai dilanjutkan dari checkpoint.
- Direktori kosong yang hilang dibuat ulang.
- `relative_path` yang berbeda dari `original_name` tersimpan ditolak `SESSION_MISMATCH`.
- Sesi lama dengan `original_name` basename dan OFFER tanpa `relative_path` tetap resume dengan benar.
- Path pada resume berupa symlink ditolak sebelum `mkdir`.
- File `Completed` tetap dilewati seperti sekarang.

### 7.4 Lifecycle, `LifecycleTests` (`:1010`) dan `Cancel`

- Cancel di tengah folder: file selesai tetap ada, file pending menjadi `Cancelled`, `.part` dihapus, direktori tetap ada.
- Koneksi putus di tengah folder: state `Interrupted`, `.part` dipertahankan, direktori tetap ada.
- Skip dan retry pada folder mengikuti perilaku sekarang.

### 7.5 Integration dan kompatibilitas

- `tests/test_application_integration.py`: kirim folder end-to-end dengan `send_folder` Tahap 2 setelah keduanya diimplementasikan. Assert struktur tujuan identik dengan sumber.
- Transfer file tunggal dan multi-file: seluruh test lama harus lulus tanpa perubahan assertions.
- OFFER dari sender lama (tanpa kunci baru) lewat `_parse_offer`: perilaku tetap datar.
- OFFER folder ke parser lama sudah diuji di Tahap 1 melalui verifikasi read-only; tidak diulang di sini.

### 7.6 Lintas platform

- Test symlink di Windows perlu probe dan `unittest.skipTest` bila `os.symlink` gagal karena hak akses, sesuai Tahap 2 §2.6.
- Perbandingan path memakai `.as_posix()`, bukan literal separator Windows.
- Test batas `MAX_HEADER` memakai byte UTF-8, dan sebaiknya menyertakan satu kasus nama non-ASCII.
- Jalankan `python -m unittest discover -s tests -v` dengan interpreter proyek sebelum commit.

## 8. Dependency terhadap Tahap Sebelumnya

| Dependency | Sumber | Dampak ke Tahap 3 |
|---|---|---|
| Nama dan tipe field metadata | Tahap 1 §3.2 | Dasar validasi `protocol.py` dan `_parse_offer` |
| Aturan relative path dan invariant | Tahap 1 §3.3, §3.4 | Dasar `_validate_relative_path` dan pengecekan lintas entri |
| Aturan `files` kosong folder mode | Tahap 1 §3.2 | Perubahan di `protocol.py:80` dan `receiver.py:345` |
| Modul `folder_scan.py` dan pre-flight sender | Tahap 2 §2, §6 | Tidak diperlukan untuk unit test receiver. Diperlukan untuk integration test |
| Helper ukuran header `header_size` | Tahap 2 §6.1 | Bila sensor Tahap 2 membuatnya, dipakai test batas. Bila belum, test memakai `json.dumps` langsung |
| `OfferTooLargeError` di sender | Tahap 2 §6.2 | Pesan error jelas untuk OFFER besar ada di sender. Tahap 3 hanya memastikan receiver menolak di framing |
| Open question Tahap 1 (reserved name, panjang path, case-insensitive, root persistence) | Tahap 1 §7 | Mempengaruhi aturan validasi dan perilaku resume receiver |
| `path_rules.py` bersama sender dan receiver | Usulan Tahap 3 §4.6 | Bila dipilih, sender Tahap 2 mengimpornya juga |

Catatan koordinasi implementasi: `src/network/protocol.py` disentuh Tahap 2 (helper `header_size`) dan Tahap 3 (validasi field). Bila dua sesi mengerjakan file itu bersamaan, ada risiko konflik edit. Urutan yang disarankan di bagian 10 mengasumsikan satu sesi atau Tahap 3 dikerjakan setelah perubahan validasi disepakati.

## 9. Open Questions dan Risiko Implementasi

### Keputusan open question dari Tahap 1

Semua open question Tahap 1 sudah dijawab di `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md` bagian 7. Ringkasan yang dipakai Tahap 3:

1. Reserved name Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1` sampai `COM9`, `LPT1` sampai `LPT9`), karakter `: * ? " < > |`, titik atau spasi di akhir: ditolak universal untuk field baru. Validasi `name` pada plain mode tidak diubah.
2. Batas panjang path: 255 karakter per komponen dan 1024 karakter total relative path. Batas yang sama dipakai di validasi metadata dan receiver.
3. Folder mode ke peer lama: bukan urusan receiver. Sender membatalkan transfer bila ACCEPT tidak membawa sinyal kapabilitas `folder_layout`.
4. Persistensi `root_name`: kolom nullable pada `transfers` lewat ALTER TABLE terjaga. Receiver tidak menambah kolom di Tahap 3.
5. Persistensi direktori kosong: tabel `transfer_directories`. Receiver tidak memerlukannya.
6. Folder yang hanya berisi direktori kosong: diizinkan. `files` kosong sah selama metadata direktori valid.
7. Multi root dalam satu sesi: dibatasi satu folder root per sesi.
8. Tabrakan case-insensitive: dideteksi dengan normalisasi case-insensitive di receiver. Path yang bertabrakan ditolak sebelum transfer dimulai dengan pesan konflik yang jelas, tanpa rename otomatis.

Dampak ke Tahap 3: validasi path di `_parse_offer` menerapkan keputusan 1, 2, dan 8. Receiver tidak menambah skema database.

### Keputusan open question Tahap 3

9. Waktu pembuatan direktori: disetujui, seluruh struktur direktori dibuat sebelum ACCEPT dikirim. Jika gagal, gunakan jalur REJECT dengan alasan `RECEIVER_ERROR`, sehingga kegagalan filesystem diketahui sebelum pengiriman file dimulai.
10. Pemeriksaan konsistensi resume: disetujui, bandingkan `relative_path` dari metadata dengan `original_name` yang tersimpan. Tidak ada perubahan skema database.
11. Granularitas kode error: `FILE_ERROR` dan `RECEIVER_ERROR` dipertahankan pada wire protocol. Kode lokal tambahan di `last_error_code` opsional untuk diagnosis internal.
12. Cleanup direktori kosong: direktori yang sudah dibuat saat transfer dibatalkan atau gagal dibiarkan, sama dengan perilaku file biasa. Hindari cleanup yang berpotensi menghapus data yang sudah ada.
13. Symlink pada `session_dir` saat resume: ditolak bila ditemukan komponen symlink pada jalur tersebut. Validasi containment `_is_inside` tidak cukup untuk memastikan jalur bebas symlink.
14. `_write_metadata` dan approval: teks dan payload diubah agar menampilkan `relative_path`. Pengguna harus dapat mengidentifikasi file berdasarkan lokasi relatifnya, bukan hanya nama file.
15. `_file_records` untuk offer yang ditolak: gunakan `relative_path` sebagai `original_name` ketika `_record_rejected` dipanggil. Pencatatan offer yang diterima dan ditolak konsisten.

Catatan: pemilihan lokasi validator (`src/transfer/path_rules.py` bersama atau di `receiver.py` saja) belum diputuskan dan masih tercatat di §4.6 serta urutan pengerjaan item 2.

### Risiko implementasi

1. Validasi path yang tidak lengkap pada Windows. String berisi `C:` atau backslash dapat keluar dari `session_dir` saat digabung dengan `Path` bila validasi urutannya salah. Mitigasi: pecah dan validasi segmen sebelum operasi `Path`, tambah `_is_inside` sebagai pengaman.
2. `session_dir / relative_path` pada Windows memakai `Path`, yang menganggap beberapa bentuk string absolut. Validasi urutan mengatasi hal ini.
3. Case-insensitive collision di Windows dan macOS. Keputusan Tahap 1: ditolak sebelum transfer dimulai dengan pesan konflik yang jelas, tanpa rename otomatis.
4. Path lebih panjang dari batas Windows akan gagal di `mkdir` atau `os.replace`. Ditolak lebih awal oleh batas 255/1024 (keputusan Tahap 1 open question 2).
5. Kegagalan `mkdir` meninggalkan direktori parsial di `session_dir`. Perilaku ini sama dengan direktori sesi yang sudah ada; belum ada cleanup.
6. `_is_inside` memakai `resolve()`, yang mengikuti symlink. Untuk direktori baru, tidak ada symlink. Untuk resume, perlu cek komponen symlink seperti bagian 4.4.
7. Sender belum diimplementasikan. Integration test folder end-to-end baru bisa berjalan setelah Tahap 2 selesai. Unit test receiver tetap bisa jalan dengan OFFER buatan.
8. `src/network/protocol.py` disentuh dua tahap. Koordinasi edit diperlukan.
9. Sesi `files` kosong memakai jalur yang belum pernah diuji di production. Perlu test khusus (bagian 7.2) untuk memastikan `Transcript` `QueueComplete` dan `Completed` berjalan.
10. `original_name` berisi `/` memengaruhi tampilan history untuk file gagal. Ini perubahan kosmetik yang perlu disadari.

## 10. Urutan Pengerjaan yang Disarankan

1. Open question 1, 2, 8, 9, 10, 12, 13, 14, dan 15 sudah diputuskan. Putuskan lokasi validator (item 2) sebelum menulis validasi path.
2. Putuskan lokasi validator: modul `src/transfer/path_rules.py` bersama atau di `receiver.py` saja.
3. Ubah `src/network/protocol.py`: validasi tipe field opsional, aturan `files` kosong folder mode. Tambah test protokol termasuk batas ukuran.
4. Tambah helper validasi path dan `_parse_offer` di `src/transfer/receiver.py`: parsing field baru, validasi aturan dan invariant. Tambah test parsing di `tests/test_receiver.py`.
5. Ubah perhitungan destination, pembuatan direktori di `_serve`, dan pembuatan parent di `_verify_and_finalize`. Tambah test struktur dan kegagalan mkdir.
6. Ubah `_serve_resume`: recreate direktori idempoten, cek symlink, cek konsistensi `relative_path`. Tambah test resume.
7. Ubah metadata dan approval: `_write_metadata`, `src/app.py` `_approve` dan `_summarize`.
8. Pastikan seluruh test lama tetap lulus. Tambah kasus lifecycle cancel dan koneksi putus untuk folder.
9. Setelah Tahap 2 diimplementasikan, tambah integration test `send_folder` end-to-end.
10. Update `docs/struktur-file.md` bila `path_rules.py` dibuat.
11. Jalankan `python -m unittest discover -s tests -v` di env proyek.

## 11. Kriteria Penerimaan

Tahap 3 dinyatakan siap diimplementasikan bila:

1. Perubahan protocol (tipe field, aturan `files` kosong) dan validasi semantik path spesifik dan tidak ambigu.
2. Perilaku receiver untuk root, subdirektori, direktori kosong, dan path relatif terdefinisi.
3. Error handling setiap kondisi di bagian 6 punya perilaku yang jelas, termasuk batasan OFFER besar di sisi receiver.
4. Tidak ada perubahan skema database dan state machine, atau alasannya tercatat.
5. Rencana test mencakup protokol, parsing, struktur, resume, lifecycle, dan backward compatibility.
6. Semua open question di bagian 9 sudah diputuskan dan keputusannya tercatat.
7. Dependency ke Tahap 2 dan konflik edit `protocol.py` tercatat.
8. Tidak ada perubahan kode. Satu-satunya file yang dibuat adalah dokumen ini.
