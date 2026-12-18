# Tahap 1: Metadata dan Protocol Design

Status: planning only. Tidak ada kode yang diubah, dibuat, atau dihapus.
Branch: `fitur-folder`, basis `c574f45` dari `COW's-Branch`.
Sumber: pembacaan kode aktual di `src/` plus verifikasi runtime read-only dari root repo.

## 1. Current Implementation Findings

### 1.1 Serialisasi dan batas header

- `src/network/protocol.py:5` menetapkan `MAX_HEADER = 32 * 1024`.
- `send_message` (`protocol.py:144`) menyerialisasi dengan `json.dumps(header, separators=(",", ":"))`, lalu menolak `len(raw) > MAX_HEADER` dengan `ProtocolError("header too large")` (`protocol.py:150-152`).
- `recv_message` (`protocol.py:156`) menolak panjang header di luar `MAX_HEADER` dengan `ProtocolError("header length out of range")` (`protocol.py:158-159`).
- Ukuran yang dihitung adalah byte hasil `encode()` UTF-8, bukan jumlah karakter. Nama non-ASCII menambah byte.

Hasil ukur runtime, memakai serialisasi yang sama dan profil entri file nyata (file_id UUID, `name` 12 karakter, `relative_path` 3 segmen 10 karakter, plus `root_name` dan 20 entri `directories`):

| N file | byte header | byte per entri |
|---|---|---|
| 100 | 22534 | 225.3 |
| 150 | 33586 | 223.9 |
| 200 | 44623 | 223.1 |
| 300 | 66701 | 222.3 |

N=150 sudah melewati batas 32768. Untuk profil ini, batas praktis sekitar 145 entri file. `MAX_HEADER` terbaca 32768 dan pesan error persis `header too large`.

### 1.2 Struktur OFFER

- Sender membangun header di `_offer_header` (`src/transfer/sender.py:233`): `type`, `protocol_version`, `transfer_id`, `sender_device_id`, `receiver_device_id`, `files`. Setiap entri file berisi `file_id`, `name`, `size`, `sha256`.
- `REQUIRED_FIELDS["OFFER"]` (`protocol.py:31`) menetapkan empat field wajib: `transfer_id`, `sender_device_id`, `receiver_device_id`, `files`.
- `_validate_files` (`protocol.py:79`) mewajibkan `file_id`, `name`, `size`, `sha256` di setiap entri, menolak `files` kosong (`protocol.py:80`), dan memvalidasi tipe dasar.
- `validate` tidak memakai whitelist kunci. Kunci tambahan diterima.

Bukti runtime:

- OFFER dengan kunci `root_name`, `directories`, dan `relative_path` lolos `validate` (`EXTRA_KEYS_OK`).
- Entri direktori di dalam `files` gagal dengan `ProtocolError: file missing file_id`.

### 1.3 Validasi receiver

- `_parse_offer` (`src/transfer/receiver.py:329`) mewajibkan `files` tidak kosong (`receiver.py:345`), `file_id` unik dan UUID valid, `name` lewat `_validate_name`, `size` integer non negatif, `sha256` 64 karakter hex.
- `_validate_name` (`receiver.py:82`) menolak `.`, `..`, `/`, `\`, NUL, dan `Path(value).name != value`.
- `_parse_offer` hanya membaca kunci yang dikenal. Kunci lain diabaikan.

Bukti runtime:

- OFFER dengan `root_name`, `directories`, dan `relative_path` lolos `_parse_offer`, tetapi objek `Offer` hasilnya tidak memuat ketiga field tersebut.
- Entri direktori di `files` gagal dengan `OfferValidationError: file_id missing or duplicated`.
- `_validate_name` belum menolak reserved name Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1` sampai `COM9`, `LPT1` sampai `LPT9`) dan karakter `: * ? " < > |`, juga belum menolak titik atau spasi di akhir komponen.

### 1.4 Metadata file dan penyimpanan

