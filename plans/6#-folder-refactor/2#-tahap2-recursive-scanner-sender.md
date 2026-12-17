# Tahap 2: Recursive Scanner dan Sender Planning

Status: planning only. Tidak ada kode yang diubah, dibuat, atau dihapus.
Basis: pembacaan kode aktual di `src/` dan `tests/`, serta dokumen Tahap 1 `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md`.
Dependency: dokumen Tahap 1 tersedia dan dipakai sebagai spesifikasi metadata. Keputusan storage dan receiver Tahap 1 masih berupa open question, sehingga bagian yang bergantung pada keduanya ditandai sebagai dependency.

## 1. Temuan Implementasi Aktual

### 1.1 Alur sender saat ini
- `Sender.send` (`src/transfer/sender.py:134`) menerima `paths`, memanggil `prepare_files` (`sender.py:79`), membuat `transfer_id` uuid4 (`sender.py:147`), lalu `_create_session` (`sender.py:149-155`).
- `prepare_files` (`sender.py:79-97`) melakukan iterasi path, memanggil `source_fingerprint` per path, lalu membangun `OutgoingFile` (`sender.py:63`) dengan field `file_id`, `path`, `name`, `size`, `sha256`, `mtime_ns`. Tidak ada field path relatif. `file_id` dibuat dengan `uuid.uuid4()` di `sender.py:89`.
- `source_fingerprint` (`src/file_integrity.py:83`) menggabungkan `os.stat` lewat `_stat_source` (`file_integrity.py:64`) dan `sha256_file` (`file_integrity.py:73`) yang memakai `hashlib.file_digest`. `read_chunk` (`file_integrity.py:114`) membaca potongan dengan `CHUNK_SIZE = 1_048_576` (`file_integrity.py:5`).
- `_create_session` (`sender.py:251-294`) menyimpan satu `TransferFileRecord` per file dengan `original_name=f.name` (`sender.py:267`) dan `source_path=str(f.path)` (`sender.py:275`). `TransferRecord` (`src/storage/models.py:7`) tidak memiliki `root_name`.
- Setelah koneksi, `send` mengirim `self._offer_header(...)` lewat `send_message` (`sender.py:179-184`). `_offer_header` (`sender.py:233-249`) hanya menghasilkan field `type`, `protocol_version`, `transfer_id`, `sender_device_id`, `receiver_device_id`, `files`. Tiap entri `files` berisi `file_id`, `name`, `size`, `sha256`.
- `_handle_offer_response` (`sender.py:296`) mengolah ACCEPT, REJECT, CANCEL. Loop per file ada di `sender.py:196-206`, memanggil `_send_file` (`sender.py:322`) yang memvalidasi sumber dengan `validate_source` (`sender.py:327-332`) sebelum `_send_chunks` (`sender.py:485`).
- Tidak ada konsep direktori di sender. Tidak ada entri direktori yang masuk ke CHUNK, ACK, COMPLETE, maupun state machine (`src/transfer/state.py`).

### 1.2 Validasi sumber dan allowlist yang ada
- `Application.send_files` (`src/app.py:327`) menolak path yang bukan `os.path.isfile` (`app.py:340`). Artinya direktori saat ini ditolak.
- `_is_within_any` (`src/app.py:56-65`) membandingkan `os.path.normcase(os.path.realpath(path))` dengan tiap root hasil `_normalize_allowed_dirs` (`app.py:50-53`), memakai `os.path.commonpath`. `send_files` memanggilnya di `app.py:343-349`.
- `src/picker.py`: `pick_files` (`picker.py:1`) mengembalikan daftar file. `pick_directory` (`picker.py:14`) sudah ada, tetapi dipakai untuk memilih direktori tujuan, bukan sumber: `src/cli.py:126-130` (`dest --pick`) dan `src/tui/app.py:67-69`. Belum ada pemilih folder sumber untuk pengiriman.
- `_send_worker` (`src/app.py:454-519`) membuat `Sender` (`app.py:468`), memanggil `sender.send` (`app.py:475-483`), dan menyimpan error ke `self._last_error` (`app.py:497`) serta memancarkan event `transfer_finished` (`app.py:511-518`). Kanal ini sudah dipakai CLI dan TUI untuk menampilkan error.

