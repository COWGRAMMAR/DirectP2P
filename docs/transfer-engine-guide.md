# Transfer Engine Guide

Panduan ini untuk dua pembaca: engineer yang membangun UI di atas `Application`, dan engineer yang merawat Transfer Engine serta Storage. Isi dokumen mengikuti kode di repo ini, bukan rencana desain. Jika dokumen lama berbeda dengan kode, bagian F mencatat perbedaannya.

Semua contoh memakai API yang ada di `src/`. Tidak ada fitur yang diklaim selesai tanpa implementasi.

## A. Gambaran arsitektur

### Lapisan dan tanggung jawab

| Lapisan | Modul | Tanggung jawab | Akses |
|---|---|---|---|
| UI Layer | belum ada di repo ini (CLI `src/cli.py` adalah contoh konsumen) | Menampilkan perangkat, offer, status, error; meneruskan aksi pengguna | Hanya `Application` |
| Application Layer | `src/app.py`, `src/main.py` | Lifecycle, klaim satu sesi aktif, event, approval offer, worker kirim, poller status | `Storage`, `Sender`, `Receiver`, `DiscoveryService`, `TcpListener` |
| Transfer Engine | `src/transfer/sender.py`, `receiver.py`, `state.py`, `part_file.py` | Protokol transfer, urutan chunk, verifikasi, checkpoint, transisi state | `Storage` yang diberikan pemanggil, socket, file `.part` |
| Storage Layer | `src/storage/store.py`, `models.py`, `errors.py` | Menyimpan sesi, file, checkpoint, riwayat di SQLite; validasi input dan transisi | Satu koneksi `sqlite3` per instance `Storage` |
| Network Layer | `src/network/protocol.py`, `listener.py`, `discovery.py` | Framing TCP, listener port 38471, discovery UDP port 38470 | Socket |

### Siapa mengakses apa

`Application` adalah satu-satunya pintu untuk UI. UI tidak membuat `Sender`, `Receiver`, `Storage`, atau koneksi SQLite sendiri.

Transfer Engine tidak berbicara ke UI. Engine menerima `Storage` dari pemanggil, menulis state dan checkpoint, lalu mengirim pesan protokol lewat socket.

Storage tidak menulis file `.part`, tidak mengirim ACK, dan tidak memutuskan lifecycle. Keputusan itu milik engine.

### Batas tanggung jawab UI dan Engineer 3

UI engineer mengurus:

- Memanggil method `Application` dan membaca payload `AppEvent`.
- Menampilkan daftar perangkat, offer, status sesi, status per file, dan pesan error.
- Meneruskan keputusan pengguna: accept, reject, cancel, retry, skip, resume.

Engineer 3 (engine dan storage) mengurus:

- Urutan protokol dan transisi state di `src/transfer/`.
- Durability chunk dan checkpoint di `PartFileWriter` serta Storage.
- Skema dan query SQLite, validasi transisi, dan pemulihan setelah restart.

## B. Alur penggunaan

### Kirim file atau folder

1. Panggil `get_devices()` untuk mendapat daftar peer. Setiap item berisi `device_id`, `device_name`, `ip`, `tcp_port`, `online`.
2. Pilih peer yang `online`, lalu panggil `send_paths(device_id, paths)`. Satu path direktori diteruskan ke `send_folder`; daftar file reguler diteruskan ke `send_files`. `send_folder(device_id, root)` dan `send_files(device_id, paths)` juga tersedia langsung.
3. Pengiriman langsung kembali. Pekerjaan berjalan di worker thread yang memanggil `Sender.send`.
4. Untuk folder, worker memindai isi root lebih dulu dengan `scan_folder`, lalu meneruskan hasilnya lewat parameter `folder` pada `Sender.send`.
5. Sender membuat sesi `AwaitingApproval`, mengirim `OFFER`, lalu menunggu `ACCEPT` atau `REJECT`.
6. Event `transfer_updated` muncul dari poller setiap 1 detik saat ringkasan berubah. Event `transfer_finished` muncul saat worker selesai.

`send_paths` menerima satu folder atau daftar file reguler, tidak keduanya sekaligus; campuran ditolak `ApplicationError`. Root folder harus direktori yang ada, bukan symlink, dan di dalam allowlist bila allowlist aktif. `send_files` tetap hanya menerima file.