- `OutgoingFile` (`sender.py:63`) berisi `file_id`, `path`, `name`, `size`, `sha256`, `mtime_ns`. Tidak ada path relatif.
- `prepare_files` (`sender.py:79`) menghitung fingerprint per path dan menolak daftar kosong (`sender.py:81-82`).
- `TransferFileRecord` (`src/storage/models.py:23`) berisi `original_name`, `final_name`, `source_path`, `destination_path`, `part_path`.
- Sender `_create_session` (`sender.py:251`) menyimpan `original_name=f.name` dan `source_path=str(path)` (`sender.py:267`, `sender.py:275`).
- Receiver `_file_records` (`receiver.py:389`) menyimpan `original_name=f.name` dan `part_path` datar `session_dir/(file_id + ".part")` (`receiver.py:392`).
- Skema `transfer_files` (`src/storage/store.py:65-92`): `original_name TEXT NOT NULL` tanpa CHECK format, `final_name`, `destination_path`, `source_path` nullable.
- `list_transfer_history` (`store.py:1078`) memakai `final_name or original_name` (`store.py:1129`) lalu `os.path.splitext` (`store.py:1130`).
- `_resume_files` (`sender.py:216`) mengisi `name=record.original_name` (`sender.py:226`). Jika `original_name` diisi path relatif, resume akan mengirim `name` berisi separator dan ditolak `_validate_name`.

### 1.5 Resolusi destination receiver

- `session_dir` dibentuk dari `base_dir / timestamp` di `_next_session_dir` (`receiver.py:209-219`) dan dibuat dengan `mkdir(parents=True, exist_ok=True)` (`receiver.py:276`).
- `_resolve_conflicts` (`receiver.py:374`) memakai `destination = session_dir / f.name`.
- `_resolve_destination` (`receiver.py:1072`) memakai `session_dir / name` dan rename `stem (n).ext` bila perlu.
- `_verify_and_finalize` (`receiver.py:1003`) memeriksa `_is_inside(destination, session_dir)` (`receiver.py:1039`) lalu `os.replace` (`receiver.py:1044`).
- `_is_inside` (`receiver.py:93`) memakai `Path.resolve().relative_to`.

### 1.6 Protocol version

- `PROTOCOL_VERSION = 1` (`protocol.py:7`). `validate` menolak versi selain 1 (`protocol.py:99-103`).
- `ACCEPT` hanya mewajibkan `transfer_id` (`protocol.py:32`). Kunci tambahan pada ACCEPT tidak ditolak.

## 2. Design Alternatives

### 2.1 Representasi metadata

| Alternatif | Isi | Kelebihan | Kekurangan | Putusan |
|---|---|---|---|---|
| A. Satu daftar `entries` dengan field `type` | File dan direktori bercampur | Satu iterasi | OFFER wajib punya `files` (`protocol.py:31`), dan validasi lama memperlakukan semua entri sebagai file. Terbukti gagal (`file missing file_id`) | Ditolak |
| B. Direktori sebagai entri file palsu | `size=0`, sha256 khusus, `type=dir` | Tidak perlu kunci baru | Bertentangan dengan keputusan 5, membuat file kosong, masuk antrean dan state, menyentuh history | Ditolak |
| C. Kunci opsional terpisah | `root_name`, `directories`, `relative_path` | Backward compatible, validasi lama tetap, entri direktori tidak masuk antrean | Ada tiga kunci baru | Rekomendasi |

### 2.2 Representasi root folder

| Alternatif | Kelebihan | Kekurangan | Putusan |
|---|---|---|---|
| `root_name` sebagai string satu komponen | Tidak ambigu, validasi sederhana, tidak bentrok dengan path | Root harus satu nama, tidak bisa multi root | Rekomendasi |
| Entri direktori dengan path kosong | Menyatukan dengan `directories` | Path kosong rawan disalahartikan sebagai session_dir | Ditolak |

### 2.3 Isi daftar direktori

| Alternatif | Kelebihan | Kekurangan | Putusan |
|---|---|---|---|
| Semua direktori | Sederhana di sisi sender | Memboroskan kuota 32 KiB | Ditolak |
| Hanya direktori tanpa file di subtree | Hemat kuota, receiver membuat parent dengan `parents=True` | Sender perlu menghitung subtree | Rekomendasi |

### 2.4 Penyimpanan path relatif

| Alternatif | Kelebihan | Kekurangan | Putusan |
|---|---|---|---|
| Kolom baru `relative_path` di `transfer_files` | Semantik eksplisit | Menambah migrasi ALTER | Ditunda |
| Pakai ulang `original_name` plus pemisahan basename saat resume | Tanpa migrasi, history tetap jalan | `_resume_files` wajib diubah (`sender.py:226`) | Rekomendasi |