### 1.3 Protokol dan batas header
- `MAX_HEADER = 32 * 1024` (`src/network/protocol.py:5`). `send_message` (`protocol.py:144-153`) memanggil `validate`, menolak payload pada pesan kontrol, lalu menyerialisasi dengan `json.dumps(header, separators=(",", ":")).encode()` (`protocol.py:150`) dan menolak `len(raw) > MAX_HEADER` (`protocol.py:151-152`).
- `recv_message` (`protocol.py:156-159`) menolak panjang header di luar rentang.
- `_validate_files` (`protocol.py:79-93`) menolak `files` kosong dan mewajibkan `file_id`, `name`, `size`, `sha256`. `validate` (`protocol.py:96-131`) tidak memakai whitelist kunci, sehingga kunci tambahan diterima.
- Belum ada fungsi pembantu untuk mengukur ukuran header tanpa mengirim. Pengukuran saat ini hanya ada di dalam `send_message`.

### 1.4 Receiver dan storage
- `OfferFile` (`src/transfer/receiver.py:43`) dan `Offer` (`receiver.py:51`) tidak memiliki field `root_name`, `directories`, atau `relative_path`. `_parse_offer` (`receiver.py:329-372`) hanya membaca kunci yang dikenal dan menolak `files` kosong (`receiver.py:345-346`).
- `_validate_name` (`receiver.py:82-90`) menolak `.`, `..`, separator `/` dan `\`, serta NUL. Belum menolak reserved name Windows dan karakter `: * ? " < > |`.
- `_resolve_conflicts` (`receiver.py:374-387`) memakai `session_dir / f.name`, jadi masih datar. `_is_inside` (`receiver.py:93-98`) tetap dipakai sebagai pengaman akhir di `_verify_and_finalize`.
- `TransferFileRecord` (`src/storage/models.py:23-42`) tidak memiliki kolom path relatif. `_resume_files` (`sender.py:216-231`) membangun ulang `name` dari `record.original_name` (`sender.py:225`), sehingga mengisi `original_name` dengan path relatif akan ditolak `_validate_name` bila belum ada perubahan di `sender.py:226` dan receiver.

### 1.5 Test yang sudah ada
- `tests/test_sender.py` mengimpor `prepare_files` (`test_sender.py:33`) dan memakainya di beberapa tempat (`test_sender.py:355`, `:649`, `:856`, `:898`, `:933`, `:968`, `:1018`). Helper `accept_offer`, `ack_chunk`, `ack_complete` ada di `test_sender.py:41-77`.
- `tests/test_protocol.py:121` menguji header kelebihan ukuran; `tests/test_protocol.py:127` menguji kewajiban metadata file.
- `tests/test_app.py:1536-1545` menguji penolakan path di luar allowlist dan fungsi `_is_within_any`.
- `tests/test_application_integration.py` menjalankan Application, Sender, dan Receiver nyata lewat loopback, dengan helper `file_entry` (`test_application_integration.py:43-49`) yang belum memiliki `relative_path`.

### 1.6 Ketidaksesuaian dengan spesifikasi Tahap 1
- Spesifikasi Tahap 1 §3.2 mengizinkan `files` kosong pada folder mode. Implementasi aktual menolaknya di `protocol.py:80` dan `receiver.py:345`. Ini dependency untuk tahap protokol dan receiver, bukan pekerjaan scanner.
- Spesifikasi Tahap 1 §3.2 menambah `root_name`, `directories`, dan `files[].relative_path`. Ketiganya belum ada di `sender.py:233`, `receiver.py:43`, dan `receiver.py:51`.
- Tahap 1 §6 mengusulkan modul baru `src/transfer/folder_scan.py`. Modul ini belum ada di repo. Nama tersebut dipakai sebagai rujukan rencana, bukan klaim implementasi.
- Tahap 1 §5 dan bagian 7 sudah memuat keputusan untuk persistensi `root_name`, direktori kosong saat resume, reserved name Windows, batas panjang path, dan perilaku terhadap peer lama. Scanner mengikuti keputusan tersebut saat menolak entri yang tidak valid dan saat membangun metadata final.

