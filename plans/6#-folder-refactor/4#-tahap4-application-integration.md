# Tahap 4: Application Integration Planning

Status: planning only. Tidak ada kode yang diubah, dibuat, atau dihapus.
Basis: pembacaan kode aktual di `src/` dan `tests/`, serta dokumen `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md`, `plans/6#-folder-refactor/2#-tahap2-recursive-scanner-sender.md`, dan `plans/6#-folder-refactor/3#-tahap3-protocol-receiver.md`.
Fakta verifikasi: grep `root_name|relative_path|folder_scan|send_folder|OfferTooLargeError|header_size|directories` di `src/` hanya menemukan satu string pesan error allowlist di `src/app.py:348`. Tahap 1 sampai 3 masih berupa dokumen. Tidak ada implementasi folder di source code. Seluruh rencana di bawah berangkat dari kondisi aktual tersebut.

## 1. Ringkasan Kondisi Application Layer Saat Ini

### 1.1 Entry point pengiriman
- `Application.send_files` (`src/app.py:327-367`) memeriksa `running`, mencari peer online dari `_peers_snapshot` (`app.py:305-325`), menolak path yang bukan `os.path.isfile` (`app.py:340`), menerapkan allowlist lewat `_is_within_any` (`app.py:343-349`, helper di `app.py:56-65`), memanggil `_claim("outgoing")` (`app.py:351`), lalu membuat thread `_send_worker` (`app.py:356-367`).
- Validasi path terjadi di thread pemanggil sebelum `_claim`, sehingga error allowlist muncul sinkron. Fingerprint terjadi di worker lewat `prepare_files` (`src/transfer/sender.py:79`).
- `_send_worker` (`app.py:454-519`) membuka storage, membuat `Sender` (`app.py:468`), memanggil `sender.send(host, port, paths, ...)` (`app.py:475-483`), lalu memetakan exception ke `self._last_error` (`app.py:497`) dan event `transfer_finished` (`app.py:511-518`).
- `resume_transfer` (`app.py:369-452`) memakai worker yang sama dengan `paths=None` dan objek `resume`. Tidak ada jalur resume terpisah.

### 1.2 Lifecycle dan state aplikasi
- Satu sesi aktif dijaga `_claim` (`app.py:875-880`) dan `_release` (`app.py:882-887`) memakai `_active_direction`.
- Approval incoming memakai `threading.Event` di `_approve` (`app.py:632-663`) dengan batas `APPROVAL_TIMEOUT = 15` (`app.py:69`).
- Konflik nama memakai `_on_conflict` (`app.py:665-689`) dan `resolve_conflict` (`app.py:691-700`).
- Kontrol incoming berupa dict `cancel_event`, `pause_event`, dan `decision` yang dibuat di `_on_offer` (`app.py:570-575`) dan dipakai `pause_transfer` (`app.py:717-728`), `cancel_transfer` (`app.py:730-747`), serta `retry_file` dan `skip_file` (`app.py:749-778`).
- Status dibaca lewat `get_transfer_status` (`app.py:780-824`). Ringkasan sesi dan file dibuat `_summarize` (`app.py:922-943`).
- Event dipancarkan `_emit` (`app.py:865-873`) dan dilanggan lewat `subscribe_events` (`app.py:852-863`). Progress dipancarkan `_poll_loop` (`app.py:889-920`) sebagai `transfer_updated`.

### 1.3 Pemilihan sumber dan tujuan
- `src/picker.py:1` `pick_files` memakai `filedialog.askopenfilenames` dan mengembalikan daftar path string.
- `src/picker.py:14` `pick_directory` memakai `filedialog.askdirectory(mustexist=True)` dan mengembalikan satu path string atau `None`. Judul bawaan adalah `Select destination folder`, jadi pemakaian untuk sumber perlu judul lain lewat parameter `title` yang sudah tersedia.
- CLI `_cmd_send` (`src/cli.py:92-119`) memakai `pick_files` untuk `--pick`, lalu memanggil `send_files`. CLI `_cmd_dest` (`src/cli.py:122-144`) memakai `pick_directory` untuk tujuan.
- TUI `_command_send` (`src/tui/app.py:643-667`) dan `action_send` (`src/tui/app.py:723-739`) memanggil `send_files`. `SendScreen` memakai `pick_files` pada tombol pick (`src/tui/app.py:174-183`). `_choose_destination` (`src/tui/app.py:66-72`) memakai `pick_directory` untuk tujuan.
- Belum ada pemilih folder sumber. Tidak perlu picker baru, karena `pick_directory` sudah menerima `title`.

### 1.4 Bootstrap, allowlist, dan koneksi
- `src/main.py:25-29` `default_allowed_dirs` membaca `DIRECTP2P_ALLOWED_DIRS` dipisah `os.pathsep`. `create_application` (`src/main.py:32-39`) meneruskannya ke `Application`. `main` (`src/main.py:42-62`) memilih CLI atau TUI.
- `_normalize_allowed_dirs` (`app.py:50-53`) memakai `os.path.realpath`. `_is_within_any` (`app.py:56-65`) memakai `normcase`, `realpath`, dan `commonpath`.
- `get_devices` (`app.py:302-303`) menghasilkan `device_id`, `device_name`, `ip`, `tcp_port`, `online`. `_connect` (`app.py:521-525`) memakai `socket.create_connection` dan menyimpan socket aktif.
- `Receiver` dibuat di `_on_offer` (`app.py:527-630`) dengan callback `approve`, `on_name_conflict`, `peer_name`, dan objek `control`. Alur ini sama untuk semua mode transfer.

