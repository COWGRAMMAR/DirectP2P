# Tahap 5: TUI Integration dan Testing Planning

Status: planning only. Tidak ada kode yang diubah, dibuat, atau dihapus.
Basis: pembacaan kode aktual di `src/` dan `tests/`, serta dokumen `plans/6#-folder-refactor/1#-tahap1-metadata-protocol-design.md`, `2#-tahap2-recursive-scanner-sender.md`, `3#-tahap3-protocol-receiver.md`, dan `4#-tahap4-application-integration.md`.
Fakta verifikasi: grep `send_folder|send_paths|scan_folder|root_name|relative_path|OfferTooLargeError|folder_scan|path_rules` di `src/` tidak menemukan hasil. Tahap 1 sampai 4 masih berupa dokumen. TUI belum memiliki alur folder. Seluruh rencana di bawah berangkat dari kondisi aktual tersebut.

## 1. Ringkasan Kondisi TUI Saat Ini

### 1.1 Struktur modul dan dokumentasi

- Modul TUI hanya `src/tui/app.py` (978 baris) dan `src/tui/__init__.py`.
- Test TUI hanya `tests/test_tui.py`.
- `docs/struktur-file.md` belum mencantumkan `src/picker.py`, direktori `src/tui/`, maupun `tests/test_tui.py`. Ini temuan dokumentasi yang perlu diperbaiki pada commit implementasi.

### 1.2 Layar dan navigasi

- `DirectP2PApp` (`src/tui/app.py:777`) adalah root app. `on_mount` (`:845`) melanggan event, memuat device, membuka `DeviceListScreen`, lalu memeriksa sesi interrupted (`:930`).
- `DeviceListScreen` (`:331`) menampilkan tabel peer, aktivitas transfer, dan tujuan. Enter membuka `MainScreen` (`:409-416`).
- `MainScreen` (`:446`) menampilkan label peer, status, baris transfer, log, tombol, dan command bar. Binding utama: `s` send, `y` accept, `n` reject, `p` pause, `x` cancel, `t` retry, `k` skip, `h` history, `escape` back, `q` quit (`:447-458`).
- Modal screen yang ada: `OfferScreen` (`:75`), `ConflictScreen` (`:108`), `SendScreen` (`:134`), `HistoryScreen` (`:186`), `HistoryDetailScreen` (`:250`), `InterruptedScreen` (`:282`).
- `HELP` (`:22-28`) berisi daftar command TUI. Belum ada command folder.

### 1.3 Alur pemilihan file dan perangkat

- `SendScreen` (`:134`) menerima `peer_name`. Isinya: Input `#paths` dengan placeholder `path1;path2` (`:144`), tombol `Pick files`, `Send`, `Cancel` (`:145-148`), dan Static `#error` (`:150`).
- `_paths` (`:153-155`) memecah input pada `;` atau newline. `_submit` (`:157-160`) memanggil `dismiss(paths)`. `action_cancel` (`:162-163`) memanggil `dismiss(None)`. `on_button_pressed` (`:168-183`) menangani tiga tombol; tombol `pick` memanggil `pick_files()` lalu mengisi input dengan `";".join(picked)`.
- Pembatalan picker file (`picked` kosong) membiarkan input tetap. Exception picker ditampilkan sebagai `picker: <exc>` di `#error`.
- `MainScreen._command_send` (`:643-667`) mendukung `send <path>...` dan `send --pick`; pada `--pick` memanggil `pick_files()` (`:646-649`), lalu `send_files` (`:660`). Pesan pembatalan `no files selected` (`:654`), exception `file picker unavailable` (`:651`).
- `MainScreen.action_send` (`:723-739`) membuka `SendScreen` dengan callback `done` (`:724-735`) yang memanggil `send_files` (`:728`) dan log `sending N file(s) to <peer>` (`:730-733`).
- Pemilihan perangkat lewat `DeviceListScreen._selected_device` (`:402`) dan `action_open_device` (`:409`) yang memanggil `open_main` (`:863`).
- Pemilihan tujuan memakai `_choose_destination` (`:66-72`) yang memanggil `pick_directory()` tanpa argumen title. Tombol `Folder` di `MainScreen` (`:475`) memanggil `_command_dest(["--pick"])` (`:541-542`), jadi tombol berlabel "Folder" yang sudah ada adalah pemilih tujuan, bukan pemilih folder sumber.

### 1.4 Tampilan progress

- `MainScreen._refresh_transfer` (`:502-531`) dipanggil tiap 1.0 detik dari `on_mount` (`:494`). Ia membaca `get_transfer_status`, menghitung total dan done dari `session.files`, menampilkan `state percent% (done/total)` di `#transfer`, dan status `busy= direction= error=` di `#status`.
- `DirectP2PApp._show_transfer` (`:942-971`) dipanggil dari event `transfer_updated` (`:888-890`). Ia menghitung total, done, speed dengan `time.monotonic()` dan `_transfer_start` (`:947-949`), percent (`:950`), ETA (`:951`), bar 20 karakter (`:952-953`), nama file pertama (`:956`), tambahan `(+N files)` bila lebih dari satu (`:957-958`), lalu `_set_transfer_text` (`:966-971`).
- `_set_transfer_text` (`:935-940`) memperbarui widget `#transfer-activity` di `DeviceListScreen`.
- Data progress berasal dari `Application._summarize` (`src/app.py:922-943`): per file ada `file_id`, `original_name`, `final_name`, `file_state`, `size_bytes`, `offset_bytes`. Direktori tidak ada di data ini.

### 1.5 Dialog konfirmasi dan error