## 3. Proposed Metadata Specification

### 3.1 Mode transfer

- Folder mode aktif bila `root_name` ada pada OFFER.
- Plain mode aktif bila `root_name` tidak ada. Semua aturan lama berlaku penuh.
- Sender hanya mengirim kunci baru pada folder mode. Transfer file tunggal dan multi-file tetap menghasilkan OFFER tanpa kunci baru.
- Satu folder root per sesi. Multi-file plain mode tetap boleh mengirim banyak file dalam satu sesi.

### 3.2 Field OFFER

| Field | Wajib | Tipe | Keterangan |
|---|---|---|---|
| `transfer_id` | Ya, tidak berubah | UUID string | Sama seperti sekarang |
| `sender_device_id` | Ya, tidak berubah | UUID string | Sama seperti sekarang |
| `receiver_device_id` | Ya, tidak berubah | UUID string | Sama seperti sekarang |
| `files` | Ya, aturan berubah | list objek | Boleh kosong hanya pada folder mode |
| `root_name` | Opsional | string | Satu komponen nama folder akar |
| `directories` | Opsional | list string | Path relatif direktori tanpa file. Boleh kosong |
| `files[].file_id` | Ya | UUID string | Sama seperti sekarang |
| `files[].name` | Ya | string | Tetap basename, divalidasi `_validate_name` |
| `files[].size` | Ya | integer >= 0 | Sama seperti sekarang |
| `files[].sha256` | Ya | 64 hex | Sama seperti sekarang |
| `files[].relative_path` | Opsional | string | Path relatif dari root, segmen terakhir sama dengan `name` |

Aturan `files` kosong:

- Plain mode: tetap ditolak, sesuai `protocol.py:80` dan `receiver.py:345`.
- Folder mode: diizinkan bila `root_name` ada. Ini perubahan aturan yang dibutuhkan untuk folder kosong dan folder yang hanya berisi subfolder kosong (keputusan 3).
- Receiver lama tetap menolak `files` kosong. Transfer folder kosong ke peer lama akan gagal, dan itu perlu dilaporkan dengan pesan jelas.

### 3.3 Aturan relative path

Berlaku untuk `relative_path`, setiap entri `directories`, dan `root_name` (khusus satu komponen).

1. String UTF-8.
2. Separator wire hanya `/`. Backslash ditolak, bukan dinormalisasi diam-diam di receiver.
3. Tanpa `/` di awal atau akhir.
4. Tanpa segmen kosong, jadi `//` dan path dengan segmen hampa ditolak.
5. Tanpa segmen `.` atau `..`.
6. Tanpa prefix drive letter (`X:`), tanpa UNC, tanpa bentuk absolut.
7. Tanpa NUL dan karakter kontrol di bawah 0x20.
8. Setiap segmen harus lolos aturan `_validate_name` (`receiver.py:82`): tidak kosong, bukan `.` atau `..`, tanpa separator, dan `Path(segmen).name == segmen`.
9. Segmen terakhir `relative_path` harus sama dengan `name`.
10. Unicode diizinkan. Lone surrogate ditolak karena gagal encode di Windows.
11. Panjang per komponen maksimal 255 karakter dan total relative path maksimal 1024 karakter. Batas yang sama dipakai di validasi metadata dan receiver.
12. Reserved name Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1` sampai `COM9`, `LPT1` sampai `LPT9`), karakter `: * ? " < > |`, serta titik atau spasi di akhir komponen ditolak universal untuk field baru. Validasi `name` pada plain mode tidak diubah.

### 3.4 Invariant lintas entri

- `file_id` unik, sudah ada di `receiver.py:348-361`.
- `relative_path` unik antar file setelah normalisasi.
- Tidak ada `relative_path` file yang sama dengan entri `directories`.
- Tidak ada satu `relative_path` file yang menjadi prefix segmen dari file lain, misalnya `a` dan `a/b`.
- Tidak ada entri `directories` duplikat.
- `root_name` tidak boleh kosong dan tidak boleh berisi separator.
- Tidak ada dua path (antar file, antar `directories`, atau antara file dan direktori) yang sama setelah normalisasi case-insensitive. Tabrakan ditolak sebelum transfer dimulai, tanpa rename otomatis.