### 1.5 Sender dan receiver saat ini
- Sender menghasilkan OFFER dengan `file_id`, `name`, `size`, `sha256` saja (`sender.py:233-249`). Tidak ada `root_name`, `directories`, atau `relative_path`.
- `prepare_files` (`sender.py:79-97`) memakai `source_fingerprint` (`src/file_integrity.py:83`), yang menggabungkan `os.stat` dan `sha256_file` (`file_integrity.py:73`). `validate_source` (`file_integrity.py:92`) dipakai ulang sebelum pengiriman di `sender.py:327`.
- Receiver `OfferFile` (`src/transfer/receiver.py:43`) dan `Offer` (`receiver.py:51`) tidak memiliki field folder. `_parse_offer` (`receiver.py:329-372`) menolak `files` kosong (`receiver.py:345`).
- `protocol.py:79-93` juga menolak `files` kosong. `MAX_HEADER` adalah `32 * 1024` (`protocol.py:5`).

### 1.6 Test yang ada
- `tests/test_app.py:1536-1545` menguji allowlist dan `_is_within_any`.
- `tests/test_application_integration.py:43-49` helper `file_entry` tanpa `relative_path`; pemanggilan `send_files` ada di `:193` dan `:228`.
- `tests/test_main.py:82-85` helper `run_script` untuk CLI; `:99-109` menguji `create_application`.
- `tests/test_sender.py:41-77` helper `accept_offer`, `ack_chunk`, `ack_complete`.
- Belum ada test untuk pemilihan folder sumber maupun alur folder di application layer.

### 1.7 Konflik dokumen dan kode
| # | Isi dokumen | Kondisi kode | Rekomendasi |
|---|---|---|---|
| K1 | Tahap 2 merencanakan `send_folder` di Application | Tidak ada `send_folder` di `src/app.py` | Tambahkan di Tahap 4. Sebelum itu, tidak ada integration test folder yang bisa berjalan |
| K2 | Tahap 3 merencanakan receiver membaca `root_name` dan `relative_path` | Receiver masih datar (`receiver.py:377`) | Tahap 4 hanya merencanakan aplikasi. Struktur tujuan baru benar setelah Tahap 3 diimplementasikan |
| K3 | Tahap 2 menolak root symlink di scanner | `send_files` hanya memakai `os.path.isfile` | Validasi root di application layer sebelum worker, dengan `Path.is_dir()` dan `not is_symlink()` |
| K4 | Tahap 3 menyarankan `_approve` menampilkan `relative_path` | `get_transfer_status` (`app.py:794`) hanya mengirim `f["name"]` | Tambahkan path relatif ke payload pending offer bila Tahap 3 mengubah `OfferFile` |
| K5 | Tahap 2 `OfferTooLargeError` perlu pesan jelas | `_send_worker` merangkai error dengan `"{}: {}".format(type(exc).__name__, exc)` (`app.py:497`) | Petakan exception tersebut ke teks buatan pengguna di application layer, jangan tampilkan nama class |

## 2. Daftar File dan Fungsi yang Perlu Diubah

| File | Fungsi atau bagian | Perubahan |
|---|---|---|
| `src/app.py` | `send_files` (`app.py:327`) | Tetap menerima file. Dipanggil dari dispatcher baru |
| `src/app.py` | `send_folder` baru | Validasi root, peer, allowlist, klaim sesi, jalankan worker dengan mode folder |
| `src/app.py` | `send_paths` baru | Membedakan satu direktori versus kumpulan file, lalu memilih `send_folder` atau `send_files` |
| `src/app.py` | `_send_worker` (`app.py:454`) | Parameter opsional `folder_root`; memanggil scanner lalu `sender.send(..., folder=...)` |
| `src/app.py` | `_peer_for_send` baru, opsional | Pencarian peer online yang dipakai bersama `send_files` dan `send_folder` |
| `src/app.py` | `_approve` (`app.py:632`) | Sertakan `relative_path` pada payload bila field tersedia dari Tahap 3 |
| `src/app.py` | `get_transfer_status` (`app.py:780`) | Tampilkan `relative_path` pada `pending_offer.files` bila tersedia |
| `src/app.py` | `_send_worker` (`app.py:488-501`) | Pemetaan `OfferTooLargeError` dan error scanner ke pesan pengguna |
| `src/cli.py` | `HELP` (`:9`), `_cmd_send` (`:92`), perintah baru `sendfolder` | Perintah khusus folder sumber memakai `pick_directory(title=...)` |
| `src/tui/app.py` | `SendScreen` (`:140-183`), `_command_send` (`:643`), `action_send` (`:723`) | Tombol pilih folder sumber dan pemanggilan `send_paths` |
| `src/transfer/sender.py` | `send` (`sender.py:134`), `_offer_header` (`:233`) | Dari Tahap 2, bukan pekerjaan Tahap 4. Dipanggil oleh `_send_worker` |
| `src/transfer/folder_scan.py` | Baru, dari Tahap 2 | Dipanggil di worker, bukan di UI |
| `src/network/discovery.py` | Tidak diubah | Peer sudah tersedia lewat `get_devices` |
| `src/network/listener.py` | Tidak diubah | Tidak ada perubahan framing |
| `src/storage/*` | Tidak diubah | Sesuai kesimpulan Tahap 3 bagian 5 |
| `tests/test_app.py`, `tests/test_application_integration.py`, `tests/test_main.py` | - | Tambahan test sesuai bagian 9 |
| `docs/struktur-file.md` | Blok `src/transfer/` dan `src/` | Update saat file baru dibuat di implementasi |