## 2. Rancangan Recursive Scanner

### 2.1 Lokasi dan bentuk
Modul baru `src/transfer/folder_scan.py` sesuai usulan Tahap 1 §6. Tidak ada framework scanner baru. Modul ini hanya menghasilkan data dan tidak menyentuh socket, storage, maupun state machine.

### 2.2 Input dan traversal
- Fungsi yang diusulkan menerima satu root directory, misalnya `scan_folder(root)`.
- Root harus `Path(root).is_dir()` dan bukan symlink. Root yang hilang, bukan direktori, atau berupa symlink ditolak sebelum traversal.
- Traversal memakai `os.walk(root, topdown=True, followlinks=False)`. `followlinks=False` mencegah penelusuran masuk ke direktori symlink, sehingga siklus tidak terbentuk.
- `os.walk` tetap mencantumkan symlink pada `dirnames` dan `filenames`. Filter eksplisit memakai `Path(...).is_symlink()` wajib dilakukan pada kedua daftar. Menghapus nama symlink dari `dirnames` secara in-place juga mencegah `os.walk` melihatnya lagi.
- Untuk membedakan file biasa dari file khusus, gunakan `stat.S_ISREG(os.lstat(path).st_mode)`. `lstat` tidak mengikuti target.
- `onerror` dari `os.walk` dipasang agar direktori yang gagal dibaca menghasilkan error, bukan dilewati diam-diam. Perilaku default `os.walk` adalah mengabaikan error `scandir`.

### 2.3 Relative path dan root
- Path relatif dihitung dengan `Path(dirpath).relative_to(root)` untuk direktori dan `(Path(dirpath) / name).relative_to(root)` untuk file, lalu diubah ke wire format dengan `.as_posix()`.
- `root_name` diambil dari `root.name`, satu komponen, dan harus lolos `Path(root_name).name == root_name`.
- Root tidak dimasukkan ke daftar `directories`; root diwakili oleh `root_name`.
- Semua segmen path relatif harus memenuhi aturan Tahap 1 §3.3. Scanner membangun path dari filesystem nyata, sehingga separator absolut dan drive letter tidak muncul, tetapi tetap perlu menolak segmen yang bertentangan dengan `_validate_name` (`receiver.py:82`) dan aturan yang masih terbuka di Tahap 1 §7.

### 2.4 Daftar direktori
- Kumpulkan semua direktori hasil traversal.
- Bangun himpunan direktori yang menjadi induk dari file mana pun, termasuk seluruh leluhur.
- `directories` adalah direktori hasil traversal yang tidak termasuk himpunan tersebut. Dengan ini, folder kosong dan folder yang hanya berisi subfolder kosong tetap masuk, sedangkan folder yang berisi file tidak dikirim sebagai entri direktori. Ini mengikuti rekomendasi Tahap 1 §2.3 dan menghemat kuota 32 KiB.
- Urutan `directories` dan `files` diurutkan lexicographically berdasarkan path relatif supaya deterministik. Urutan `files` menjadi urutan OFFER dan urutan pengiriman, karena `sender.py:196` mengirim sesuai indeks daftar.

### 2.5 Penanganan symlink
- Symlink ke file: terdeteksi oleh `Path.is_symlink()`, dilewati, tidak dihitung sebagai file.
- Symlink ke direktori: terdeteksi oleh `is_symlink()`, dilewati, dan dihapus dari `dirnames` sebelum `os.walk` melanjutkan.
- Symlink ke parent: tidak diikuti karena `followlinks=False` dan filter eksplisit. Tidak perlu membandingkan target dengan root.
- Symlink ke lokasi di luar root: tidak diikuti dengan alasan yang sama. Tidak ada pemanggilan `resolve()` pada target symlink, sehingga target tidak pernah dibaca.
- Root berupa symlink ditolak. Tanpa ini, `_is_within_any` (`app.py:56`) yang memakai `realpath` bisa menerima root yang secara tampilan berada di luar allowlist.