CLI menyediakan `send <peer-index> <path|folder> [path...]`, `send <peer-index> --pick-folder`, dan `sendfolder <peer-index> [path|--pick]`.

### Terima atau tolak transfer

1. Event `offer_received` membawa `transfer_id`, `peer_device_id`, `root_name`, `directory_count`, dan `files` (daftar dict dengan `file_id`, `name`, `size`, `sha256`, dan `relative_path` bila path relatif berbeda dari nama).
2. UI memanggil `accept_transfer()` atau `reject_transfer()`.
3. Ada batas waktu `Application.APPROVAL_TIMEOUT`, yaitu 300 detik. Jika tidak ada keputusan sampai batas itu, offer dianggap ditolak.
4. `accept_transfer()` dan `reject_transfer()` mengembalikan `False` jika tidak ada offer yang menunggu.

Untuk offer folder, file disimpan di `<receive_dir>/<tanggal-jam>/<root_name>/<relative_path>`. Direktori kosong dari `directories` dibuat setelah approval dan sebelum `ACCEPT`. Offer dengan `files` kosong tetap sah selama `root_name` ada; sesi seperti ini langsung mencapai `Completed` setelah diterima.

`accept_transfer` dan `reject_transfer` tidak menerima `transfer_id`. Keduanya hanya berlaku untuk offer yang sedang menunggu.

### Lihat progress

- `transfer_updated` membawa `transfer_id` dan `session`. Field `session["files"]` berisi `offset_bytes` dan `size_bytes` per file, jadi progress per file bisa dihitung.
- `get_transfer_status()` memberi snapshot saat dipanggil.
- Poller berjalan tiap `Application.POLL_INTERVAL`, yaitu 1.0 detik.

Untuk folder, `original_name` berisi path relatif (misalnya `src/main.py`). Direktori tidak masuk `session.files`, jadi progress dihitung dari byte file saja. Folder tanpa file memiliki total 0 dan ditampilkan 100%.

Belum tersedia callback progress per byte, dan belum tersedia method yang memblokir sampai transfer selesai. UI harus menunggu event atau memanggil status berulang.

### Tangani gagal dan terputus

Jika koneksi putus, file dan sesi menjadi `Interrupted`. Jika verifikasi atau error file terjadi, file menjadi `Failed` dan sesi bisa menjadi `Failed`. Pesan terakhir ada di `get_transfer_status()["last_error"]` dan `session["last_error_message"]`.

Untuk transfer masuk, UI bisa memanggil `retry_file()` atau `skip_file()` hanya jika ada file berstatus `Failed`. Untuk transfer keluar, UI bisa memanggil `resume_transfer(transfer_id)` setelah peer kembali online.

Event `transfer_finished` untuk outgoing membawa `status` berisi ringkasan sesi terakhir bila baris sesi ada, termasuk saat transfer gagal, sehingga UI bisa menampilkan hasil parsial. `error` pada event yang sama berisi teks siap tampil; `OfferTooLargeError` dipetakan menjadi pesan yang menyebut batas, ukuran aktual, jumlah file, jumlah direktori, dan saran memisahkan folder.

### Pause dan resume

Pause dari UI belum tersedia. `Application` tidak punya method pause, dan `Application` tidak memberikan `pause_event` ke `Receiver`. `SessionState.Paused` dan `FileState.Paused` ada di state machine, dan `Receiver` mendukung `pause_event` jika dipakai langsung, tetapi jalur `Application` belum membukanya.

Yang tersedia:

- `resume_transfer(transfer_id, file_id=None)` untuk sesi keluar yang berstatus `Paused`, `Interrupted`, atau `Failed`.
- Resume otomatis untuk transfer masuk ketika sender terhubung ulang. `resume_transfer` pada sesi masuk mengembalikan `False`.

### Retry, skip, cancel

| Aksi | Method | Arah | Syarat | Return |
|---|---|---|---|---|
| Retry file | `retry_file()` | Masuk | Ada file `Failed` pada sesi aktif | `True` jika permintaan dikirim |
| Skip file | `skip_file()` | Masuk | Ada file `Failed` pada sesi aktif | `True` jika permintaan dikirim |
| Cancel | `cancel_transfer()` | Masuk | Ada sesi masuk aktif atau offer menunggu | `True` jika dikirim |