## 3. Rencana Integrasi Picker dan Scanner

### 3.1 Pemilihan file
- Alur file tidak berubah. CLI `--pick` tetap memanggil `pick_files` (`cli.py:107-117`), TUI tetap memakai tombol pick di `SendScreen` (`tui/app.py:174-183`).
- Hasil picker berupa daftar path string diteruskan ke `send_files` seperti sekarang.

### 3.2 Pemilihan folder sumber
- Pakai `pick_directory` (`src/picker.py:14`) dengan argumen `title="Select source folder"` lewat parameter `title` yang sudah ada. Tidak membuat picker baru.
- CLI mendapat perintah `sendfolder <peer-index> [path|--pick]`. Tombol atau flag `--pick` memanggil `pick_directory`. Argumen path langsung tetap didukung supaya skenario otomatis tidak bergantung Tkinter.
- TUI menambah tombol `pick folder` pada `SendScreen` yang mengisi input dengan satu path folder, dan mode dikirim bersama hasil screen. Tidak ada screen terpisah. Perubahan ini terbatas pada `src/tui/app.py`.
- Pembatalan picker menghasilkan `None` (`picker.py:22`). CLI menulis `no folder selected` mengikuti pola `_cmd_dest` (`cli.py:134-136`). TUI menutup screen tanpa mengirim, mengikuti `action_cancel` (`tui/app.py:162-163`).
- Picker yang melempar exception ditangkap dengan pola yang sama seperti `file picker unavailable` (`cli.py:112-114`) dan `folder picker unavailable` (`tui/app.py:677-679`). Pesan tidak menampilkan traceback.

### 3.3 Diskriminasi file dan folder di application layer
- `send_paths(device_id, paths)` menerima hasil picker atau argumen CLI. Bila panjang `paths` sama dengan satu dan path tersebut `Path(path).is_dir()`, panggil `send_folder`. Bila semua path `is_file()`, panggil `send_files`. Campuran file dan folder ditolak dengan pesan yang jelas.
- `send_files` dan `send_folder` tetap menjadi entry point publik. `send_paths` hanya dispatcher, bukan lapisan abstraksi transfer.
- Pemeriksaan `is_dir()` dan `is_symlink()` untuk folder dilakukan sinkron di `send_folder`, sebelum `_claim`, supaya error tampil seperti error `send_files` saat ini.
- Scanning yang menghitung SHA-256 dilakukan di `_send_worker`, sejajar dengan `prepare_files` sekarang. Ini menjaga UI tidak menunggu pada folder besar.

### 3.4 Penerusan hasil picker ke scanner
- UI dan CLI meneruskan path root, bukan daftar file. Scanner dipanggil di worker dengan root tersebut.
- Hasil scanner berupa objek data dengan `root_name`, `files`, `directories`, `file_count`, `directory_count` sesuai Tahap 2 §8. Objek itu diteruskan ke `Sender.send` lewat parameter `folder`. Jumlah symlink yang dilewati perlu ikut dalam hasil scanner agar bisa tampil di ringkasan; ini penambahan kecil pada Tahap 2 dan tercatat sebagai dependency.
- Tidak ada konversi hasil picker menjadi daftar file di UI. Konversi terjadi sekali di scanner.

### 3.5 Validasi root
- Root harus ada, berupa direktori, bukan symlink, dan berada di dalam allowlist bila allowlist aktif.
- Pemeriksaan allowlist memakai `_is_within_any` (`app.py:56`) dengan root, bukan tiap file. Scanner menjamin semua file berada di bawah root karena tidak mengikuti symlink.
- Root yang tidak memenuhi syarat ditolak sebelum sesi dibuat, sehingga tidak ada baris DB dan tidak ada koneksi keluar.

## 4. Rencana Application Flow

### 4.1 Alur single file dan multi-file
- Tidak berubah. `send_paths` dengan semua path berupa file memanggil `send_files`, lalu `prepare_files`, `_offer_header` tanpa kunci folder, dan loop `_send_file` seperti sekarang.
- Test lama untuk file tunggal dan multi-file harus tetap lolos tanpa mengubah assertion.