### 2.6 Pengujian lintas platform
- Di Linux, `os.symlink` tersedia tanpa hak khusus, sehingga kasus symlink dapat dibuat langsung di test.
- Di Windows, pembuatan symlink memerlukan Developer Mode atau hak administrator. Test yang membuat symlink perlu probe sekali dengan `os.symlink` dan `unittest.skipTest` bila gagal dengan `OSError` atau `PermissionError`.
- `junction` Windows bukan selalu terdeteksi sebagai symlink oleh `Path.is_symlink()` pada semua versi Python. Ini dicatat sebagai risiko dan open question, bukan dianggap teratasi.
- Test tidak bergantung pada huruf drive atau pemisah Windows. Semua perbandingan memakai `.as_posix()`.

## 3. Pembuatan Metadata

### 3.1 Pemetaan hasil scan
| Field Tahap 1 | Sumber aktual | Catatan |
|---|---|---|
| `root_name` | `root.name` | Satu komponen, divalidasi |
| `files[].file_id` | `uuid.uuid4()` di `sender.py:89` | Generator tidak diubah |
| `files[].name` | `path.name` | Tetap basename, lolos `_validate_name` |
| `files[].size` | `SourceFingerprint.file_size` dari `source_fingerprint` | `file_integrity.py:83` |
| `files[].sha256` | `SourceFingerprint.sha256` | `file_integrity.py:83` |
| `files[].relative_path` | path relatif hasil scan, `.as_posix()` | Segmen terakhir sama dengan `name` |
| `directories` | direktori tanpa file di subtree | Diurutkan |

### 3.2 Perhitungan ukuran dan jumlah
- Scanner menghasilkan jumlah file dan jumlah direktori dari panjang daftar. Kedua angka dipakai pesan error saat header terlalu besar, sesuai usulan Tahap 1 §4.3.
- Scanner tidak membuat struktur metadata baru. Field tambahan di luar spesifikasi Tahap 1 §3.2 dilarang.
- Entitas direktori tidak pernah menjadi `OutgoingFile`, sehingga tidak masuk state machine, tidak menerima `file_id`, dan tidak masuk antrean CHUNK maupun ACK.

### 3.3 Urutan dan invariant
- `files` diurutkan berdasarkan `relative_path`. `directories` diurutkan dengan cara yang sama.
- Invariant Tahap 1 §3.4 dipenuhi oleh konstruksi scanner: `file_id` unik dari uuid4, path relatif unik karena berasal dari path filesystem yang berbeda, tidak ada path file yang sama dengan entri direktori karena direktori dengan file tidak dimasukkan, dan tidak ada duplikat direktori.
- Invariant yang terkait reserved name Windows dan batas panjang path mengikuti keputusan Tahap 1 §7: reserved name ditolak universal untuk field baru dan batasnya 255 karakter per komponen serta 1024 karakter total relative path. Scanner wajib menolak entri yang melanggar kedua aturan itu sebelum sesi dibuat.

## 4. Integrasi Sender

### 4.1 Pendekatan paling sederhana
- `prepare_files` (`sender.py:79`) tetap dipakai untuk file tunggal dan multi-file. Kontraknya tidak diubah, supaya test yang memakai `prepare_files` langsung (`test_sender.py:355`, `:649`, `:856`, `:898`, `:933`, `:968`, `:1018`) tetap berlaku.
- Keputusan: entry point folder di Application terpisah dari `send_files`. `send_files` dipertahankan tanpa perubahan. Di sender, ditambahkan parameter opsional `folder` pada `Sender.send` (`sender.py:134`). Bila `folder` tidak kosong, `send` memakai daftar file hasil scanner dan meneruskan metadata folder ke `_offer_header`. Bila `folder` kosong, seluruh alur lama berjalan tanpa perubahan.
- `OutgoingFile` (`sender.py:63`) mendapat field opsional `relative_path`. Field ini hanya diisi pada folder mode. Field lama tidak berubah.
- `_offer_header` (`sender.py:233`) menyertakan `root_name`, `directories`, dan `files[].relative_path` hanya saat `folder` tersedia. Plain mode menghasilkan header yang sama seperti sekarang.
- Application mendapat entry point `send_folder(device_id, root)` yang melakukan validasi allowlist pada root lalu memanggil `_send_worker` (`app.py:454`) dengan metadata folder. `send_files` (`app.py:327`) tetap tidak berubah.