Batalkan transfer keluar belum tersedia di `Application`.

### Lanjutkan setelah restart

Saat `start()` dipanggil, `Application` menandai sesi `Transferring` menjadi `Interrupted`. File `Transferring` ikut menjadi `Interrupted`; file `Verifying` dibiarkan dan diverifikasi ulang saat resume.

`get_resumable_sessions()` mengembalikan ringkasan sesi `Paused`, `Interrupted`, atau `Failed` yang masih punya file resumable. Panggil `resume_transfer` untuk sesi keluar. Untuk sesi masuk, sender harus terhubung ulang sendiri.

## C. Panduan integrasi UI Engineer

### Aturan akses

- Impor hanya dari `src.app` dan `src.main`.
- Jangan membuat `Sender`, `Receiver`, `Storage`, atau `sqlite3.connect` di kode UI.
- Tangani exception `ApplicationError` dan turunannya.

### Lifecycle

```python
from src.app import Application

app = Application("data/history.db", receive_dir="D:/Terima")
app.start()
try:
    ...
finally:
    app.shutdown()
```

`start()` membuka listener TCP dan discovery UDP. `shutdown()` menutup keduanya, membatalkan sesi aktif, dan menutup Storage.

### Event

`subscribe_events(callback)` mengembalikan fungsi `unsubscribe`.

Callback berjalan di thread yang memancarkan event: poller, worker sender, atau thread listener. Application tidak memegang lock saat callback dipanggil. Exception di callback ditelan. Tidak ada jaminan urutan antar thread.

Aturan untuk UI:

- Teruskan event ke UI thread (misalnya lewat queue) sebelum menyentuh widget.
- Jangan memanggil `shutdown()` dari dalam callback.
- Callback harus thread-safe.

| Kind | Data | Kapan |
|---|---|---|
| `peers_changed` | `devices` | Daftar peer berubah (dicek tiap 1 detik) |
| `transfer_updated` | `transfer_id`, `session` | Ringkasan sesi aktif berubah |
| `offer_received` | `transfer_id`, `peer_device_id`, `files`, `root_name`, `directory_count` | Offer masuk dan menunggu keputusan |
| `transfer_finished` | `transfer_id`, `direction`, `status`, `error` | Worker keluar selesai, atau handler offer masuk selesai |

### Kirim file atau folder

```python
devices = app.get_devices()
online = [d for d in devices if d["online"]]
if online:
    app.send_paths(online[0]["device_id"], ["C:/kirim/a.pdf"])
    app.send_paths(online[0]["device_id"], ["C:/kirim/proyek"])
```

`send_paths`, `send_files`, dan `send_folder` mengembalikan `None`. Keberhasilan dan kegagalan transfer dilaporkan lewat event.

Untuk menampilkan ringkasan sebelum mengirim folder:

```python
info = app.preview_folder("C:/kirim/proyek")
# root_name, file_count, directory_count, total_size,
# skipped_symlinks, header_bytes, limit_bytes
if info["header_bytes"] > info["limit_bytes"]:
    print("offer terlalu besar, pilih folder lebih kecil")
```

### Approval

Setelah `offer_received`, tampilkan daftar file lalu panggil salah satu:

```python
app.accept_transfer()
app.reject_transfer()
```

Jika lewat 300 detik, offer ditolak otomatis oleh `Application`.

### Status dan progress

```python
status = app.get_transfer_status()
# busy, direction, transfer_id, pending_offer, session, last_error
```

`session` berisi `transfer_id`, `session_state`, `direction`, `peer_device_id`, `last_error_code`, `last_error_message`, dan `files`. Setiap file berisi `file_id`, `original_name`, `final_name`, `file_state`, `size_bytes`, `offset_bytes`.

`pending_offer` berisi `transfer_id`, `peer_device_id`, `files` (daftar `relative_path` bila ada, selain itu nama file), `root_name`, dan `directory_count`.

### Riwayat

```python
records = app.get_transfer_history(limit=20)
for record in records:
    print(record.name, record.direction, record.status, record.size_bytes)
```