### 4.2 Alur folder
1. UI atau CLI memilih root folder dan memanggil `send_paths`.
2. `send_paths` mendeteksi satu direktori dan memanggil `send_folder`.
3. `send_folder` memeriksa `running`, peer online, `is_dir`, `not is_symlink`, dan allowlist.
4. `send_folder` memanggil `_claim("outgoing")`, lalu membuat thread `_send_worker` dengan `folder_root` dan `paths=None`.
5. Worker membuka storage, membuat `Sender`, memanggil `scan_folder(folder_root)`, lalu `sender.send(host, port, None, folder=scan, ...)`. Scanning berada di worker supaya UI tetap responsif. Error scanner diteruskan lewat `transfer_finished`, bukan exception sinkron.
6. Sender melakukan pre-flight ukuran OFFER, membuat sesi, mengirim OFFER, menunggu ACCEPT, lalu mengirim file satu per satu.
7. Hasil `SendResult` diterima worker dan diteruskan ke UI lewat event yang sudah ada. Ringkasan menyertakan jumlah symlink yang dilewati sebagai informasi.

### 4.3 Folder kosong
- Scanner menghasilkan `files` kosong dan `directories` berisi satu atau lebih entri. Protokol dan receiver harus mengizinkan hal ini sesuai Tahap 1 §3.2 dan Tahap 3 §3.1.
- Application tidak menolak folder kosong di client. Penolakan hanya terjadi bila implementasi protokol dan receiver belum selesai, dan saat itu pesan harus menyatakan dependency tersebut, bukan menyalahkan input pengguna.

### 4.4 Perbedaan dengan alur lama
- Satu-satunya perbedaan di application layer adalah sumber metadata: file memakai `prepare_files`, folder memakai `scan_folder`.
- Lifecycle, koneksi, approval, state, storage, event, dan UI status memakai jalur yang sama.

## 5. Pemetaan Data Flow Antar Layer

| Tahap | Modul | Data yang diteruskan | Validasi di batas | Error ke application layer |
|---|---|---|---|---|
| Picker | `src/picker.py` | Satu path folder atau daftar path file | `mustexist=True` di `askdirectory` | `None` berarti dibatalkan; exception dibungkus teks UI |
| Dispatch | `src/app.py` `send_paths` | `device_id` dan `paths` | Satu folder atau semua file, tidak campuran | `ApplicationError` dengan pesan jelas |
| Validasi sumber | `src/app.py` `send_folder` atau `send_files` | Root atau daftar path | `is_dir`, `not is_symlink`, `is_file`, allowlist, peer online | `ApplicationError`, sebelum klaim sesi |
| Scan | `src/transfer/folder_scan.py` | Root directory | Root, symlink, file khusus, direktori tak terbaca | Exception scanner ditangkap `_send_worker` |
| Metadata | `src/transfer/sender.py` | `root_name`, `files`, `directories`, `relative_path` | Pre-flight ukuran header, validasi tipe protokol | `OfferTooLargeError` atau `ProtocolError` ke `_last_error` |
| Offer | `src/network/protocol.py` | Header OFFER | `validate` dan batas `MAX_HEADER` | `ProtocolError`, koneksi ditutup |
| Terima | `src/transfer/receiver.py` | OFFER dan file | `_parse_offer`, invariant, `_is_inside` | `REJECT` dengan reason `INVALID_OFFER` atau `RECEIVER_ERROR` |
| Hasil | `src/app.py` `_send_worker` | `SendResult` | State storage | Event `transfer_finished` dan `transfer_updated` |
| UI | `src/cli.py`, `src/tui/app.py` | Event dan status | Tidak ada validasi baru | Teks event lewat `_format_event` (`cli.py:31-56`) dan TUI status |

### 5.1 Status ke UI
- `get_transfer_status` (`app.py:780-824`) tetap menjadi sumber status untuk perintah `status`. `pending_offer.files` saat ini hanya berisi `name` (`app.py:794`); bila `OfferFile` mendapat `relative_path` dari Tahap 3, field itu ditambahkan ke daftar tersebut.
- `_summarize` (`app.py:922-943`) sudah mengirim `original_name`. Tahap 3 menyimpan path relatif di kolom itu, jadi UI otomatis menampilkan path tanpa perubahan struktur.
- `_format_progress` (`cli.py:59-72`) menjumlahkan `size_bytes` dan `offset_bytes`. Folder tidak menambah entri file, thus progress tetap dihitung dari file nyata.
- `_format_event` (`cli.py:31-56`) menampilkan jumlah file pada `offer_received`. Folder kosong menampilkan `files=0`, yang perlu diterima sebagai kondisi valid.
- Ringkasan pengiriman menyertakan jumlah symlink yang dilewati sebagai informasi, bukan error. Sumber angkanya adalah hasil scanner dan kanalnya adalah `transfer_finished` (`app.py:511-518`).

### 5.2 Error antar layer
- Error picker ditangani di UI dan tidak masuk `Application`.
- Error validasi application muncul sinkron sebagai `ApplicationError` dan ditangkap `run_cli` (`cli.py:295-296`) atau blok `try` TUI (`tui/app.py:666-667`).
- Error worker masuk `_last_error` (`app.py:497`) dan event `transfer_finished` (`app.py:511-518`). Tidak ada exception yang dilempar kembali ke UI.
- Error receiver sampai ke sender sebagai `REJECT`, lalu `OfferRejected` (`sender.py:46`), lalu jalur worker yang sama.

## 6. Integrasi Transfer Lifecycle dan Application State