### 3.5 Contoh metadata konseptual

```json
{
  "type": "OFFER",
  "protocol_version": 1,
  "transfer_id": "9ec6f93f-0c25-4566-af6e-d3d81b7ed42e",
  "sender_device_id": "3c5315dc-1566-40fc-b747-b045defd1061",
  "receiver_device_id": "933a4f13-015a-4982-bfdd-5a62d6d86fa0",
  "root_name": "Project",
  "directories": ["assets/empty", "src/nested/empty"],
  "files": [
    {
      "file_id": "0b6e5f7a-1111-4222-8333-444455556666",
      "name": "README.md",
      "size": 120,
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "relative_path": "README.md"
    },
    {
      "file_id": "1c7f6a8b-2222-4333-8444-555566667777",
      "name": "logo.png",
      "size": 4300,
      "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "relative_path": "assets/logo.png"
    }
  ]
}
```

Mapping di receiver:

- `README.md` menjadi `<receive_dir>/<timestamp>/Project/README.md`
- `assets/logo.png` menjadi `<receive_dir>/<timestamp>/Project/assets/logo.png`
- `assets/empty` dan `src/nested/empty` dibuat sebagai direktori kosong di bawah `Project`.

### 3.6 Yang tidak dikirim

- `mtime_ns` tetap hanya lokal di sender (`OutgoingFile.mtime_ns`).
- Permission, owner, dan atribut filesystem tidak dikirim.
- `.part` tetap datar di `session_dir` dengan nama `file_id + ".part"`, tidak berubah.

## 4. Protocol Changes

### 4.1 `validate` dan `_validate_files`

- Tambah pengecekan tipe untuk `root_name` (string), `directories` (list string), dan `relative_path` (string) bila ada.
- Field wajib tidak berubah.
- Aturan `files` kosong dipindah ke pengecekan lintas field: tolak bila `root_name` tidak ada, izinkan bila ada.
- Jangan mengubah `MAX_HEADER`.

### 4.2 Validasi receiver

- `_parse_offer` memvalidasi seluruh aturan 3.3 dan invariant 3.4, tidak hanya mengandalkan sender.
- Pelanggaran menghasilkan `OfferValidationError`, lalu REJECT dengan alasan `INVALID_OFFER` sesuai alur `receiver.py:241-245`.
- `_resolve_conflicts` memakai `session_dir / root_name / relative_path` sebagai kunci konflik.
- `_resolve_destination` dan `_verify_and_finalize` membuat parent directory sebelum `os.replace`, dan tetap memakai `_is_inside` sebagai pengaman terakhir.
- Tabrakan case-insensitive dideteksi di `_parse_offer` sebelum sesi dibuat. Pelanggaran ditolak dengan REJECT dan pesan konflik yang jelas, tanpa rename otomatis.

### 4.3 Penanganan batas header

- Ukur ukuran dengan serialisasi yang sama persis dengan `send_message` (`protocol.py:150-152`), terhadap header final yang akan dikirim.
- Lakukan pre-flight di `Sender.send` sebelum `_create_session` (`sender.py:149-155`). Saat ini sesi dibuat lebih dulu, lalu `send_message` di `sender.py:179` bisa gagal `ProtocolError("header too large")` dan meninggalkan sesi berstatus `AwaitingApproval`.
- Error yang diusulkan: exception sender baru, nama diusulkan `OfferTooLargeError`, membawa `actual_bytes`, `limit_bytes`, `file_count`, `directory_count`. Application memetakannya menjadi pesan yang menyebut batas, ukuran aktual, jumlah file, jumlah direktori, dan saran memisahkan folder.
- Tanpa batching dan tanpa mengubah 32 KiB.
- Tanpa batas jumlah entri terpisah. Batas ukuran header sudah menjadi batas efektif. Pada profil uji, sekitar 145 entri file.
- Receiver tetap menolak header di atas batas lewat `recv_message`. Sender tidak boleh sampai mengirim header sebesar itu karena pre-flight.

### 4.4 Backward compatibility