`HistoryRecord` berisi `transfer_id`, `file_id`, `name`, `extension`, `size_bytes`, `transfer_time_ns`, `peer_device_name`, `direction`, `status`. Riwayat hanya memuat file terminal (`Completed`, `Failed`, `Cancelled`, `Skipped`) dan sesi `Rejected`.

### Error yang perlu ditangani

| Exception | Kapan |
|---|---|
| `NotRunningError` | `send_files` atau `resume_transfer` dipanggil sebelum `start()` |
| `BusyError` | Sudah ada sesi aktif |
| `PeerUnavailableError` | Peer tidak ditemukan atau `online` bernilai false |
| `ApplicationError` | Path bukan file yang ada, transfer tidak dikenal, atau state tidak resumable |

### Kontrol transfer

| Method | Return | Catatan |
|---|---|---|
| `is_busy()` | `bool` | Ada sesi aktif |
| `send_paths(device_id, paths)` | `None` | Satu folder atau daftar file, tidak campuran |
| `send_folder(device_id, root)` | `None` | Kirim satu folder, root harus direktori bukan symlink |
| `preview_folder(root)` | `dict` | Info scan tanpa memulai transfer |
| `accept_transfer()` | `bool` | Offer menunggu |
| `reject_transfer()` | `bool` | Offer menunggu |
| `cancel_transfer()` | `bool` | Hanya arah masuk |
| `retry_file()` | `bool` | Hanya arah masuk, ada file `Failed` |
| `skip_file()` | `bool` | Hanya arah masuk, ada file `Failed` |
| `resume_transfer(transfer_id, file_id=None)` | `bool` | Sesi keluar; sesi masuk mengembalikan `False` |
| `get_resumable_sessions()` | `list[dict]` | Ringkasan sesi yang bisa dilanjutkan |

### Informasi yang perlu ditampilkan

- Peer: nama, IP, port, status online.
- Offer: nama pengirim, daftar nama, ukuran, dan hash file; untuk folder, `root_name` dan `directory_count`.
- Sesi: arah, state, error terakhir.
- File: state, `offset_bytes` dari `size_bytes`, dan path relatif bila ada.
- Preview folder: `root_name`, jumlah file, jumlah direktori, total ukuran, symlink yang dilewati, dan peringatan bila `header_bytes` melebihi `limit_bytes`.
- Kontrol yang relevan dengan arah dan state saat ini; jangan tampilkan tombol yang tidak punya efek.

### Contoh

```python
from src.app import Application, AppEvent, BusyError, PeerUnavailableError

def on_event(event: AppEvent):
    # dipanggil di thread emitter; teruskan ke UI thread
    if event.kind == "offer_received":
        print("offer", event.data["peer_device_id"], len(event.data["files"]))
    elif event.kind == "transfer_updated":
        print("state", event.data["session"]["session_state"])
    elif event.kind == "transfer_finished":
        print("selesai", event.data["direction"], event.data["error"])

app = Application("data/history.db", receive_dir="D:/Terima")
app.start()
unsubscribe = app.subscribe_events(on_event)
try:
    devices = app.get_devices()
    if devices:
        try:
            app.send_paths(devices[0]["device_id"], ["C:/kirim/a.pdf"])
        except (BusyError, PeerUnavailableError) as exc:
            print("gagal mengirim", exc)
finally:
    unsubscribe()
    app.shutdown()
```

## D. Panduan Engineer 3

### Batas engine dan storage

Engine memutuskan state berikutnya dan melakukan I/O file serta socket. Storage menyimpan hasilnya dan menolak input yang tidak valid. Engine tidak menulis SQL. Storage tidak mengirim pesan protokol dan tidak menyentuh file `.part`.

`src/transfer/state.py` adalah model lifecycle murni: enum, tabel transisi, dan guard. `src/storage/store.py` memakai `session_transition_allowed` dan `file_transition_allowed` untuk memeriksa apakah target state bisa dicapai, tetapi tidak mengevaluasi guard.

### Cara engine memakai storage

- Satu `Storage` per thread. `Storage` membungkus satu koneksi `sqlite3` dan tidak thread-safe (default `check_same_thread=True`).
- `Application` membuka satu koneksi panjang di `start()` pada thread pemanggil, lalu membuka koneksi baru di poller, di worker sender, dan di handler offer pada thread listener.
- Engine membaca state saat ini (`get_transfer_file`, `get_transfer_session`), menghitung state berikutnya lewat `state.py`, lalu menulis dengan `update_file_state` atau `update_session_state`.
- Jika transisi ilegal, `StateTransitionError` ditangkap dan tidak ada yang ditulis.