### 6.1 Sesi
- Folder memakai sesi yang sama dengan file. `_create_session` di sender (`sender.py:251`) menerima daftar file hasil scanner. Tidak ada tabel atau state baru untuk direktori.
- Satu folder per sesi. `_claim` (`app.py:875`) tetap membatasi satu transfer aktif, sehingga tidak ada lifecycle paralel.

### 6.2 Approval dan konflik
- `_approve` (`app.py:632-663`) dan `_on_conflict` (`app.py:665-689`) dipanggil receiver tanpa mengetahui mode transfer. Tidak ada perubahan alur.
- Payload approval perlu `relative_path` hanya untuk tampilan, bukan untuk keputusan. Keputusan `accept` dan `reject` tetap boolean.

### 6.3 Progress
- `_poll_loop` (`app.py:889-920`) membaca `get_transfer_session` dan memancarkan `transfer_updated`. Karena direktori bukan file, progress hanya mencakup file. Folder dengan `files` kosong akan langsung mencapai `Completed` lewat jalur state yang sama (`state.py:101-104`).

### 6.4 Selesai, gagal, dibatalkan
- `transfer_finished` tetap dipancarkan satu kali per sesi (`app.py:511-518` untuk outgoing, `app.py:620-630` untuk incoming).
- Cancel outgoing saat masih menunggu approval belum tersedia hari ini: `cancel_transfer` (`app.py:730`) hanya bekerja untuk arah incoming. Keputusan §11 nomor 6: tidak ditambahkan dalam refactor ini. Keterbatasan ini dicatat, bukan diperbaiki.
- Cancel incoming (`app.py:730-747`) dan cancel dari receiver (`sender.py:522-527`) tetap memakai jalur yang ada. Direktori yang terbentuk tidak dihapus, sesuai keputusan Tahap 3 open question 12.

### 6.5 Koneksi terputus dan resume
- `_connect` (`app.py:521-525`) dan `TCP_CONNECT_TIMEOUT` (`sender.py:34`) tidak berubah.
- Koneksi gagal sebelum OFFER memetakan ke `_mark_session_failed` (`sender.py:176`) dan error worker.
- `resume_transfer` (`app.py:369-452`) tidak berubah. Sender membangun ulang OFFER dari storage lewat `_resume_files` (`sender.py:216`). Agar resume folder benar, Tahap 2 dan Tahap 3 harus menyimpan dan mengirim ulang `root_name`, `directories`, dan basename yang benar. Ini dependency, bukan pekerjaan baru di application layer.

## 7. Strategi Backward Compatibility

| Skenario | Perubahan Tahap 4 | Dampak ke pemanggil lama |
|---|---|---|
| File tunggal via CLI | Tetap lewat `send_paths` lalu `send_files` | Tidak ada. Test `test_main.py` tetap menjalankan skrip lama |
| Multi-file via CLI | Sama | Tidak ada |
| File tunggal via TUI | Tetap lewat `SendScreen` lalu `send_paths` | Tidak ada |
| Folder via CLI dan TUI | Entry point baru `sendfolder` dan tombol baru | Menambah perintah, tidak mengubah perintah lama |
| `Application.send_files` | Signature tidak berubah | Aman untuk `tests/test_app.py`, `tests/test_application_integration.py`, dan fake app di `tests/test_main.py:49` serta `tests/test_tui.py:78` |
| `_send_worker` | Parameter opsional `folder_root` di akhir | Pemanggil lama yang memakai argumen posisional tetap cocok |
| `pick_directory` | Tetap dipakai untuk tujuan, ditambah pemakaian untuk sumber lewat `title` | `_choose_destination` (`tui/app.py:66`) dan `_cmd_dest` (`cli.py:122`) tidak berubah |
| Windows ke Linux dan sebaliknya | Semua path wire memakai `/` dari scanner, receiver mengubahnya ke `Path` | Tidak ada perubahan pada discovery atau framing. `PROTOCOL_VERSION` tetap 1 |
| Folder ke peer lama | Sender memeriksa sinyal kapabilitas di ACCEPT dan membatalkan bila tidak didukung | Application menerima pembatalan lewat `transfer_finished`, tanpa jalur khusus |
| Discovery dan connection | Tidak disentuh | `get_devices` dan `_connect` tetap |
| Cancel dan resume | Tidak ada jalur baru | Perilaku lama dipertahankan |
| `OfferTooLargeError` | Dipetakan ke teks di worker | Exception masih dilempar sender, hanya pesannya yang berubah di UI |

### 7.1 Risiko perubahan signature
- Menambah parameter posisional pada `_send_worker` berisiko bila ada pemanggil dengan argumen kelima. Kedua pemanggil saat ini ada di `app.py:356` dan `app.py:434`. Rekomendasi: gunakan keyword-only atau parameter opsional paling akhir.
- Menambah field pada payload `offer_received` bersifat aditif. `cli.py:36-40` hanya memakai panjang daftar, dan `tui/app.py:75-84` menerima daftar file. Tidak ada konsumen yang menolak kunci tambahan.

## 8. Error Handling