### 4.2 Transfer engine
- Loop pengiriman di `sender.py:196-206` tidak berubah. Ia mengirim satu `OutgoingFile` per iterasi.
- `OutgoingFile` tidak pernah dibuat untuk direktori, sehingga tidak ada CHUNK, ACK, COMPLETE, atau transisi state untuk direktori.
- File biasa tetap memakai `validate_source` (`sender.py:327`), `_send_chunks` (`sender.py:485`), dan `read_chunk` (`file_integrity.py:114`).
- Urutan transfer sama dengan urutan entri `files` di OFFER, karena keduanya berasal dari daftar yang sama.
- `file_id` tetap unik dari `uuid.uuid4()` (`sender.py:89`).
- Keputusan: bila satu file berubah atau gagal setelah scan, seluruh sesi digagalkan. `_mark_file_failed` (`sender.py:741`) menandai file itu dan sesi. Loop berhenti, dan record file lain tetap utuh untuk resume. Kebijakan error handling tidak diubah.

### 4.3 Dependensi yang tidak termasuk Tahap 2
- Receiver belum memakai `root_name` dan `relative_path`. Tanpa perubahan receiver sesuai Tahap 1 §4.2, struktur folder tidak akan terbentuk di sisi penerima. Ini bukan pekerjaan scanner atau sender, melainkan dependency tahap berikutnya.
- Persistensi `root_name` dan direktori kosong untuk resume juga belum ada. Tahap 2 hanya menjamin pengiriman awal, bukan resume folder.

## 5. Keamanan dan Validasi Sumber

### 5.1 Allowlist
- `send_folder` memanggil `_is_within_any` (`app.py:56`) terhadap root, bukan terhadap tiap file. Karena scanner tidak mengikuti symlink dan semua path dibangun di bawah root, semua file berada di dalam root secara konstruksi.
- `_normalize_allowed_dirs` (`app.py:50`) memakai `realpath`. Root yang berupa symlink ditolak supaya nama root yang dikirim sesuai dengan lokasi yang disetujui.
- Tidak ada absolute path pada wire. `relative_path`, entri `directories`, dan `root_name` berasal dari operasi `relative_to` dan `name`.

### 5.2 Validasi sumber yang dipakai ulang
- Root tidak tersedia atau bukan direktori: `Path.is_dir()` sebelum traversal.
- Root tidak dapat dibaca atau direktori anak tidak dapat dibaca: `onerror` pada `os.walk`, menghasilkan error sebelum sesi dibuat.
- File tidak dapat dibaca atau hilang saat fingerprint: `source_fingerprint` (`file_integrity.py:83`) melempar `SourceUnreadableError` atau `SourceNotFoundError` lewat `_stat_source` (`file_integrity.py:64`) dan `sha256_file` (`file_integrity.py:73`). Tidak dibuat fingerprint baru.
- File berubah atau dihapus setelah scan: `validate_source` (`file_integrity.py:92`) dipanggil ulang di `sender.py:327` sebelum pengiriman. Tidak ada mekanisme baru.
- File khusus: difilter dengan `stat.S_ISREG(os.lstat(path).st_mode)`.
- Kondisi race pada direktori yang berubah saat scan tidak dapat dihilangkan sepenuhnya. Hasil scan adalah snapshot pada satu waktu. Bila file hilang sebelum fingerprint, scanner gagal cepat. Bila file ditambahkan setelah traversal, file itu tidak ikut. Perilaku ini perlu didokumentasikan.