- `OfferScreen` (`:75-99`) menampilkan `Incoming transfer from <peer_device_id>` dan daftar `f.get("name", "?")` (`:85-88`). Tidak menampilkan ukuran, root, jumlah direktori, atau daftar relative path.
- `ConflictScreen` (`:108-132`) menampilkan nama dan destination, dengan pilihan overwrite, rename, skip.
- Error command ditampilkan lewat `run_command` (`:553-625`) yang menangkap `Exception` dan menulis `str(exc)` (`:624-625`), serta blok `try` di `_command_send` (`:659-667`) dan `_command_dest` (`:675-679`). Tidak ada traceback yang ditulis ke layar.
- `_handle_event` (`:876-904`) menangani `transfer_finished` (`:891-904`): mengambil `status` dan `error`, menghitung `state` (`:894`), menulis teks `Transfer <state>` plus error (`:895-898`), dan menulis `finished ... error=...` ke log MainScreen (`:899-904`).
- Baris `:894` berbunyi `state = status.get("session_state") or "Failed" if error else "Completed"`. Operator `if ... else` menangkap seluruh ekspresi di kirinya, sehingga saat `error` None nilai state selalu `"Completed"`, termasuk saat `status` berisi `Cancelled`. Ini bug tampilan yang perlu diperbaiki.

### 1.6 Integrasi dengan application layer

- TUI memanggil metode Application: `get_devices`, `get_receive_dir`, `set_receive_dir`, `get_transfer_status`, `get_resumable_sessions`, `get_transfer_history`, `accept_transfer`, `reject_transfer`, `cancel_transfer`, `pause_transfer`, `retry_file`, `skip_file`, `resolve_conflict`, `send_files`, `resume_transfer`, `subscribe_events`.
- Event yang dikonsumsi TUI: `peers_changed` (`:877-881`), `offer_received` (`:882-884`), `conflict_received` (`:885-887`), `transfer_updated` (`:888-890`), `transfer_finished` (`:891-904`).
- Event dikirim dari thread aplikasi; `_on_app_event` (`:873-874`) memanggil `call_from_thread` lewat `_call` (`:867-871`) agar aman dari thread lain.
- `Application.send_files` (`src/app.py:327`) belum punya padanan `send_paths` atau `send_folder`. `get_transfer_status` (`:780-824`) mengembalikan `pending_offer.files` sebagai daftar nama saja (`:794`), sedangkan event `offer_received` membawa daftar dict `{file_id, name, size, sha256}` (`:633-657`). `OfferScreen` memakai data event, bukan `pending_offer`.

### 1.7 Test TUI yang ada

- `tests/test_tui.py` berisi `FakeApplication` (`:14`) dengan `send_files` (`:78`) dan lima smoke test `TuiSmokeTests` (`:95`): layar awal, pilih device, tombol modal `s` dan `h`, command bar `pause`, dan command `dest` (`:96-168`).
- Belum ada test untuk alur send, tombol picker, tampilan progress, error, atau folder.

### 1.8 Konflik dokumen Tahap 1-4 dan kode

| # | Isi dokumen | Kondisi kode | Rekomendasi |
|---|---|---|---|
| K1 | Tahap 4 merencanakan `send_paths` dan `send_folder` di Application | Keduanya belum ada di `src/app.py` | TUI baru memakai `send_paths` setelah Tahap 4 diimplementasikan |
| K2 | Tahap 4 §3.2 menyebut TUI mengirim "mode dikirim bersama hasil screen" | `SendScreen` (`:134`) bertipe `ModalScreen[list]` dan mengembalikan daftar path saja | Cukup kirim daftar path dan biarkan `send_paths` membedakan folder, jadi tidak perlu field mode |
| K3 | Tahap 4 open question 2 menyarankan tombol baru di `SendScreen` | `MainScreen` sudah punya tombol berlabel `Folder` untuk tujuan (`:475`, `:541-542`) | Tombol baru di `SendScreen` diberi label `Pick folder`; tombol `Folder` di `MainScreen` tidak diubah |
| K4 | Tahap 4 §8 menjanjikan info `<n> symlink(s) skipped` | Dataclass hasil scanner Tahap 2 §2.4 hanya punya `root_name`, `files`, `directories`, `file_count`, `directory_count`, tanpa jumlah symlink yang dilewati | Tambah field hitungan symlink yang dilewati pada hasil scanner (keputusan Tahap 5) |
| K5 | Tahap 4 §11 open question 3 menaruh scan di worker | Tidak ada API Application untuk preview sebelum transfer | Preview memakai metode Application baru `preview_folder` (keputusan Tahap 5) |
| K6 | Tahap 4 §2 merencanakan `relative_path` pada payload `_approve` dan `get_transfer_status` | `root_name` dan jumlah direktori tidak disebut untuk payload | Bila `OfferScreen` dan status folder ingin menampilkan root, payload perlu ikut membawa `root_name` dan hitungan direktori |
| K7 | Tahap 4 §11 open question 6 tidak menambah cancel outgoing | `cancel_transfer` (`src/app.py:730-747`) hanya bekerja untuk arah incoming | TUI tetap menampilkan batasan ini; cancel outgoing tidak dibuat di Tahap 5 |
| K8 | Tahap 4 §9.4 menyebut test TUI untuk tombol folder | `FakeApplication` (`tests/test_tui.py:14`) belum punya `send_paths` | Tambah `send_paths` di `FakeApplication` saat TUI pindah ke `send_paths` |
| K9 | Aturan repo mewajibkan `docs/struktur-file.md` sinkron | `src/picker.py`, `src/tui/`, `tests/test_tui.py` belum tercantum | Perbarui pada commit implementasi |