| Kondisi | Titik deteksi | Perilaku application | Pesan ke pengguna |
|---|---|---|---|
| Picker dibatalkan | `pick_directory` mengembalikan `None` (`picker.py:22`) | Tidak memanggil `send_folder` | `no folder selected`, mengikuti `cli.py:134-136` |
| Picker exception | Blok `try` di CLI atau TUI | Tidak memanggil `send_folder` | `folder picker unavailable: <exc>` tanpa traceback |
| Folder tidak dapat diakses | `is_dir`, `is_symlink`, atau scanner `onerror` | Tolak sebelum `_claim` bila bisa dicek di depan; selain itu lewat worker | `folder is not a readable directory: <path>` |
| Folder kosong | Scanner | Diterima. `files` kosong dan `directories` tidak kosong | `sending folder <name> with 0 file(s)` |
| Folder tanpa file dan tanpa direktori | Scanner | Diterima bila protokol dan receiver sudah mendukung; jika belum, error dependency | `empty folder needs folder-aware peer` |
| Symbolic link dilewati | Scanner | Tidak error, entri tidak dihitung. Jumlahnya masuk ringkasan pengiriman lewat `transfer_finished` | `<n> symlink(s) skipped` sebagai informasi, bukan error |
| OFFER melebihi 32 KiB | Pre-flight sender | `OfferTooLargeError` ditangkap worker, tidak ada sesi aktif. Tidak ada pemisahan folder otomatis | `folder is too large for one offer: <actual> bytes, limit <limit> bytes, <file_count> file(s), <directory_count> directory(es); select a smaller folder or send parts separately` |
| Metadata tidak valid | `validate` atau `_parse_offer` | `REJECT` dari receiver, lalu `OfferRejected` di worker | `peer rejected the offer: <reason>` |
| Peer lama tanpa dukungan folder | Sender memeriksa ACCEPT sebelum chunk, lalu membatalkan | Sesi dibatalkan lewat jalur yang ada | `peer does not support folder transfer; send files individually` |
| Koneksi gagal sebelum transfer | `_connect` di `sender.py:174` | Worker mencatat error dan sesi gagal | `peer unavailable: <device_id>` sudah dipakai di `app.py:337`; error worker tetap ringkas |
| Transfer gagal setelah sebagian file | `_mark_file_failed` (`sender.py:741`) | Sesi `Failed`, file lain tetap tersimpan untuk resume, event `transfer_finished` dengan error | `transfer failed: <ringkasan>` tanpa nama class internal |
| Pengguna membatalkan | `cancel_transfer` (`app.py:730`) untuk incoming; CANCEL dari receiver untuk outgoing | Sesi `Cancelled`, `transfer_finished` dengan status `Cancelled` | `cancelled` seperti `cli.py:254-259` |
| Error internal tak dikenal | `_send_worker` (`app.py:495-501`) | Fallback generic; detail tetap di `last_error` lewat kanal `app.py:497` | `transfer failed: internal error`; TUI menampilkan teks ringkas ini, bukan detail internal |

### 8.1 Aturan teks error
- Pesan tidak menampilkan `type(exc).__name__` untuk error yang sudah dikenal. Pemetaan dilakukan di worker sebelum menulis `_last_error`.
- Exception `ApplicationError` dari validasi sinkron sudah aman karena dibuat application layer sendiri.
- Error dari Tkinter dibungkus dengan awalan `folder picker unavailable` atau `file picker unavailable`, mengikuti pola yang ada.

## 9. Testing Plan

### 9.1 Unit test application, `tests/test_app.py`
- `send_paths` dengan satu file memanggil `send_files`.
- `send_paths` dengan beberapa file memanggil `send_files`.
- `send_paths` dengan satu folder memanggil `send_folder`.
- `send_paths` dengan campuran file dan folder menolak dengan `ApplicationError`.
- `send_folder` menolak root tidak ada, root berupa file, root berupa symlink, dan root di luar allowlist. Pola allowlist tersedia di `test_app.py:1536-1545`.
- `send_folder` menolak peer offline dan aplikasi tidak berjalan, mengikuti `test_app.py:820-837`.
- `send_folder` menolak saat sesi lain aktif lewat `_claim`, mengikuti `test_app.py:839-869`.
- Worker memanggil `scan_folder` sekali dan meneruskan hasilnya ke `sender.send` sebagai `folder`.
- `OfferTooLargeError` dipetakan ke teks yang menyebut batas, ukuran aktual, jumlah file, dan jumlah direktori, tanpa nama class. Pesan menyarankan folder lebih kecil, tanpa pemisahan otomatis.
- Jumlah symlink yang dilewati masuk ringkasan `transfer_finished` sebagai informasi, bukan error.
- `get_transfer_status` menampilkan `relative_path` pada `pending_offer.files` bila field tersedia.

### 9.2 Unit test CLI, `tests/test_main.py`
- Perintah `sendfolder <peer> <path>` memanggil `send_paths` dengan satu folder.
- `sendfolder <peer> --pick` dengan `pick_directory` mengembalikan `None` menulis `no folder selected`.
- `sendfolder <peer> --pick` dengan `pick_directory` melempar error menulis pesan `folder picker unavailable` tanpa traceback.
- Perintah `send` lama tetap memanggil `send_files` lewat `send_paths` dan menulis `sending N file(s)` seperti sebelumnya. Helper `run_script` (`test_main.py:82-85`) dipakai ulang.