| Skenario | Hasil | Dasar |
|---|---|---|
| Sender lama ke receiver baru | Tidak ada kunci baru, `relative_path` default ke `name`, `root_name` tidak ada. Perilaku sama dengan sekarang | `_parse_offer` hanya membaca kunci dikenal (`receiver.py:329-372`) |
| Sender baru plain mode ke receiver lama | Sender tidak mengirim kunci baru, OFFER identik secara semantik | Keputusan desain 3.1 |
| Sender baru folder mode ke receiver lama | Receiver tidak mengirim sinyal kapabilitas folder di ACCEPT. Sender membatalkan transfer dengan pesan jelas sebelum chunk dikirim | Keputusan open question 3 |
| Multi-file lama | Tidak berubah | Tidak ada kunci baru pada plain mode |
| Kenaikan `PROTOCOL_VERSION` | Tidak dipakai. `validate` menolak versi selain 1 (`protocol.py:99-103`), jadi kenaikan versi akan memutus peer lama | Kode |

Catatan: receiver lama mengabaikan kunci tambahan. Sender baru memeriksa sinyal kapabilitas di ACCEPT sebelum mengirim chunk dan membatalkan folder transfer dengan pesan jelas bila sinyal tidak ada.

### 4.5 Sinyal kapabilitas folder (keputusan)

- Receiver baru menambahkan field opsional pada ACCEPT, misalnya `folder_layout: true`.
- Sender baru memeriksa field ini pada ACCEPT sebelum mengirim chunk.
- Bila field tidak ada atau false, sender membatalkan folder transfer dengan pesan jelas. Struktur direktori tidak boleh hilang secara senyap.
- Menambah field pada ACCEPT aman karena `validate` tidak memakai whitelist.
- `PROTOCOL_VERSION` tetap 1.

## 5. Storage Impact

### 5.1 Path relatif pada file

Rekomendasi: simpan path relatif di `original_name` tanpa kolom baru.

Dasar:

- `original_name` tidak punya CHECK format (`store.py:69`).
- `_require_text` hanya menolak string kosong (`store.py:148-151`).
- History memakai `final_name or original_name` (`store.py:1129`), dan `final_name` tetap basename hasil `destination.name` (`receiver.py:1058`). Transfer yang selesai tetap tampil dengan basename di history.
- `os.path.splitext` tetap menghasilkan ekstensi yang benar untuk path relatif (`store.py:1130`).

Konsekuensi yang harus ditangani:

- `_resume_files` (`sender.py:216-231`) wajib memisahkan basename dari `original_name`, misalnya lewat `Path(original_name).name`, agar `name` yang dikirim ulang tidak berisi separator.
- Baris history untuk file gagal atau dibatalkan akan menampilkan path relatif, bukan basename.
- `_summarize` (`src/app.py:932-942`) ikut menampilkan `original_name` berisi path relatif.

### 5.2 Nama root

`root_name` perlu disimpan agar resume mengirim struktur yang sama. Sender membangun ulang OFFER dari DB di `_resume_files`, dan tanpa root tersimpan, resume akan menulis file tanpa root.

Pilihan:

| Pilihan | Dampak |
|---|---|
| Kolom nullable `root_name` pada `transfers` lewat ALTER terjaga | Butuh cek `PRAGMA table_info` sebelum `ALTER TABLE`. DB lama mendapat NULL dan berperilaku seperti sekarang |
| Tabel baru `transfer_roots(transfer_id PRIMARY KEY, root_name)` | Tanpa ALTER, cukup `CREATE TABLE IF NOT EXISTS`, tetapi menambah satu join |

Keputusan: kolom nullable `root_name` pada `transfers` lewat ALTER TABLE terjaga. Sebelum ALTER, cek `PRAGMA table_info`. DB lama mendapat NULL dan berperilaku seperti sekarang.

### 5.3 Direktori kosong

Direktori kosong tidak punya entri file, jadi tidak tersimpan lewat `transfer_files`. Untuk resume, struktur ini perlu disimpan.

Rekomendasi: tabel baru `transfer_directories(transfer_id TEXT, relative_path TEXT, PRIMARY KEY(transfer_id, relative_path), FOREIGN KEY(transfer_id) REFERENCES transfers(transfer_id))`, dibuat dengan `CREATE TABLE IF NOT EXISTS` di `_SCHEMA` (`store.py:38`). Tidak perlu ALTER dan tidak perlu versi skema baru.