## 2. Daftar File dan Fungsi yang Perlu Diubah

| File | Fungsi atau bagian | Perubahan |
|---|---|---|
| `src/tui/app.py` | `HELP` (`:22`) | Sebut bahwa path folder juga diterima oleh `send` |
| `src/tui/app.py` | `SendScreen` (`:134-183`) | Tambah tombol `Pick folder`, preview Static, dan pemanggilan `preview_folder` bila tersedia |
| `src/tui/app.py` | `MainScreen._command_send` (`:643-667`) | Kirim lewat `send_paths`; tangani folder path dan pesan error |
| `src/tui/app.py` | `MainScreen.action_send` (`:723-739`) | Callback `done` memanggil `send_paths` |
| `src/tui/app.py` | `MainScreen._refresh_transfer` (`:502-531`) | Tampilkan file aktif dan hitungan file selesai/total untuk folder |
| `src/tui/app.py` | `MainScreen._command_status` (`:704-721`) | Tampilkan root dan path relatif bila ada |
| `src/tui/app.py` | `OfferScreen` (`:75-99`) | Tampilkan root, jumlah file, jumlah direktori, dan total ukuran untuk offer folder |
| `src/tui/app.py` | `DirectP2PApp._handle_event` (`:876-904`) | Perbaiki perhitungan `state` di `:894`; tampilkan error yang ramah pengguna |
| `src/tui/app.py` | `DirectP2PApp._show_transfer` (`:942-971`) | Pilih file aktif, tampilkan relative path, hitungan file selesai dan tersisa |
| `src/picker.py` | `pick_directory` (`:14`) | Tidak diubah; dipakai dengan `title="Select source folder"` |
| `src/app.py` | `send_paths` (Tahap 4) | Dependency; TUI memanggilnya |
| `src/app.py` | `preview_folder` (usulan baru) | Menyediakan angka preview untuk TUI |
| `src/app.py` | `_approve` (`:632`), `get_transfer_status` (`:780`) | Sertakan `root_name` dan hitungan direktori bila Tahap 3-4 menyediakannya |
| `src/app.py` | `_send_worker` (`:454-519`) | Dependency Tahap 4 untuk pesan error ramah pengguna dan ringkasan hasil |
| `src/transfer/folder_scan.py` | Hasil scan (Tahap 2) | Tambah hitungan symlink yang dilewati bila peringatan preview dipilih |
| `tests/test_tui.py` | `FakeApplication` (`:14`) dan test | Tambah `send_paths`, `preview_folder`, dan test baru bagian 9 |
| `docs/struktur-file.md` | Blok `src/` dan `tests/` | Tambah `src/picker.py`, `src/tui/`, `tests/test_tui.py` |
| `src/transfer/sender.py`, `receiver.py`, `protocol.py`, `storage/*` | - | Tidak diubah di Tahap 5; dikerjakan Tahap 1-3 |

Catatan: `preview_folder` disetujui dibuat sebagai fungsi publik di Application (keputusan Tahap 5 open question 1). Namanya masih usulan dan belum ada di kode. Semua perubahan pada `src/app.py` adalah perluasan Tahap 4, bukan logic baru di TUI.

## 3. Rencana Integrasi Pemilihan File dan Folder

### 3.1 Pemilihan file tunggal dan banyak file

- Alur lama dipertahankan: tombol `Pick files` memanggil `pick_files()`, mengisi input dengan `;`, lalu `Send` memanggil `send_paths` dan berakhir di `send_files`.
- `_paths` (`:153`) tetap memecah `;`. Pembatalan picker membiarkan input. Exception picker tampil di `#error`.
- Tidak membuat file picker baru. `pick_files` (`src/picker.py:1`) sudah ada.

### 3.2 Pemilihan folder sumber

- Tambah tombol `Pick folder` pada `SendScreen`. Handler memanggil `pick_directory(title="Select source folder")` (`src/picker.py:14`), lalu menaruh path hasilnya ke Input `#paths`. `pick_directory` sudah menerima `title` dan memakai `mustexist=True` (`:21`).
- Pembatalan picker (`pick_directory` mengembalikan `None`, `:22`) tidak mengubah input dan tidak menampilkan error. Ini mengikuti perilaku tombol pick file yang sekarang.
- Exception picker ditampilkan sebagai `folder picker unavailable: <exc>` di `#error`, tanpa traceback. Pola ini sejajar dengan `_command_dest` (`tui/app.py:677-679`) dan Tahap 4 §8.
- TUI tidak membuat folder picker sendiri dan tidak mengklasifikasi file versus folder untuk logika transfer. Klasifikasi dilakukan `send_paths` di application layer (Tahap 4 §3.3).
- Untuk informasi tampilan, TUI boleh menandai sumber pilihan dengan nama path yang ditampilkan saja. Bila `preview_folder` tersedia, label jenis (file atau folder) boleh diambil dari hasil preview, bukan dari `os.path.isdir` di TUI.

### 3.3 Pembedaan file dan folder di UI

- Input tetap satu field teks. Path folder tunggal terisi sebagai satu path.
- Pada `SendScreen`, tampilkan baris preview (`#preview`) yang menyebut jenis sumber bila preview tersedia. Tanpa preview, TUI hanya menampilkan path yang dipilih.
- Campuran file dan folder ditolak oleh `send_paths` dengan `ApplicationError`; TUI menampilkan pesannya di `#error` atau log.
- Path folder yang diketik manual (`send <folder-path>`) diproses sama karena `send_paths` juga dipakai di command `send`.

### 3.4 Batasan delimiter