### Data yang disimpan

- `app_metadata`: `device_id` perangkat.
- `transfers`: satu baris per sesi (`transfer_id`, device lokal dan peer, arah, `session_state`, waktu, `session_dir`, error terakhir).
- `transfer_files`: satu baris per file (`file_id`, nama asli dan final, ukuran, hash expected dan verified, `file_state`, `offset_bytes`, `source_path`, `destination_path`, `part_path`, error terakhir).

Skema lengkap dan aturan kolom ada di `docs/storage-contract.md`. Dokumen ini tidak mengulanginya.

### Checkpoint dan resume

- File sementara penerima: `<receive_dir>/<DD-MM-YYYY>/<file_id>.part`; folder sesi juga berisi `<transfer-id>.txt` sebagai metadata.
- `PartFileWriter.open(path, *, expected_size, storage, file_id, now_ns=time.time_ns)` membaca checkpoint terakhir, memotong byte di atas checkpoint, dan menolak jika file lebih pendek dari checkpoint.
- `write_chunk(offset, payload)` menulis payload, `flush`, `fsync`, lalu memanggil `update_file_checkpoint` dengan `expected_previous_offset_bytes=offset`. ACK dikirim setelah checkpoint commit.
- Resume dinegosiasikan dengan `RESUME`, `RESUME_ACCEPT`, dan `RESUME_REJECT`; receiver mengirim `receiver_offset` dan `expected_sha256`. Timeout ada di `src/network/protocol.py` (`RESUME_TIMEOUT = 20`).
- Retry file memakai `reset_file_for_retry` (hanya dari state `Failed`). Hash mismatch mereset offset ke 0; selain itu offset mengikuti checkpoint jika `.part` cukup panjang.
- Restart: `Application._reconcile_startup` mengubah sesi `Transferring` menjadi `Interrupted`.
- Receiver menyimpan `original_name` = `OfferFile.path` (relative path bila ada). Resume membandingkannya dengan path dari OFFER; perbedaan menghasilkan `SESSION_MISMATCH`.
- Sender belum menyimpan `root_name`, `directories`, atau `relative_path`; `_create_session` menyimpan `original_name` = basename. Resume folder karena itu membangun ulang OFFER tanpa metadata folder.

### Folder, path, dan direktori

- `scan_folder` menghasilkan `root_name`, `files` (`ScannedFile.path` dan `relative_path`), `directories` (hanya direktori tanpa file di subtree), dan `skipped_symlinks`. Symlink tidak diikuti.
- Path wire selalu `/` dan relatif. Receiver menolak backslash, segmen kosong, `.` atau `..`, drive letter, path absolut, reserved name Windows, karakter `:*?"<>|`, titik atau spasi di akhir segmen, segmen lebih dari 255 karakter, dan total lebih dari 1024 karakter.
- Receiver juga menolak `relative_path` duplikat, `directories` duplikat, path file yang sama dengan direktori atau menjadi induk file lain, dan tabrakan case-insensitive (`casefold`). Pelanggaran menghasilkan REJECT `INVALID_OFFER` sebelum sesi dibuat.
- `session_dir` menyimpan `.part` datar (`<file_id>.part`), metadata `<transfer-id>.txt`, dan struktur tujuan `root_name/relative_path`. Direktori dibuat setelah approval dan sebelum ACCEPT; kegagalan menghasilkan REJECT `RECEIVER_ERROR` tanpa baris sesi.
- Direktori bukan entitas state: tidak punya `file_id`, tidak masuk `transfer_files`, dan tidak menerima CHUNK atau ACK.

### Konsistensi state

- Terminal sesi: `Completed`, `Cancelled`, `Rejected`. Terminal file: `Completed`, `Cancelled`, `Skipped`.
- `mark_file_completed` hanya menerima file `Verifying`, dengan `offset_bytes == size_bytes` dan hash verified sama dengan expected.
- `discard_file_partial` hanya menerima file `Cancelled` atau `Skipped`.
- `reset_file_for_retry` hanya menerima file `Failed`.
- `update_file_checkpoint` tidak memeriksa `file_state`; validasi state adalah tanggung jawab engine.