### 5.3 Pertahanan berlapis
- Validasi sender dan allowlist bukan satu-satunya perlindungan receiver. Tahap 1 §4.2 menetapkan bahwa `_parse_offer` (`receiver.py:329`) harus memvalidasi aturan path dan invariant, dengan `_is_inside` (`receiver.py:93`) sebagai pengaman terakhir. Tahap 2 tidak mengubah receiver, jadi ini tetap dependency.

## 6. Validasi Ukuran OFFER

### 6.1 Pengukuran
- Ukuran dihitung dari header final yang akan dikirim, dengan ekspresi yang sama persis seperti `send_message`: `json.dumps(header, separators=(",", ":")).encode()`, lalu `len(raw)` dibandingkan dengan `MAX_HEADER` (`protocol.py:5`).
- Estimasi jumlah karakter tidak dipakai. Nama non-ASCII menambah byte UTF-8 dan harus terhitung.
- Keputusan: fungsi pembantu ditempatkan di `protocol.py`. Nama fungsi diusulkan `header_size`. Fungsi ini melakukan serialisasi dan mengembalikan panjang byte, lalu dipakai oleh pre-flight, `send_message`, dan komponen lain yang mengukur OFFER. Sender tidak menyalin ekspresi serialisasi. Ini bukan abstraction layer baru, melainkan pemindahan satu ekspresi yang sudah ada.

### 6.2 Pre-flight dan error
- Pre-flight dilakukan di `Sender.send` sebelum `_create_session` (`sender.py:149`). Saat ini sesi dibuat lebih dulu, sehingga kegagalan di `send_message` (`sender.py:179`) meninggalkan sesi berstatus `AwaitingApproval`.
- Exception baru diusulkan di `sender.py`, bernama `OfferTooLargeError`, dengan atribut `actual_bytes`, `limit_bytes`, `file_count`, `directory_count`, mengikuti usulan Tahap 1 §4.3.
- `_send_worker` (`app.py:454-519`) sudah menyalurkan error lewat `_last_error` (`app.py:497`) dan event `transfer_finished` (`app.py:511-518`). Pesan perlu menyebut batas, ukuran aktual, jumlah file, jumlah direktori, dan saran memisahkan folder.
- Tidak ada batching, tidak ada perubahan `MAX_HEADER`, dan tidak ada batas jumlah entri terpisah. Batas ukuran header menjadi batas efektif.

## 7. Strategi Testing

### 7.1 Unit test scanner, `tests/test_folder_scan.py` baru
- Folder satu file.
- Folder dengan beberapa subfolder.
- Folder bertingkat.
- Folder kosong, termasuk kasus `files` kosong dan `directories` berisi satu entri.
- Folder kosong di dalam folder lain.
- Nama file sama di direktori berbeda, memastikan `relative_path` berbeda.
- Symlink ke file, dilewati.
- Symlink ke direktori, dilewati.
- Symlink circular, tidak menghasilkan loop.
- Root tidak tersedia, bukan direktori, dan berupa symlink.
- File berubah setelah scan, ditandai oleh perubahan `mtime_ns` atau isi.
- File dihapus setelah scan, menghasilkan `SourceNotFoundError`.
- File tidak dapat dibaca.
- File khusus bukan regular, dilewati.
- Direktori tidak dapat dibaca, menghasilkan error lewat `onerror`.
- Urutan deterministik dan format path relatif.
- Daftar `directories` hanya berisi direktori tanpa file di subtree.
- Kolom byte dan jumlah entri untuk dipakai pre-flight.
- Test pembuatan symlink dilindungi probe lintas platform seperti dijelaskan di §2.6.

### 7.2 Sender test, `tests/test_sender.py`
- Folder mode menghasilkan OFFER dengan `root_name`, `directories`, dan `relative_path`.
- Plain mode dan multi-file menghasilkan OFFER tanpa kunci baru.
- Pre-flight menolak header kelebihan ukuran sebelum `_create_session`, dibuktikan dengan tidak adanya baris sesi baru.
- Field `actual_bytes`, `limit_bytes`, `file_count`, `directory_count` sesuai header yang diuji.
- `file_id` unik di seluruh file.
- Urutan pengiriman mengikuti urutan entri OFFER.
- Tidak ada pesan CHUNK atau ACK untuk direktori.
- Satu file gagal tidak mengubah record file lain.
- Helper `accept_offer`, `ack_chunk`, `ack_complete` (`test_sender.py:41-77`) dipakai ulang.