- `_paths` memecah input pada `;`. Path yang mengandung `;` akan terpotong. Batasan ini sudah ada untuk file. Keputusan: hasil picker disimpan di luar mekanisme parsing `_paths` agar `;` tidak dianggap pemisah. Input manual tetap memakai `;` sebagai delimiter (open question 9).

### 3.5 Sebelum transfer dimulai

- Setelah pengguna menekan `Send`, `SendScreen` ditutup dan `MainScreen` memanggil `send_paths`. Pesan `sending N file(s)` lama dipertahankan untuk daftar file. Untuk satu folder, pesan diganti `sending folder <name> to <peer>`.
- Bila `send_paths` melempar `ApplicationError` (path bukan file/folder, allowlist, peer offline, sesi sibuk), pesan ditulis ke log MainScreen tanpa traceback.

## 4. Rencana Transfer Preview dan Confirmation

### 4.1 Data yang dibutuhkan dan ketersediaannya

| Informasi | Sumber saat ini | Perubahan yang diperlukan |
|---|---|---|
| Nama root folder | Basename path pilihan di TUI, atau `root_name` hasil scanner | Tampilkan dari hasil `preview_folder`; tanpa itu basename path |
| Jumlah file | Tidak tersedia sebelum scan | `preview_folder` memanggil scanner dan mengembalikan `file_count` |
| Jumlah direktori | Tidak tersedia sebelum scan | `preview_folder` mengembalikan `directory_count` |
| Total ukuran file | Tidak tersedia sebelum scan | `preview_folder` mengembalikan total `size` dari metadata scanner |
| Peringatan symlink dilewati | Tidak tersedia | Scanner perlu menghitung `skipped_symlinks` (Tahap 2 §2.4 belum punya field ini). Keputusan: field ditambahkan ke hasil scanner (open question 10) dan preview mengembalikannya |
| Peringatan OFFER melebihi 32 KiB | Tidak tersedia sebelum scan | Preview menghitung ukuran header dengan helper `header_size` (Tahap 2 §6.1) atau sender pre-flight. TUI menampilkan peringatan bila hasil preview melewati `MAX_HEADER` 32768 |

### 4.2 Metode Application yang dibutuhkan

- Buat metode publik `Application.preview_folder(root)` (keputusan open question 1) yang memvalidasi root dengan aturan yang sama seperti `send_folder` (ada, direktori, bukan symlink, allowlist), memanggil scanner, lalu mengembalikan data: `root_name`, `file_count`, `directory_count`, `total_size`, `skipped_symlinks`, dan `header_bytes` atau flag kelebihan batas.
- `preview_folder` adalah fungsi application layer, bukan TUI. TUI memanggilnya dan menampilkan hasil.
- Keputusan: scan diulang di worker saat `send_folder`. Tidak ada mekanisme penggunaan ulang hasil scan, untuk menghindari risiko file berubah antara preview dan pengiriman (open question 3).
- Preview memakai scan ringan tanpa SHA-256 bila scanner mendukung parameter mode. Bila scanner belum mendukung, biaya scan penuh diterima (keputusan open question 2).
- Preview tidak memakai ulang hasil scan. Angka yang ditampilkan di `#preview` hanya informasi; keputusan transfer tetap memakai hasil scan worker.

### 4.3 Tampilan konfirmasi

- Perluas `SendScreen` dengan Static `#preview`. Setelah folder dipilih, isi `#preview` dengan baris ringkas, contoh:
  - `Folder: Project`
  - `Files: 120   Directories: 14   Size: 43.2 MB`
  - `Warning: 2 symlink(s) skipped`
  - `Warning: offer is 34100 bytes, limit 32768 bytes; split the folder`
- Pengguna mengonfirmasi dengan tombol `Send` yang sudah ada. Tidak menambah layar modal baru selama `SendScreen` masih mencukupi. Bila preview butuh waktu, `#preview` menampilkan `scanning...` sampai hasil tersedia.
- Preview tidak boleh menghentikan UI. Jalankan preview di latar belakang dengan Textual `run_worker` selama sesuai pola worker yang sudah dipakai, lalu perbarui `#preview` dari thread UI. Keputusan: tidak menambah dependency baru atau sistem threading sendiri tanpa kebutuhan (open question 11).
- Konfirmasi penerimaan (incoming): `OfferScreen` (`:75`) perlu menampilkan `root_name`, jumlah file, jumlah direktori, dan total ukuran bila payload menyediakannya. Payload `_approve` (`src/app.py:642-658`) dan event `offer_received` perlu membawa `root_name` dan hitungan direktori. Keputusan: field ditambahkan secara aditif (open question 6), dengan fallback daftar nama bila field tidak ada.
- Folder dengan `files` kosong: `OfferScreen` perlu menampilkan `0 file(s), N directory(es)` dan nama root, bukan daftar kosong.

## 5. Rencana Transfer Progress UI

### 5.1 Sumber data

- Progress tetap memakai `transfer_updated` yang dipancarkan `_poll_loop` (`src/app.py:889-920`) dengan data `_summarize` (`:922-943`). Tidak ada sistem progress baru.
- Direktori tidak masuk `session.files`, sehingga progress dihitung dari byte file saja. Ini sesuai Tahap 3 §5.4: direktori bukan entitas state.
- `_show_transfer` sudah menghitung percent, speed, ETA, dan bar (`tui/app.py:947-953`). Logika ini dipertahankan.

### 5.2 Perubahan tampilan untuk folder