Keputusan: tabel `transfer_directories` dipakai. Direktori kosong harus tetap dapat direkonstruksi setelah resume.

### 5.4 Dampak resume

- Sender: `_resume_files` (`sender.py:216`) perlu mengembalikan `root_name` dan daftar direktori dari storage, lalu `_offer_header` (`sender.py:233`) memasukkannya ke OFFER.
- Receiver: `_serve_resume` (`receiver.py:298`) memakai `session_dir` tersimpan dan membandingkan `size` serta `sha256`. Destination dibangun ulang dari OFFER, jadi `root_name` dan `relative_path` harus tersedia pada resume. Pembuatan direktori harus idempoten (`exist_ok=True`).
- State machine tidak berubah. Direktori bukan entitas state.

### 5.5 History

- File selesai: `final_name` basename, tampilan history tidak berubah.
- File gagal, dibatalkan, atau dilewati: `final_name` NULL, sehingga `original_name` berisi path relatif tampil di history. Ini perubahan tampilan yang perlu disadari.

## 6. Implementation Checklist

Pekerjaan tahap implementasi berikutnya. Nama fungsi baru ditandai sebagai diusulkan.

1. `src/network/protocol.py`
   - Perluas `_validate_files` dan `validate` dengan `root_name`, `directories`, `relative_path`.
   - Longgarkan aturan `files` kosong khusus folder mode.
   - Jangan ubah `MAX_HEADER` dan `PROTOCOL_VERSION`.
2. `src/transfer/folder_scan.py` (baru, diusulkan)
   - Scan folder dengan `os.walk(root, followlinks=False)`.
   - Lewati symlink secara eksplisit untuk file dan direktori, karena `os.walk` tetap menampilkan symlink di daftar.
   - Hanya ambil regular file, urutkan hasil, kumpulkan direktori tanpa file di subtree.
   - Tangani file yang hilang atau berubah selama scan dengan error jelas sebelum sesi dibuat.
3. `src/transfer/sender.py`
   - Tambah `relative_path` pada `OutgoingFile` (`sender.py:63`).
   - `prepare_files` (`sender.py:79`) menerima hasil scan folder.
   - `_offer_header` (`sender.py:233`) menyertakan kunci baru hanya pada folder mode.
   - Pre-flight ukuran header sebelum `_create_session` (`sender.py:149`), dengan exception baru.
   - Periksa sinyal `folder_layout` pada ACCEPT. Batalkan folder mode bila peer tidak mengirim sinyal.
   - `_create_session` menyimpan path relatif di `original_name` dan menyimpan `root_name` serta direktori.
   - `_resume_files` (`sender.py:216`) memisahkan basename dari `original_name`.
4. `src/transfer/receiver.py`
   - Tambah `relative_path` pada `OfferFile` (`receiver.py:43`), tambah `root_name` dan `directories` pada `Offer` (`receiver.py:51`).
   - Validasi penuh di `_parse_offer` (`receiver.py:329`), termasuk aturan 3.3 dan invariant 3.4.
   - Validasi tabrakan case-insensitive, batas panjang 255/1024, dan reserved name pada field baru.
   - `_resolve_conflicts` (`receiver.py:374`), `_resolve_destination` (`receiver.py:1072`), `_verify_and_finalize` (`receiver.py:1003`) memakai path relatif dan membuat parent directory.
   - `_file_records` (`receiver.py:389`) menyimpan path relatif di `original_name`.
   - `_serve_resume` (`receiver.py:298`) memakai metadata yang sama.
   - `_write_metadata` (`receiver.py:221`) menulis path relatif agar metadata sesi informatif.
5. `src/storage/models.py` dan `src/storage/store.py`
   - Tambah kolom nullable `root_name` pada `transfers` (`TransferRecord`) lewat ALTER TABLE terjaga.
   - Tambah tabel `transfer_directories` dan accessor-nya.
   - Jalankan ALTER TABLE terjaga saat inisialisasi skema dengan cek `PRAGMA table_info`.
6. `src/app.py`
   - `send_files` (`app.py:327`) menerima direktori, bukan hanya `os.path.isfile` (`app.py:340`). Jalankan `_is_within_any` pada root folder.
   - Petakan error ukuran header ke pesan jelas.