### Operasi storage per komponen

| Komponen | Operasi utama |
|---|---|
| `Application` | `initialize_device_id`, `get_sessions_by_state`, `update_session_state`, `update_file_state`, `get_transfer_session`, `list_transfer_history`, `get_resumable_sessions` |
| `Sender` | `get_device_id`, `get_transfer_file`, `get_transfer_session`, `create_transfer_with_files`, `update_session_state`, `update_file_state`, `update_file_checkpoint`, `get_files_by_transfer`, `discard_file_partial` |
| `Receiver` | `get_device_id`, `get_transfer_session`, `create_transfer_with_files`, `update_session_state`, `update_file_state`, `get_transfer_file`, `get_files_by_transfer`, `get_latest_checkpoint`, `mark_file_completed`, `reset_file_for_retry`, `discard_file_partial` |
| `PartFileWriter` | `get_latest_checkpoint`, `update_file_checkpoint` |

### Yang tidak boleh diubah tanpa koordinasi

- Nilai enum `SessionState` dan `FileState`; nilai ini tersimpan di database dan dipakai query riwayat.
- Tabel transisi dan guard di `state.py`.
- Skema SQLite dan aturan validasi di `store.py`.
- Tipe pesan dan field protokol di `protocol.py`.
- Penamaan file `.part` dan semantik checkpoint.
- Signature publik `Application`, nama event, dan key payload event.

## E. Contoh penggunaan

### Application lengkap

```python
from src.main import create_application

app = create_application("data/history.db", receive_dir="D:/Terima")
app.start()
try:
    for device in app.get_devices():
        print(device["device_name"], device["online"])
    print(app.get_transfer_status())
finally:
    app.shutdown()
```

### Sender langsung

```python
from src.storage import open_storage
from src.transfer.sender import Sender

storage = open_storage("data/history.db")
try:
    sender = Sender(storage)
    result = sender.send(
        "192.168.1.20",
        38471,
        ["C:/kirim/a.pdf"],
        receiver_device_id="11111111-1111-1111-1111-111111111111",
    )
    print(result.transfer_id, result.completed_file_ids)
finally:
    storage.close()
```

### Sender folder langsung

```python
from src.storage import open_storage
from src.transfer.folder_scan import scan_folder
from src.transfer.sender import Sender

storage = open_storage("data/history.db")
try:
    scan = scan_folder("C:/kirim/proyek")
    sender = Sender(storage)
    result = sender.send(
        "192.168.1.20",
        38471,
        None,
        receiver_device_id="11111111-1111-1111-1111-111111111111",
        folder=scan,
    )
    print(result.transfer_id, len(scan.files), scan.directory_count)
finally:
    storage.close()
```

### Receiver langsung

```python
from src.network.listener import TcpListener
from src.storage import open_storage
from src.transfer.receiver import Receiver

def on_offer(header, conn):
    storage = open_storage("data/history.db")
    try:
        receiver = Receiver(storage, base_dir="D:/Terima", approve=lambda offer: True)
        return receiver.on_offer(header, conn)
    finally:
        storage.close()

listener = TcpListener(port=38471, on_offer=on_offer)
listener.start()
try:
    ...
finally:
    listener.stop()
```

`on_offer` mengembalikan error atau `None`, dan tidak pernah melempar exception ke listener.

## F. Batasan dan catatan integrasi

### Fitur belum tersedia

| Fitur | Status |
|---|---|
| Pause dari `Application` atau UI | tersedia lewat `pause_transfer()` |
| Cancel transfer keluar | belum tersedia |
| Callback progress per byte | belum tersedia; progress per file hanya lewat ringkasan 1 detik |
| Method yang menunggu transfer selesai | belum tersedia |
| Accept atau reject berdasarkan `transfer_id` | belum tersedia |
| Retry atau skip untuk transfer keluar atau seluruh sesi | belum tersedia |
| Hapus riwayat dari `Application` | belum tersedia |
| Ubah `receive_dir` saat runtime | tersedia lewat `set_receive_dir(path)` |
| Resume transfer masuk dari sisi lokal | belum tersedia; `resume_transfer` mengembalikan `False` |
| Resume folder (`root_name`, `directories`, `relative_path`) | belum tersedia; OFFER resume dibangun dari record file tanpa metadata folder |
| Pemeriksaan `folder_layout` pada ACCEPT di sender | belum tersedia; receiver mengirim field itu untuk offer folder, sender belum membacanya |