- File aktif: ganti `files[0]` (`:956`) menjadi file pertama dengan `file_state != "Completed"`, atau file terakhir bila semua selesai. Nama yang ditampilkan adalah `original_name`; pada folder nilainya path relatif (Tahap 3 §5.2).
- Hitungan file: tampilkan `completed/total file(s)` dari `file_state == "Completed"` dibanding `len(files)`. Indikator `(+N files)` lama dipertahankan untuk plain multi-file.
- Status direktori: tidak ditampilkan per direktori karena tidak ada di session. Root folder dapat ditampilkan dari state view TUI (`preview_folder` atau payload offer) selama transfer aktif, tanpa disimpan di database.
- Folder kosong (`files` kosong): total 0. `_show_transfer` sudah memakai percent 100 untuk total 0 (`:950`). Tampilkan `state 100% (0/0)` atau `no files` sesuai sesi.
- `MainScreen._refresh_transfer` (`:502-531`) juga menampilkan file aktif dan hitungan file dengan aturan yang sama agar konsisten dengan `DeviceListScreen`.

### 5.3 Selesai, gagal, dan dibatalkan

- `transfer_finished` (`:891-904`) tetap menjadi jalur penutup. Perbaiki `:894` menjadi `state = status.get("session_state") or ("Failed" if error else "Completed")` agar `Cancelled` dan `Interrupted` tampil benar.
- Untuk folder yang selesai atau gagal, tampilkan ringkasan file dari `status` bila ada. Saat ini event `transfer_finished` outgoing membawa `status` hanya untuk kondisi cancel (`src/app.py:516`). Keputusan: Application menambahkan informasi status ketika gagal agar TUI dapat menampilkan hasil parsial, termasuk file yang berhasil dikirim sebelum kegagalan (open question 8).

## 6. Rencana Cancellation dan Error UI

### 6.1 Pembatalan

- TUI sudah memanggil `cancel_transfer` lewat `action_cancel` (`:753-755`) dan command `cancel` (`:585-590`). Pesan `no active incoming transfer` dipertahankan.
- `Application.cancel_transfer` (`src/app.py:730-747`) hanya bekerja untuk arah incoming. Cancel outgoing di tengah transfer belum didukung (keputusan Tahap 4 open question 6). Keputusan Tahap 5: tidak menambahkan cancel outgoing. TUI menampilkan bahwa pembatalan saat menunggu approval belum didukung, tanpa mekanisme baru (open question 7).
- Cancel incoming pada folder memakai jalur yang sama dengan file: `_cancel_session` di receiver. Direktori yang sudah dibuat tidak dihapus (Tahap 3 §6). TUI tidak menampilkan janji pembersihan direktori.

### 6.2 Pemetaan kondisi error ke tampilan

| Kondisi | Titik deteksi | Perilaku TUI |
|---|---|---|
| Metadata tidak valid | `_parse_offer` receiver, lalu REJECT, lalu `OfferRejected` di sender | Tampilkan teks dari `transfer_finished.error` atau `last_error`; tanpa traceback |
| Path traversal | `_parse_offer` receiver | Sama seperti metadata tidak valid |
| OFFER melebihi 32 KiB | Pre-flight sender (`OfferTooLargeError`) | Tampilkan pesan dari `transfer_finished.error`; sebut batas, ukuran, jumlah file, direktori, dan saran memisahkan folder (Tahap 4 §8) |
| Direktori gagal dibuat | `_serve` atau `_serve_resume` receiver | REJECT `RECEIVER_ERROR` hingga ke sender; tampil lewat `transfer_finished.error` |
| File gagal ditulis (disk penuh) | `PartFileWriter.write_chunk`, `FILE_FAILED` `FILE_ERROR` | Sesi `Failed`; tampil lewat `transfer_finished.error` dan status |
| Koneksi terputus | `_receive_chunks` atau `_connect` | Sesi `Interrupted` atau error worker; tampil di `#transfer` dan log |
| Hasil transfer parsial | Sebagian file `Completed`, lainnya `Failed` | Tampilkan jumlah file selesai dari `status.files` bila tersedia; lihat K-risiko status outgoing |
| Picker error | Tkinter exception | `folder picker unavailable: <exc>` di `#error` |
| Error internal tak dikenal | Worker fallback | Teks ramah pengguna dari Tahap 4; detail tetap di `last_error` |

### 6.3 Aturan teks error di TUI

- TUI tidak menampilkan traceback. Penanganan `except Exception` di `run_command` (`:624-625`) dan callback `done` (`:724-735`) sudah memenuhi ini.
- TUI tidak merakit pesan error sendiri untuk kondisi transfer. Pemetaan `ClassName: message` menjadi teks manusia dilakukan di Application (`_send_worker` `src/app.py:497` dan `_on_offer` `:628`, sesuai Tahap 4 §8.1). TUI hanya menampilkan string yang diterima.
- Bila Tahap 4 belum diimplementasikan, teks `ClassName: message` tetap muncul. Ini dicatat sebagai risiko dependency.

## 7. Integrasi dengan Application Layer

### 7.1 Pembagian tanggung jawab

- TUI: menangani input, menampilkan layar, memanggil API Application, melanggan event, memperbarui widget. TUI tidak memanggil scanner, validator path, protokol, atau engine transfer.
- Application: memvalidasi path dan peer, memilih `send_files` atau `send_folder`, menjalankan scan dan sender di worker, memancarkan event, memetakan error.
- Scanner, sender, receiver: tidak diubah di Tahap 5.

### 7.2 Metode Application yang dipanggil TUI