### 9.3 Integration test, `tests/test_application_integration.py`
- Kirim folder ke Receiver nyata lewat loopback, dengan asumsi Tahap 2 dan Tahap 3 sudah diimplementasikan. Assert struktur tujuan sama dengan sumber.
- Folder dengan nested directory dan direktori kosong.
- Dua file dengan basename sama di subdirektori berbeda tetap terpisah di tujuan.
- Folder kosong menghasilkan sesi `Completed` dan root tetap ada di tujuan.
- Koneksi gagal sebelum OFFER: sesi tidak tertinggal aktif dan `transfer_finished` membawa error.
- Transfer dibatalkan di tengah: file selesai tetap ada, file pending `Cancelled`, sesi `Cancelled`.
- Transfer gagal di tengah karena satu file berubah: sesi `Failed`, file lain tetap tercatat, resume tetap mungkin.
- File tunggal dan multi-file memakai `file_entry` (`test_application_integration.py:43-49`) tetap lolos.
- Resume folder memakai `resume_transfer` (`app.py:369`) tanpa jalur baru.

### 9.4 Test TUI
- Tombol pick folder mengisi input dengan satu path dan mode folder terkirim ke `send_paths`.
- Pembatalan `SendScreen` tidak memanggil aplikasi, mengikuti `tui/app.py:162-163`.
- Perintah `dest` lama tetap memakai `_choose_destination` (`tui/app.py:66-72`).

### 9.5 Lintas platform dan eksekusi
- Test yang membuat symlink memakai probe `os.symlink` dan `unittest.skipTest` bila gagal karena hak akses, sesuai Tahap 2 §2.6 dan Tahap 3 §7.6.
- Perbandingan path memakai `.as_posix()`, bukan separator literal Windows.
- Menjalankan `python -m unittest discover -s tests -v` dengan interpreter proyek sebelum commit.

## 10. Dependency terhadap Tahap 1–3

| Dependency | Sumber | Dampak ke Tahap 4 |
|---|---|---|
| Field `root_name`, `directories`, `relative_path` | Tahap 1 §3.2 | Menentukan isi objek hasil scanner dan payload `_approve` |
| Satu folder per sesi | Tahap 1 §7 keputusan 7 | `send_paths` menolak campuran file dan folder |
| Aturan path wire dan invariant | Tahap 1 §3.3, §3.4 | Application tidak boleh membangun path sendiri |
| Modul `folder_scan.py` dan `scan_folder` | Tahap 2 §2, §8 | Dipanggil dari `_send_worker` |
| Parameter `folder` pada `Sender.send` | Tahap 2 §4 | Dipanggil dari `_send_worker` |
| `OfferTooLargeError` | Tahap 2 §6.2 | Dipetakan ke pesan pengguna di worker |
| Helper `header_size` | Tahap 2 §6.1 | Tidak dipanggil langsung application layer |
| `path_rules.py` bersama | Tahap 3 §4.6 | Bila dibuat, scanner dan receiver mengimpornya, application tidak |
| `OfferFile.relative_path` dan `Offer.root_name` | Tahap 3 §4.1 | Menentukan payload `_approve` dan `get_transfer_status` |
| Perubahan receiver untuk struktur | Tahap 3 §4 | Integration test folder baru lolos setelahnya |
| Persistensi `root_name` di sender | Tahap 1 §5, Tahap 3 §5 | Dibutuhkan agar resume folder benar; application tidak menambah mekanisme baru |
| `pick_directory` | `src/picker.py:14` | Dipakai ulang dengan `title` untuk sumber |

### 10.1 Urutan ketergantungan implementasi
- Tahap 4 dapat dirancang sekarang, tetapi integration test folder baru bisa lolos setelah Tahap 2 dan Tahap 3 diimplementasikan.
- Perubahan `src/app.py` menyentuh file yang juga disentuh Tahap 3 (`_approve` di `app.py:632`, `_summarize` di `app.py:922`). Koordinasi edit diperlukan bila dikerjakan paralel.
- `src/cli.py` dan `src/tui/app.py` belum disentuh tahap lain, sehingga aman dikerjakan lebih awal.

## 11. Open Questions dan Risiko Implementasi

### Keputusan open question Tahap 4

Kesepuluh keputusan di bawah sudah disetujui. Keputusan Tahap 3 dipakai sebagai acuan bila beririsan.

1. Nama perintah CLI: `sendfolder`. Parsing perintah `send` tidak diubah.
2. Integrasi TUI: tombol baru pada `SendScreen`. Tidak ada screen terpisah.
3. Lokasi scanning: di worker, sejajar dengan `prepare_files`. Error scanner diteruskan lewat `transfer_finished`, bukan exception sinkron. UI tetap responsif selama scanning.
4. `send_paths`: entry point publik yang dipakai CLI dan TUI.
5. Folder kosong: diterima selama protokol dan receiver mendukung. Tidak ada batasan baru yang bertentangan dengan Tahap 1.
6. Cancel outgoing saat menunggu approval: tidak ditambahkan. Perilaku lama dipertahankan dan dicatat sebagai keterbatasan yang belum ditangani.
7. Pesan `symlinks skipped`: ditampilkan sebagai bagian dari ringkasan pengiriman, bukan error.
8. `last_error`: detail internal tetap disimpan lewat kanal di `app.py:497`. TUI menampilkan pesan ringkas yang mudah dipahami.
9. Judul `pick_directory`: memakai parameter `title` yang sudah tersedia untuk membedakan pemilihan folder sumber dan tujuan. Implementasi picker tidak diubah.
10. `OfferTooLargeError`: tanpa pemisahan folder otomatis. Pesan error menyarankan pengguna memilih atau mengirim folder yang lebih kecil secara terpisah.