### 7.3 Integration test, `tests/test_application_integration.py` dan `tests/test_app.py`
- `send_folder` dengan Receiver nyata lewat loopback, memastikan file terkirim dengan basename yang benar.
- Penolakan root folder di luar allowlist lewat `send_folder`, mengikuti pola test di `test_app.py:1536-1545`.
- Error header terlalu besar sampai ke `transfer_finished` dengan teks yang jelas.
- File tunggal dan multi-file tetap lulus, memakai pola `test_application_integration.py:193` dan `:228`.
- Assert struktur direktori di sisi receiver baru dimasukkan setelah dependency receiver Tahap 1 selesai. Tahap 2 hanya dapat menguji isi OFFER dan pengiriman file.

## 8. Checklist Implementasi

1. `src/transfer/folder_scan.py`, baru. Fungsi `scan_folder` dan result dataclass dengan `root_name`, `files`, `directories`, `file_count`, `directory_count`. Traversal `os.walk(followlinks=False)`, filter symlink dan file khusus, `onerror`, sorting, penolakan reserved name dan batas panjang path sesuai Tahap 1 §7.
2. `src/transfer/sender.py`. Tambah `relative_path` pada `OutgoingFile` (`sender.py:63`), parameter opsional `folder` pada `send` (`sender.py:134`), kunci folder pada `_offer_header` (`sender.py:233`), pre-flight ukuran sebelum `_create_session` (`sender.py:149`), dan exception `OfferTooLargeError`.
3. `src/network/protocol.py`. Tambah fungsi pembantu ukuran header di samping `send_message` (`protocol.py:144`). Tidak mengubah `MAX_HEADER`, `PROTOCOL_VERSION`, atau aturan `files` kosong pada tahap ini.
4. `src/app.py`. Tambah `send_folder`, validasi root dengan `_is_within_any` (`app.py:56`), dan pemetaan `OfferTooLargeError` ke pesan di `_send_worker` (`app.py:454-519`).
5. `src/picker.py`, `src/cli.py`, `src/tui/app.py`. Menambah opsi pemilih folder sumber. `pick_directory` (`picker.py:14`) sudah tersedia dan tinggal dipakai untuk sumber. Ini mengikuti cakupan Tahap 1 §6 butir 7, bukan dependency scanner.
6. `tests/test_folder_scan.py`, baru. Unit test sesuai §7.1.
7. `tests/test_sender.py`. Sender test sesuai §7.2.
8. `tests/test_app.py` dan `tests/test_application_integration.py`. Integration test sesuai §7.3.
9. `docs/struktur-file.md`. Tambah `src/transfer/folder_scan.py` pada blok `src/transfer/` (`docs/struktur-file.md:42-48`) di commit yang sama saat file dibuat, sesuai aturan repo.
10. Menjalankan `python -m unittest discover -s tests -v` di env proyek sebelum commit.

## 9. Risiko dan Open Question

### Risiko teknis
1. `os.walk` tetap menampilkan symlink; tanpa filter eksplisit, symlink ke file di luar root ikut terkirim. Dasar: Tahap 1 §7 risiko 3.
2. `junction` Windows mungkin tidak terdeteksi `Path.is_symlink()` pada versi Python tertentu. Perlu verifikasi di Windows nyata.
3. Nama non-ASCII dan nama panjang memperbesar byte header, sehingga jumlah file yang muat turun di bawah contoh Tahap 1 §1.1.
4. Perubahan direktori saat scan tidak dapat dicegah. Hasil scan bersifat snapshot.
5. Satu file gagal menghentikan loop `sender.py:196`, bukan lanjut ke file berikutnya. Record lain tetap utuh untuk resume.
6. Receiver saat ini menulis file datar lewat `receiver.py:377`. Tanpa perubahan receiver, struktur folder hilang senyap.