| Kebutuhan TUI | Metode Application |
|---|---|
| Kirim file atau folder | `send_paths` (Tahap 4) |
| Preview folder | `preview_folder` (keputusan Tahap 5) |
| Status dan progress | `get_transfer_status`, event `transfer_updated` |
| Offer masuk | event `offer_received`, `accept_transfer`, `reject_transfer` |
| Konflik | event `conflict_received`, `resolve_conflict` |
| Cancel, pause, retry, skip | `cancel_transfer`, `pause_transfer`, `retry_file`, `skip_file` |
| Resume | `get_resumable_sessions`, `resume_transfer` |
| Riwayat | `get_transfer_history` |
| Tujuan | `get_receive_dir`, `set_receive_dir` |
| Device | `get_devices`, event `peers_changed` |

### 7.3 State UI

- TUI hanya menyimpan state tampilan: device terpilih, isi `SendScreen`, `_transfer_start` untuk menghitung speed (`tui/app.py:843`), dan ringkasan preview terakhir.
- Transfer state tetap di Application dan storage. TUI tidak menyimpan status transfer.
- Pembaruan progress tetap lewat `call_from_thread` (`:867-871`), mekanisme yang sudah ada.

### 7.4 Penanganan hasil

- Error sinkron dari `send_paths` atau `preview_folder` dilempar sebagai `ApplicationError` dan ditangkap di command atau callback, lalu ditulis ke log atau `#error`.
- Error asinkron dan hasil dikirim lewat `transfer_finished`; TUI menampilkan `error` dan `status` dari event.
- TUI tidak memanggil `send_files` langsung untuk folder. Semua lewat `send_paths`.

## 8. Strategi Backward Compatibility

| Skenario | Perubahan | Dampak ke pengguna lama |
|---|---|---|
| File tunggal via TUI | `SendScreen` -> `send_paths` -> `send_files` | Tidak ada; teks `sending 1 file(s)` dipertahankan |
| Multi-file via TUI | Sama | Tidak ada |
| Folder via TUI | Tombol `Pick folder` dan input folder | Menambah kontrol; tombol dan command lama tidak berubah |
| Pemilihan device | Tidak diubah | Tidak ada |
| `OfferScreen` plain | Tetap menampilkan daftar nama | Tidak ada |
| `OfferScreen` folder | Menampilkan root dan hitungan bila payload menyediakan | Field baru bersifat aditif; fallback ke daftar nama |
| Progress plain | `_show_transfer` tetap menampilkan nama pertama dan `(+N files)` | Tidak ada |
| Progress folder | File aktif dan hitungan file | Tidak mengubah plain multi-file |
| Cancel | Tetap incoming-only | Tidak ada; teks batasan ditambah |
| Navigasi menu dan command | `HELP` ditambah catatan folder; command lama tidak diubah | Tidak ada |
| `SendScreen` return value | Tetap daftar path | Callback lama tetap cocok |
| `FakeApplication` di `tests/test_tui.py` | Tambah `send_paths` delegasi ke `send_files` | Test lama tetap lulus |
| Fake app di `tests/test_main.py:49` | Tidak disentuh; CLI memakai jalurnya sendiri | Tidak ada |
| Protokol, storage, state | Tidak disentuh | Tidak ada |

Catatan: tombol `Folder` yang ada di `MainScreen` tetap mengubah tujuan (perilaku lama). Tombol `Pick folder` berada di dalam `SendScreen`, jadi tidak ada dua tombol bernama sama di layar yang sama.

## 9. Testing Plan

Semua test dijalankan dengan `python -m unittest discover -s tests -v` di env proyek.

### 9.1 Test UI, `tests/test_tui.py`

Memakai Textual `run_test()` dan `FakeApplication` yang sudah ada (`:14`).

- Pemilihan single file: tombol `Pick files` memanggil picker palsu dan mengisi input; `Send` menghasilkan `send_paths` dengan daftar satu file.
- Pemilihan multiple files: input `a;b` menghasilkan `send_paths` dengan dua path; teks `sending 2 file(s)` ada di log.
- Pemilihan folder: tombol `Pick folder` memanggil `pick_directory` dengan title sumber dan mengisi input; `Send` memanggil `send_paths` dengan satu path folder.
- Pembatalan picker: `pick_directory` mengembalikan `None` tidak mengubah input dan tidak memanggil `send_paths`.
- Picker error: exception menampilkan `folder picker unavailable:` di `#error` tanpa traceback.
- Preview informasi folder: `FakeApplication.preview_folder` mengembalikan counts, size, symlink, dan flag header. `#preview` menampilkan root, jumlah file, direktori, ukuran, dan peringatan. Tanpa preview, `#preview` hanya menampilkan path.
- Preview error: exception preview ditampilkan di `#error`.
- Transfer folder: event `transfer_updated` dengan relative path file menampilkan file aktif, persentase, dan hitungan selesai/total.
- Progress folder dengan `files` kosong tidak membagi nol dan menampilkan state yang benar.
- Cancellation: `action_cancel` memanggil `cancel_transfer`; bila false menampilkan `no active incoming transfer`. Event `transfer_finished` dengan status `Cancelled` menampilkan `Transfer cancelled`, bukan `Transfer completed`.
- Error display: `transfer_finished` dengan `error` menampilkan teks error dan tidak menampilkan traceback.
- `OfferScreen` folder: menampilkan root, jumlah file, jumlah direktori; offer plain tetap daftar nama; offer folder dengan `files` kosong tidak menampilkan daftar kosong.
- Navigasi: test lama layar awal, pilih device, modal `s` dan `h`, command `pause`, command `dest` tetap lulus.

### 9.2 Batas dengan test application

- Test `send_paths` (dispatch folder versus file), `preview_folder`, pemetaan `OfferTooLargeError`, dan payload `root_name` adalah test application layer (`tests/test_app.py` dan `tests/test_application_integration.py`), bukan test TUI. Lihat Tahap 4 §9.
- Test TUI memakai `FakeApplication`, jadi tidak menguji scanner, sender, atau receiver secara nyata.