### Perilaku yang perlu diperhatikan

- Hanya satu sesi aktif pada satu waktu. `BusyError` muncul jika UI memulai transfer kedua.
- `send_files`, `send_folder`, dan `send_paths` asinkron. Selesai atau gagal hanya terlihat dari event.
- Satu folder root per sesi. `send_paths` menolak campuran file dan folder; multi-file plain tetap satu sesi.
- Folder dengan `files` kosong tetap menghasilkan OFFER selama `root_name` ada. Receiver membuat root dan direktori kosong, lalu sesi mencapai `Completed`.
- `.part` tetap datar di `session_dir` dengan nama `<file_id>.part`; file final berada di subfolder `root_name/relative_path`.
- Scanner melewati symlink dan menghitungnya di `skipped_symlinks`; preview dan pengiriman melakukan scan terpisah.
- Approval offer kedaluwarsa setelah 300 detik.
- Nama file yang bentrok selalu ditangani dengan `rename` di `Application`.
- Direktori penerima default `DIRECTP2P_RECEIVE_DIR` atau `~/Downloads/DirectP2P`; setiap transfer mendapat subfolder `<DD-MM-YYYY>` berisi `<transfer-id>.txt` dan file terima.
- Peer dianggap offline setelah 15 detik tanpa announce dan dihapus setelah 120 detik.
- `resume_transfer` membaca koneksi Storage panjang yang dibuat di `start()`, jadi panggil dari thread yang sama dengan pemanggil `start()`.
- `get_transfer_status`, `get_transfer_history`, `get_resumable_sessions`, `retry_file`, dan `skip_file` membuka koneksi singkat per panggilan.
- CLI `src/cli.py` adalah contoh konsumen, bukan API publik.
- Sender memvalidasi size, mtime, dan sha256 sumber sebelum kirim dan saat resume. File sumber yang berubah membuat transfer gagal atau terputus.
- Receiver memverifikasi sha256 setelah semua byte diterima. Mismatch menandai file `Failed` dengan kode `HASH_MISMATCH`.

### Ketidaksesuaian dokumen lama

| Dokumen | Klaim | Kondisi kode |
|---|---|---|
| `docs/storage-contract.md` baris 171 dan 338 | Pembacaan lintas thread membuka koneksi singkat per panggilan, sehingga `check_same_thread` tidak perlu dimatikan | `Storage` membungkus satu koneksi `sqlite3` tanpa `check_same_thread=False`, jadi koneksi terikat ke thread pembuatnya. Tidak ada koneksi per panggilan di dalam `Storage`; `Application` yang membuka instance `Storage` terpisah per thread |
| `docs/storage-contract.md` bagian 4.2 | `update_file_checkpoint` memvalidasi state file | `update_file_checkpoint` memvalidasi keberadaan baris, batas offset, arah offset, dan `expected_previous_offset_bytes`, tetapi tidak membaca atau memvalidasi `file_state` |
| `docs/protocol-contract.md` baris 35 | Hash `sha256` adalah 64 karakter hex | `protocol.validate` hanya memeriksa panjang 64. `Receiver._validate_sha256` juga memastikan isinya hex, tetapi lapisan framing menerima string 64 karakter non-hex |
| `docs/storage-contract.md` baris 213 | `local_device_id` harus sama dengan device lokal atau divalidasi eksplisit | `create_transfer_session` hanya memvalidasi format UUID (`src/storage/store.py:431`), tidak mencocokkannya dengan `device_id` di `app_metadata` |
| `docs/storage-contract.md` baris 241 | Daftar error `delete_history_records` tidak menyertakan `StorageNotFoundError` | Implementasi melempar `StorageNotFoundError` bila transfer tidak ada (`src/storage/store.py:1168`) |
| `docs/storage-contract.md` baris 216 | `get_resumable_sessions` memilih file yang punya `.part` atau checkpoint | Implementasi hanya memfilter state sesi dan state file aktif (`src/storage/store.py:668-695`); keberadaan `.part` tidak diperiksa |