### Keputusan open question dari Tahap 1

Semua open question Tahap 1 sudah dijawab di `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md` bagian 7. Ringkasannya sebagai acuan scanner dan sender:

1. Reserved name Windows dan karakter `: * ? " < > |`: ditolak universal untuk field baru. Validasi `name` pada plain mode tidak diubah.
2. Batas panjang path: 255 karakter per komponen dan 1024 karakter total relative path. Batas yang sama dipakai di validasi metadata dan receiver.
3. Folder mode ke peer lama: transfer dibatalkan dengan pesan jelas bila peer tidak mendukung folder mode. Sender memakai sinyal kapabilitas di ACCEPT.
4. Persistensi `root_name`: kolom nullable pada `transfers` lewat ALTER TABLE terjaga.
5. Persistensi direktori kosong: tabel `transfer_directories`.
6. Folder yang hanya berisi direktori kosong: diizinkan. Folder mode boleh memiliki `files` kosong selama metadata direktori valid.
7. Multi root dalam satu sesi: dibatasi satu folder root per sesi. Multi-file plain tetap boleh.
8. Tabrakan case-insensitive: dideteksi dengan normalisasi case-insensitive di receiver. Path yang bertabrakan ditolak sebelum transfer dimulai dengan pesan konflik yang jelas, tanpa rename otomatis.

Dampak ke Tahap 2: scanner wajib menolak reserved name dan path melebihi batas sebelum sesi dibuat. Sender wajib membatalkan folder mode bila ACCEPT tidak membawa sinyal kapabilitas. Persistensi `root_name` dan direktori kosong mengikuti keputusan Tahap 1 dan tidak dibuat ulang sebagai mekanisme baru di Tahap 2.

### Keputusan open question Tahap 2

1. Entry point `send_folder`: disetujui. Application memakai entry point terpisah. `send_files` dipertahankan tanpa perubahan agar alur single-file dan multi-file tetap kompatibel.
2. Helper ukuran header: disetujui. Fungsi serialisasi dan ukuran ditempatkan di `src/network/protocol.py`. Sender dan komponen lain memakai fungsi yang sama agar perhitungan ukuran OFFER konsisten.
3. File berubah setelah scan: dipertahankan perilaku aktual, yaitu menggagalkan seluruh sesi. Kebijakan error handling tidak diubah dalam refactor ini. `validate_source` di `sender.py:327` tetap menjadi satu-satunya pemeriksaan pada titik pengiriman.

## 10. Kriteria Penerimaan

Tahap 2 dinyatakan siap diimplementasikan bila:
1. Spesifikasi metadata Tahap 1 tersedia dan menjadi acuan, serta semua ketidaksesuaian di §1.6 tercatat sebagai dependency.
2. Rancangan scanner mencakup root, subdirektori, file biasa, folder kosong, path relatif, symlink, dan urutan deterministik.
3. Penanganan symlink tidak mengikuti target dan diuji dengan probe lintas platform.
4. Validasi sumber memakai ulang `source_fingerprint` dan `validate_source`, tanpa fingerprint baru.
5. Pre-flight ukuran memakai serialisasi yang sama dengan `send_message` dan terjadi sebelum `_create_session`.
6. Sender tetap mengirim file satu per satu, direktori tidak masuk antrean CHUNK dan ACK, serta mode file tunggal dan multi-file tidak berubah.
7. Allowlist diterapkan pada root dan semua path yang dikirim bersifat relatif.
8. Testing terbagi menjadi unit scanner, sender, dan integration dengan daftar kasus sesuai §7.
9. Semua open question di §9 sudah diputuskan dan keputusannya tercatat, termasuk keputusan Tahap 1 yang dipakai sebagai acuan.
10. Tidak ada perubahan kode. Satu-satunya file yang dibuat adalah dokumen ini.

## Catatan Penamaan

Path mengikuti permintaan `plans/6#-folder-refactor/2#-tahap2-recursive-scanner-sender.md`, konsisten dengan dokumen Tahap 1 yang juga memakai `#`. Dokumen Tahap 1 tidak diubah.