### 9.3 Batas dengan test transfer engine

- Test struktur folder di sisi tujuan, direktori kosong, symlink, path traversal, batas 32 KiB, resume, dan kompatibilitas protokol adalah test Tahap 2, 3, dan 4. Test TUI tidak menduplikasinya.
- Satu integration test end-to-end folder lewat loopback ada di Tahap 4 §9.3 setelah Tahap 2 dan 3 diimplementasikan.

### 9.4 Lintas platform

- Test picker memakai monkeypatch modul `src.picker` agar tidak membuka jendela Tkinter.
- Test symlink (bila ditambahkan di suite engine) memakai probe `os.symlink` dan `unittest.skipTest` bila gagal karena hak akses (Tahap 2 §2.6).
- Perbandingan path memakai `.as_posix()`.

## 10. Dependency terhadap Tahap 1-4

| Dependency | Sumber | Dampak ke Tahap 5 |
|---|---|---|
| Field `root_name`, `directories`, `relative_path` | Tahap 1 §3.2 | Dasar preview, progress, dan OfferScreen folder |
| Aturan path wire dan invariant | Tahap 1 §3.3, §3.4 | Tidak dipakai di TUI; divalidasi application dan receiver |
| `scan_folder` dan dataclass hasil | Tahap 2 §2.4 | Dipakai `preview_folder`; field hitungan symlink ditambahkan (keputusan Tahap 5) |
| Helper `header_size` | Tahap 2 §6.1 | Dipakai preview untuk peringatan 32 KiB |
| `OfferTooLargeError` | Tahap 2 §6.2 | Dipetakan Application ke pesan preview atau `transfer_finished` |
| `OfferFile.relative_path`, `Offer.root_name`, `Offer.directories` | Tahap 3 §4.1 | Menentukan data progress (`original_name` berisi path relatif) dan payload offer |
| Receiver membuat root dan direktori | Tahap 3 §4.3 | Struktur tujuan baru benar setelah diimplementasikan |
| `send_paths` dan `send_folder` | Tahap 4 §2, §4 | Entry point TUI untuk file dan folder |
| Pemetaan error ramah pengguna di `_send_worker` | Tahap 4 §8.1 | Teks `transfer_finished.error` tanpa nama class |
| Payload `_approve` dan `get_transfer_status` | Tahap 4 §2, §5.1 | Perlu tambahan `root_name` dan hitungan direktori untuk OfferScreen dan status |
| `pick_directory(title=...)` | `src/picker.py:14` | Sudah tersedia; tidak perlu perubahan |
| `resume_transfer` | `src/app.py:369` | TUI sudah memanggilnya; resume folder mengikuti Tahap 2-4 |
| `docs/struktur-file.md` | `docs/struktur-file.md` | Perlu pembaruan karena entri TUI belum ada |

### 10.1 Koordinasi edit

- `src/tui/app.py` hanya disentuh Tahap 5. Tahap 4 menyebut perubahan TUI tetapi belum dikerjakan, jadi tidak ada konflik file dengan tahap lain.
- `src/app.py` disentuh Tahap 4 dan kemungkinan perluasan Tahap 5 (`preview_folder`, payload root). Bila dikerjakan terpisah, Tahap 5 menunggu Tahap 4.
- `src/transfer/folder_scan.py` (Tahap 2) memerlukan field `skipped_symlinks` (keputusan Tahap 5); koordinasi dengan pemilik Tahap 2.

## 11. Open Questions dan Risiko Implementasi

### Keputusan open question Tahap 5

Kedua belas open question sudah dijawab. Keputusan Tahap 4 dipakai sebagai acuan bila beririsan.

1. `preview_folder` di Application: disetujui. Dibuat sebagai fungsi publik di Application agar TUI tidak perlu memanggil scanner secara langsung.
2. Mode scanning preview: scan ringan tanpa SHA-256 bila memungkinkan melalui parameter mode scanner. Preview tidak perlu menghitung hash karena belum ada transfer yang dimulai. Bila scanner belum mendukung, biaya scan penuh masih dapat diterima.
3. Penggunaan ulang hasil preview: scan ulang di worker saat `send_folder`. Tidak ada mekanisme penggunaan ulang hasil scan, untuk menghindari risiko file berubah antara preview dan pengiriman.
4. Mode folder di `SendScreen`: cukup teruskan daftar path. `send_paths` membedakan file dan folder (selaras K2 dan keputusan Tahap 4 open question 4).
5. Preview dan konfirmasi: perluas `SendScreen` menggunakan state `#preview`. Tidak perlu membuat modal screen baru (selaras keputusan Tahap 4 open question 2).
6. Payload `_approve` dan event `offer_received`: tambahkan `root_name` dan jumlah direktori secara aditif agar `OfferScreen` dapat menampilkan informasi folder tanpa merusak payload lama.
7. Cancel outgoing: tidak perlu ditambahkan pada Tahap 5. TUI cukup menampilkan bahwa pembatalan saat menunggu approval belum didukung (selaras keputusan Tahap 4 open question 6).
8. Ringkasan `transfer_finished`: tambahkan informasi status ketika gagal agar TUI dapat menampilkan hasil parsial, termasuk file yang berhasil dikirim sebelum kegagalan.
9. Path mengandung `;`: hasil picker disimpan di luar mekanisme parsing `_paths` agar `;` tidak dianggap pemisah. Input manual tetap menggunakan `;` sebagai delimiter.
10. `skipped_symlinks`: field ditambahkan ke hasil scanner agar Application dan TUI dapat menampilkan jumlah symbolic link yang dilewati.
11. Async preview: gunakan mekanisme bawaan Textual, terutama `run_worker`, selama sesuai dengan pola worker yang sudah digunakan. Tidak menambahkan dependency baru atau membuat sistem threading sendiri tanpa kebutuhan.
12. Label tombol dan `HELP`: gunakan label `Pick folder` dan tambahkan keterangan singkat di `HELP` bahwa path folder dapat digunakan sebagai sumber transfer.