Keputusan Tahap 3 yang beririsan: struktur direktori dibuat sebelum ACCEPT dan kegagalan menghasilkan REJECT `RECEIVER_ERROR` (open question 9); direktori yang sudah dibuat tidak dibersihkan saat cancel atau gagal (open question 12); approval dan `_write_metadata` menampilkan `relative_path` (open question 14). Application tidak menambah mekanisme cleanup.

### Risiko implementasi
1. Tahap 1 sampai 3 belum diimplementasikan. Tanpa itu, folder transfer hanya mengirim file datar dan struktur hilang senyap.
2. `APPROVAL_TIMEOUT = 15` (`app.py:69`) lebih pendek dari `OFFER_TIMEOUT = 20` (`sender.py:35`). Kesenjangan sudah ada dan folder mewarisinya.
3. Worker merangkai exception ke teks dengan nama class (`app.py:497`). Tanpa pemetaan, pengguna melihat `OfferTooLargeError: ...`.
4. `scan_folder` menghitung SHA-256 seluruh isi folder. Folder besar menunda OFFER dan bisa melewati batas waktu koneksi. Pre-flight ukuran header tidak mengukur waktu scan.
5. Allowlist memakai `realpath` (`app.py:57-59`). Root symlink harus ditolak supaya allowlist tidak memberi kesan aman pada path yang sebenarnya di luar.
6. `send_paths` yang salah mengklasifikasi symlink ke file sebagai file akan memanggil `send_files` dan mengikuti symlink saat fingerprint. Rekomendasi: gunakan `lstat` atau `is_symlink` pada diskriminasi awal.
7. `get_devices` mengambil snapshot dari discovery (`app.py:305-325`). Peer bisa offline di antara pemilihan dan pengiriman, seperti perilaku lama.
8. Perubahan `src/app.py` beririsan dengan Tahap 3. Perlu satu sesi atau koordinasi edit.

## 12. Urutan Pengerjaan yang Disarankan

1. Gunakan keputusan yang sudah tercatat di §11. Lokasi validator `path_rules.py` masih terbuka di Tahap 3 §4.6 dan diselesaikan bersama implementasi Tahap 3.
2. Implementasikan Tahap 2 dan Tahap 3 terlebih dahulu, atau pastikan keduanya sudah berada di working tree sebelum integration test folder dijalankan.
3. Ubah `src/app.py`: tambah `send_folder` dan `send_paths`, ekstrak `_peer_for_send` bila dipilih, lalu ubah `_send_worker` untuk menerima `folder_root` dan memanggil scanner.
4. Tambah pemetaan error di `_send_worker` untuk `OfferTooLargeError` dan error scanner. Pesan `OfferTooLargeError` menyarankan folder lebih kecil tanpa pemisahan otomatis, dan detail tetap di `last_error`.
5. Ubah `_approve` dan `get_transfer_status` untuk menyertakan `relative_path` bila tersedia dari Tahap 3.
6. Ubah `src/cli.py`: `HELP`, perintah `sendfolder`, dan pemakaian `pick_directory(title=...)`.
7. Ubah `src/tui/app.py`: tombol pick folder di `SendScreen` dan pemanggilan `send_paths`.
8. Tambah test di `tests/test_app.py`, `tests/test_main.py`, `tests/test_application_integration.py`, dan test TUI sesuai bagian 9.
9. Update `docs/struktur-file.md` pada commit yang sama bila file baru dibuat di `src/`.
10. Jalankan `python -m unittest discover -s tests -v` dengan interpreter proyek.
11. Pastikan seluruh test lama untuk file tunggal, multi-file, cancel, dan resume tetap lolos sebelum folder dianggap siap.

### Kriteria siap implementasi
- Semua dependency Tahap 1 sampai 3 tercatat. Keputusan open question Tahap 4 sudah diambil; satu item Tahap 3 tentang lokasi `path_rules.py` masih terbuka dan ditandai.
- Alur file, folder, cancel, dan resume memakai satu lifecycle yang sama.
- Picker belum ada yang baru, dan hasil picker diteruskan sebagai root ke scanner.
- Error pengguna tidak menampilkan nama class internal atau traceback.
- Test mencakup pemilihan file, pemilihan folder, pembatalan, folder kosong, nested directory, direktori kosong, koneksi gagal, cancel, kegagalan di tengah, dan kompatibilitas alur lama.
- Tidak ada perubahan kode pada tahap perencanaan ini.

## Catatan Penamaan

Nama `send_paths`, `send_folder`, dan `_peer_for_send` adalah usulan dan belum ada di kode. Path dokumen mengikuti pola `plans/6#-folder-refactor/4#-tahap4-application-integration.md`, konsisten dengan dokumen Tahap 1 sampai 3. Dokumen tahap sebelumnya tidak diubah.