7. `src/picker.py`, `src/cli.py`, `src/tui/app.py` (dependency tahap berikutnya)
   - Pilihan folder sumber memakai `pick_directory` (`picker.py:14`).
   - CLI dan TUI menerima direktori pada perintah `send`.
8. `tests/`
   - Validasi protocol untuk kunci baru dan `files` kosong pada folder mode.
   - Penolakan traversal, absolute path, drive letter, `..`, dan segmen kosong.
   - Invariant lintas entri.
   - Batas ukuran header dan pesan error.
   - Backward compatibility: OFFER lama tanpa kunci baru, OFFER baru ke parser lama.
   - Resume folder dengan root dan direktori kosong.
9. `docs/struktur-file.md`
   - Tambah `src/transfer/folder_scan.py` saat file itu dibuat, sesuai aturan repo.

## 7. Risks & Open Questions

### Risiko teknis

1. Perubahan `_resume_files` (`sender.py:226`) wajib. Tanpa pemisahan basename, resume folder mengirim `name` berisi separator dan ditolak `_validate_name`.
2. Folder mode ke peer lama: receiver lama mengabaikan kunci tambahan. Mitigasi: sender memeriksa sinyal kapabilitas di ACCEPT dan membatalkan bila tidak didukung.
3. `os.walk` tetap menampilkan symlink. Tanpa filter eksplisit, symlink ke file di luar folder ikut terkirim.
4. Ukuran header bergantung pada byte UTF-8. Nama non-ASCII memperbesar entri dan menurunkan jumlah file yang muat.
5. Pembuatan direktori bisa gagal karena permission atau nama tidak valid di platform penerima.

### Keputusan open question

Semua open question di bawah sudah dijawab. Tidak ada implementasi yang dijalankan.

1. Reserved name Windows: ditolak universal untuk field baru. Validasi `name` pada plain mode tidak diubah.
2. Batas panjang path: 255 karakter per komponen dan 1024 karakter total relative path. Batas yang sama dipakai di validasi metadata dan receiver.
3. Folder mode ke peer lama: transfer dibatalkan dengan pesan jelas bila peer tidak mendukung folder mode. Sender memakai sinyal kapabilitas di ACCEPT.
4. Persistensi `root_name`: kolom nullable pada `transfers` lewat ALTER TABLE terjaga.
5. Persistensi direktori kosong: tabel `transfer_directories`.
6. Folder yang hanya berisi direktori kosong: diizinkan. Folder mode boleh memiliki `files` kosong selama metadata direktori valid.
7. Multi root dalam satu sesi: dibatasi satu folder root per sesi. Multi-file plain tetap boleh.
8. Tabrakan case-insensitive: dideteksi dengan normalisasi case-insensitive di receiver. Path yang bertabrakan ditolak sebelum transfer dimulai dengan pesan konflik yang jelas, tanpa rename otomatis.

### Verifikasi yang belum dilakukan

- Perilaku filesystem Windows nyata untuk reserved name, panjang path, dan case-insensitive collision.
- Transfer folder lewat LAN fisik. Semua verifikasi tahap ini hanya menjalankan kode lokal.

## 8. Acceptance Criteria

Tahap 1 dianggap selesai bila:

1. Kontrak metadata (field wajib, field opsional, mode folder, aturan `files` kosong) disetujui.
2. Aturan relative path dan invariant lintas entri tertulis dan disetujui.
3. Metode ukur header, lokasi pre-flight, dan teks error disetujui.
4. Matriks backward compatibility disetujui, termasuk keputusan untuk peer lama.
5. Keputusan storage (`original_name` untuk path relatif, penyimpanan `root_name`, penyimpanan direktori kosong) disetujui.
6. Semua open question di bagian 7 punya keputusan atau ditandai sengaja ditunda.
7. Tidak ada perubahan kode selain penambahan dokumen planning ini.

## Catatan Penamaan

Path yang diminta memakai pola `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md`, sementara plan lain memakai pola `plans/5-transfer-lifescycle/1-tahap1-....md` tanpa `#`. Dokumen ini mengikuti path yang diminta. Tidak ada plan lain yang diubah.