Catatan: keputusan Tahap 4 yang beririsan tetap berlaku, termasuk pemetaan error di Application (keputusan Tahap 4 nomor 8), `pick_directory(title=...)` (nomor 9), dan pesan `OfferTooLargeError` yang menyarankan folder lebih kecil tanpa pemisahan otomatis (nomor 10).

### Risiko implementasi

1. Tahap 1-4 belum diimplementasikan. Folder transfer via TUI tidak berjalan end to end tanpa itu.
2. Preview scan dapat memblokir UI bila dipanggil sinkron. Mitigasi: `run_worker` (keputusan 11) dan tampilkan `scanning...`.
3. Scan penuh untuk preview menghitung SHA-256 dan memperlambat mulai transfer. Mitigasi: scan ringan tanpa hash (keputusan 2); hasil tidak dipakai ulang (keputusan 3).
4. Cancel outgoing tidak tersedia. Pengguna yang menekan cancel saat mengirim folder tidak menghentikan transfer. Mitigasi: teks batasan yang jelas.
5. Tanpa pemetaan error Tahap 4, TUI menampilkan `OfferTooLargeError: ...` atau `ProtocolError: ...`. Mitigasi: selesaikan Tahap 4 §8.1.
6. Bug state di `tui/app.py:894` menampilkan `Completed` untuk sesi `Cancelled`. Perbaiki sebelum merilis alur cancel folder.
7. `get_transfer_status.pending_offer.files` (nama saja) dan event `offer_received.files` (dict) berbeda bentuk. Jangan mencampur keduanya; `OfferScreen` memakai data event.
8. Pemecahan `;` di `_paths` memotong path yang mengandung `;`. Mitigasi: simpan hasil picker terpisah (keputusan 9).
9. Hasil parsial outgoing tidak tersedia di event `transfer_finished` saat ini. Mitigasi: ringkasan status ditambahkan di Application (keputusan 8).
10. `docs/struktur-file.md` belum mencantumkan TUI, `picker.py`, dan `test_tui.py`. Perbarui pada commit implementasi.
11. `Contract` `SendScreen` dipakai di test dan kode; perubahan signature harus aditif. Mitigasi: parameter opsional di akhir dan default None.
12. Perilaku symlink dan path panjang bergantung platform; preview di TUI bisa menampilkan angka yang kemudian gagal di receiver. Mitigasi: teruskan pesan error receiver ke TUI.

## 12. Urutan Pengerjaan yang Disarankan

1. Open question 1 sampai 12 sudah diputuskan. Lihat §11.
2. Pastikan Tahap 1-4 sudah diimplementasikan atau berada di working tree, terutama `send_paths`, scanner, receiver folder, dan pemetaan error.
3. Extended Application: tambah `preview_folder`, perluas payload `_approve`/`get_transfer_status` dengan `root_name` dan hitungan direktori, dan sertakan ringkasan `status` di `transfer_finished` (keputusan 8).
4. Extended scanner: tambah `skipped_symlinks` (keputusan 10).
5. Ubah `src/tui/app.py` `SendScreen`: tombol `Pick folder`, `#preview`, pemanggilan `pick_directory(title=...)`, penanganan error picker.
6. Ubah `MainScreen._command_send` dan `action_send` untuk memanggil `send_paths`; pertahankan pesan lama untuk file.
7. Ubah `OfferScreen` untuk menampilkan root dan hitungan folder dengan fallback daftar nama.
8. Perbaiki `_show_transfer` dan `_refresh_transfer`: file aktif, relative path, hitungan file, dan perbaikan state di `:894`.
9. Tambah teks batasan cancel outgoing di `action_cancel` dan command `cancel`.
10. Perbarui `FakeApplication` di `tests/test_tui.py` dan tambah test bagian 9.
11. Perbarui `docs/struktur-file.md` pada commit yang sama.
12. Jalankan seluruh test dan pastikan test alur file lama tetap lulus.

### Kriteria siap implementasi

- Integrasi pemilihan file, multi-file, dan folder memakai `pick_files`, `pick_directory`, dan `send_paths` yang sudah ada.
- Preview folder hanya menampilkan data yang benar-benar dikembalikan Application.
- Progress folder memakai `transfer_updated` dan `_summarize` tanpa sistem progress baru.
- Cancel dan error menampilkan teks ramah pengguna tanpa traceback dan tanpa nama class internal.
- Alur single-file, multi-file, pemilihan device, konfirmasi penerimaan, progress, dan navigasi tetap berjalan.
- Test TUI memakai `FakeApplication` dan dipisahkan dari test application serta engine.
- Tidak ada logic scanner, protocol, atau engine transfer di dalam TUI.
- Tidak ada perubahan kode pada tahap perencanaan ini.

## Catatan Penamaan

Nama `preview_folder`, `send_paths`, `send_folder`, `skipped_symlinks`, dan `header_size` adalah usulan dan belum ada di kode. Path dokumen mengikuti pola `plans/6#-folder-refactor/5#-tahap5-tui-integration-testing.md`. Dokumen Tahap 1-4 tidak diubah.
