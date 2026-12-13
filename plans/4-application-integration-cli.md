# Plan 4: Application Integration dan CLI

Status: selesai dan terverifikasi per 11 Desember 2026 (Tahap 0-5). Diimplementasikan oleh sesi ini: src/app.py, src/cli.py, src/main.py, tests/test_app.py, tests/test_main.py, tests/test_application_integration.py, docs/LAN-TEST.md, update docs/struktur-file.md, docs/DEV_SETUP.md, dan -project-progress.md. Hasil suite: 221 test lulus dengan interpreter C:\Users\ASUS\scoop\apps\python\current\python.exe (Python 3.15.2), 0 failure, 0 error. Pengujian LAN fisik belum dilakukan.
Sumber: `docs/DirectP2P-MVP-v4.md` (4.5, 6, 7, 8.6, 9.1, 9.4, 10, 13, 14.1), `docs/PROTOCOL_CONTRACT.md`, `docs/storage-contract.md`, `docs/struktur-file.md`, `-project-progress.md`, `-handoff-ai.md`, `plans/2#-receiver-engine.md`, `plans/3#-sender-engine-minimal.md`, dan kode `src/` yang ada.

## Tujuan

Menghubungkan Storage, Discovery, TCP Listener, Receiver, dan Sender menjadi satu aplikasi yang bisa dijalankan dua instance dan mentransfer file lewat LAN. Application Layer menjadi satu-satunya API yang dipakai CLI sekarang dan TUI nanti. Logic transfer tetap di `sender.py` dan `receiver.py`.

## Fakta dependency saat plan dibuat

| Komponen | Status di disk | Dipakai Application |
|---|---|---|
| `src/transfer/receiver.py` | tersedia, 30 test | `Receiver(storage, device_id=..., base_dir=..., approve=..., on_name_conflict=...)`, `on_offer`, `is_busy` |
| `src/transfer/part_file.py` | tersedia, 34 test | dipakai Receiver, Application tidak menyentuh |
| `src/network/protocol.py` | tersedia | dipakai Sender/Receiver, Application tidak menyentuh |
| `src/network/listener.py` | tersedia | `TcpListener(on_offer=..., is_busy=..., port=...)`, `start`, `stop` |
| `src/network/discovery.py` | tersedia | `DiscoveryService(device_id, device_name, tcp_port, sock=None)`, `peers`, `start`, `stop` |
| `src/storage/*` | tersedia | `open_storage(db_path)`, `initialize_device_id`, `get_device_id`, `get_transfer_session`, `list_transfer_history` |
| `src/file_integrity.py` | tersedia | dipakai Sender, Application tidak menyentuh |
| `src/transfer/sender.py` | BELUM ADA | plan 3 masih dikerjakan sesi lain |
| `src/main.py` | placeholder | `build_services` membuat discovery dan listener, `on_offer` menutup koneksi |

Catatan hasil pembacaan kode yang membatasi desain:

- `Storage` membuka SQLite tanpa `check_same_thread=False` (`src/storage/store.py:1002`). Satu instance Storage tidak boleh dipakai lintas thread. Application tidak akan mengubah Storage, tetapi membuka koneksi Storage per thread atau per operasi dari `db_path`.
- `Receiver.on_offer` sinkron dan memegang socket sampai sesi selesai. Callback `approve` dipanggil di thread listener, sehingga keputusan user harus dijembatani dengan event lintas thread.
- `Receiver` menerima `storage` di konstruktor. Application membuat satu Receiver per sesi masuk dengan Storage milik thread tersebut.
- `DiscoveryService` memakai port UDP tetap `38470` dan filter interface membuang loopback. Dua instance pada satu mesin tidak bisa sama-sama mengikat `38470`, jadi test integrasi menyuntikkan objek discovery.
- `DiscoveryService.stop` tidak menutup socket, tetapi socket hanya direferensikan di thread loop dan dilepas saat thread berhenti. Tidak ada perubahan kode discovery pada plan ini.
- Listener tidak menyimpan daftar koneksi aktif. Application yang melacak koneksi masuk dan socket keluar agar shutdown bisa menutupnya.
- `Sender` dari plan 3 belum ada. Signature yang diasumsikan: `prepare_files(paths)`, `Sender(storage, device_id=..., connect=...).send(host, port, paths, receiver_device_id=...) -> SendResult(transfer_id, completed_file_ids)`. Tahap 0 mengaudit signature aktual dan menyesuaikan hanya Application.

## Batas cakupan

Masuk cakupan:
- Modul baru `src/app.py` (Application Layer).
- Modul baru `src/cli.py`.
- Perubahan `src/main.py` menjadi bootstrap Application dan CLI.
- Test baru `tests/test_app.py` dan `tests/test_application_integration.py`.
- Perubahan `tests/test_main.py` mengikuti bootstrap baru.
- `docs/struktur-file.md`, `-project-progress.md`, dokumen baru `docs/LAN-TEST.md`.
- Satu koreksi baris usang di `docs/DEV_SETUP.md` bila masih menyebut `main.py` kosong.

Tidak masuk cakupan:
- Perubahan `src/transfer/sender.py`, `src/transfer/receiver.py`, `src/transfer/part_file.py`, `src/network/*`, `src/storage/*`, `src/transfer/state.py`.
- Resume negotiation, Pause/Resume, Retry/Skip/Cancel, automatic retry, backoff.
- TUI Textual, desain UI, TLS, autentikasi baru.
- Perubahan protokol atau schema Storage.
- `git add`, `git commit`, `git push`.

## Keputusan arsitektur

### Application Layer

Satu kelas `Application` di `src/app.py` memiliki komponen dan lifecycle. CLI tidak mengimpor Sender, Receiver, Listener, Discovery, atau Storage.

```python
class ApplicationError(Exception): ...
class BusyError(ApplicationError): ...
class PeerUnavailableError(ApplicationError): ...
class NotRunningError(ApplicationError): ...

@dataclass(frozen=True)
class AppEvent:
    kind: str          # peers_changed | offer_received | transfer_updated | transfer_finished
    data: dict

class Application:
    def __init__(self, db_path, *, receive_dir=None, device_name=None,
                 tcp_port=38471, udp_port=38470, discovery=None,
                 now_ns=time.time_ns): ...

    def start(self) -> None: ...
    def shutdown(self) -> None: ...

    def get_devices(self) -> list[dict]: ...
    def send_files(self, device_id, paths) -> None: ...
    def accept_transfer(self) -> bool: ...
    def reject_transfer(self) -> bool: ...
    def get_transfer_status(self) -> dict: ...
    def get_transfer_history(self, *, direction=None, limit=None): ...
    def subscribe_events(self, callback): ...
    def is_busy(self) -> bool: ...
```

Aturan API:

| API | Perilaku |
|---|---|
| `start` | buka Storage, `initialize_device_id`, buat Listener dan Discovery, start Listener lalu Discovery lalu poller. Error port dipropagasi sebagai startup error |
| `shutdown` | idempotent. Tutup sesi pending, koneksi masuk aktif, socket keluar, hentikan poller, discovery, listener, tutup Storage startup |
| `get_devices` | salinan `discovery.peers` sebagai list dict (`device_id`, `device_name`, `ip`, `tcp_port`, `online`) |
| `send_files` | validasi peer dan file, klaim sesi, jalankan `Sender.send` di worker thread, kembali segera. Error segera hanya `BusyError` atau `PeerUnavailableError` |
| `accept_transfer` / `reject_transfer` | mengisi keputusan untuk OFFER yang menunggu, mengembalikan `False` bila tidak ada OFFER pending |
| `get_transfer_status` | dict `busy`, `direction`, `transfer_id`, `pending_offer`, `session`, `last_error` |
| `get_transfer_history` | memakai `Storage.list_transfer_history` |
| `subscribe_events` | daftar callback, mengembalikan fungsi unsubscribe. Callback dipanggil dari thread mana pun |
| `is_busy` | True selama sesi masuk, sesi keluar, atau OFFER menunggu keputusan |

### Storage per thread

Application tidak berbagi instance Storage lintas thread. Aturan:

- Satu Storage milik thread utama untuk startup, `initialize_device_id`, dan query API sinkron.
- Setiap sesi masuk membuat Storage baru di thread listener, dipakai Receiver, lalu ditutup.
- Setiap pengiriman membuat Storage baru di worker thread, dipakai Sender, lalu ditutup.
- Poller membuat Storage sendiri dan menutupnya saat berhenti.
- Query `get_transfer_status` dan `get_transfer_history` memakai Storage thread utama.

Alasan: SQLite menolak instance yang dipakai lintas thread, dan menambah locking di Storage berarti mengubah modul Task 1.

### Satu sesi aktif

Satu `threading.Lock` dan satu `active_direction` (`None`, `"incoming"`, `"outgoing"`). `is_busy` membaca nilai itu. Klaim dilakukan sebelum approval dan sebelum `Sender.send`. Listener memakai `is_busy=application.is_busy`. Jika listener lolos cek lalu sesi lain menang klaim, Application mengirim `REJECT` reason `BUSY` dan menutup koneksi. Saat sesi selesai, gagal, atau putus, `finally` melepas klaim.

### Approval bridge

`Receiver` meminta keputusan lewat callback `approve(offer)`.

1. Application menyimpan `PendingOffer(offer, event, decision)` dan mengirim event `offer_received`.
2. Callback menunggu `threading.Event` maksimal `APPROVAL_TIMEOUT = 20` detik.
3. `accept_transfer` atau `reject_transfer` mengisi keputusan dan melepas event.
4. Timeout atau shutdown dianggap menolak.

Tidak ada UI di Application. CLI dan TUI nanti memakai API yang sama.

### Event dan progress

- Event langsung: `offer_received` dari thread listener, `transfer_finished` dari thread sesi.
- Poller 1 detik memantau `discovery.peers` dan sesi aktif yang sudah diketahui `transfer_id`; perubahan memicu `peers_changed` dan `transfer_updated`.
- Progress per chunk tidak tersedia dari Sender. Untuk outgoing, `transfer_updated` hanya tersedia setelah `transfer_id` diketahui, yaitu saat `SendResult` diterima. Keterbatasan ini dicatat, bukan ditutupi dengan polling tabel.
- Callback subscriber dipanggil dari salinan daftar di luar lock; exception subscriber ditelan agar tidak mematikan thread sesi.

### Pelacakan koneksi untuk shutdown

- Koneksi masuk: Application membungkus `on_offer`. Sebelum memanggil Receiver, socket disimpan di `_active_conn`; setelah Receiver selesai, dihapus.
- Socket keluar: `Sender` menerima callable `connect`. Application menyuntikkan wrapper yang memanggil `socket.create_connection`, menyimpan socket di `_outgoing_socket`, lalu mengembalikannya.
- `shutdown` menutup kedua socket, memberi `REJECT` bila masih pending, lalu join worker dan poller dengan timeout.
- Koneksi ditutup setelah Receiver selesai. Listener tidak pernah menutup socket sebelum sesi selesai.

## Alur startup dan shutdown

Startup:

1. `open_storage(db_path)` dan `initialize_device_id()`.
2. Ambil `device_id` persisten dan `device_name`.
3. Buat `TcpListener(port=tcp_port, host="0.0.0.0", on_offer=application._on_offer, is_busy=application.is_busy)`.
4. `listener.start()`. `PortUnavailable` dipropagasi sebagai startup error dan Storage ditutup.
5. Buat atau gunakan Discovery yang disuntikkan, lalu `start()`.
6. Start poller.
7. Jika langkah mana pun gagal, jalankan `shutdown` parsial agar tidak ada thread atau socket tertinggal.

Shutdown:

1. Set flag berhenti, tolak OFFER pending.
2. Tutup `_active_conn` dan `_outgoing_socket`.
3. Hentikan poller dan join.
4. `discovery.stop()`.
5. `listener.stop()`.
6. Join worker pengiriman dengan timeout.
7. Tutup Storage startup.

## Alur outgoing

1. CLI memanggil `send_files(device_id, paths)`.
2. Application menolak dengan `BusyError` bila sesi aktif, atau `PeerUnavailableError` bila peer tidak ada atau offline.
3. Ambil `ip` dan `tcp_port` peer dari `discovery.peers`.
4. Klaim sesi `outgoing`.
5. Worker thread membuka Storage, membuat `Sender(storage, device_id=local, connect=wrapper)`, memanggil `sender.send(ip, port, paths, receiver_device_id=peer_id)`.
6. Sukses: simpan `SendResult.transfer_id`, event `transfer_finished` dengan daftar file selesai.
7. Gagal: simpan `last_error`, event `transfer_finished` dengan error. Thread tidak melempar ke thread utama.
8. `finally`: tutup socket keluar, tutup Storage worker, lepas klaim.

Application tidak membaca file, tidak menghitung hash, tidak mengirim chunk.

## Alur incoming

1. Listener menerima koneksi, membaca OFFER, memeriksa `is_busy`, lalu memanggil `Application._on_offer(header, conn)`.
2. `_on_offer` mengklaim sesi `incoming`. Jika kalah klaim, kirim `REJECT` `BUSY` dan tutup.
3. Simpan `_active_conn`, buka Storage thread ini, buat `Receiver(storage, device_id=local, base_dir=receive_dir, approve=application._approve, on_name_conflict=application._resolve_conflict)`.
4. `Receiver.on_offer(header, conn)` menangani OFFER, approval, CHUNK, ACK, COMPLETE, COMPLETE_ACK. Koneksi yang sama dipakai sampai selesai.
5. Simpan `_active_transfer_id` dari OFFER agar status bisa dibaca.
6. Saat Receiver kembali: event `transfer_finished`, tutup Storage, lepas koneksi, lepas klaim.

Kebijakan konflik nama default `rename`. CLI tidak menawarkan pilihan konflik pada plan ini.

## CLI sementara

`src/cli.py` hanya membaca input, memanggil Application API, dan mencetak hasil.

| Perintah | Fungsi |
|---|---|
| `devices` | `get_devices()` |
| `send <peer-index> <path> [path...]` | `send_files(peer_id, paths)` |
| `accept` / `reject` | `accept_transfer()` / `reject_transfer()` |
| `pending` | tampilkan `get_transfer_status()["pending_offer"]` |
| `status` | `get_transfer_status()` |
| `history [n]` | `get_transfer_history(limit=n)` |
| `help`, `quit` | daftar perintah, shutdown bersih |

Aturan:
- Path file diketik sebagai argumen. Tidak memakai tkinter pada plan ini; pemilihan file final milik UI Engineer.
- Event subscriber mencetak `offer_received`, `transfer_finished`, dan `peers_changed` dengan format satu baris.
- Tidak ada socket, chunk, hash, atau SQL di CLI.
- Input tidak valid ditolak dengan pesan satu baris, loop tetap jalan.

`src/main.py` menjadi:

```python
def main(argv=None) -> int:
    app = Application(default_db_path(), ...)
    app.start()            # PortUnavailable -> print, return 1
    try:
        run_cli(app)
    finally:
        app.shutdown()
    return 0
```

Default `db_path` memakai `data/history.db` sesuai MVP 12, dengan override `DIRECTP2P_DB`. `receive_dir` memakai default Receiver (`DIRECTP2P_RECEIVE_DIR` atau `Documents/DirectP2P`).

## Tahapan

### Tahap 0: Audit Sender dan gate

- Baca `src/transfer/sender.py` dan `tests/test_sender.py` setelah sesi lain selesai.
- Cocokkan signature `prepare_files`, `Sender.send`, `SendResult`, dan perilaku `connect`.
- Jika berbeda dari asumsi plan ini, sesuaikan hanya `src/app.py` dan test Application. Jika Sender belum ada atau test-nya tidak lulus, berhenti dan laporkan.
- Jalankan full suite sebagai baseline.

### Tahap 1: Application core dan lifecycle

- Kelas `Application`, error, `AppEvent`, lock sesi, Storage per thread, identitas persisten.
- `start`, `shutdown`, `get_devices`, `get_transfer_status`, `get_transfer_history`, `subscribe_events`, `is_busy`.
- Poller peers dan sesi.
- Test `tests/test_app.py`: start dan shutdown bersih; identitas sama setelah restart dengan db yang sama; port TCP bentrok menjadi startup error tanpa thread tertinggal; `get_devices` menyalin peer; event peers berubah; `shutdown` idempotent dan port bisa dipakai ulang.

### Tahap 2: Incoming transfer

- `_on_offer`, klaim sesi, Receiver per sesi, approval bridge, `accept_transfer`/`reject_transfer`, pelacakan koneksi, event offer dan finish.
- Test: OFFER masuk memicu `offer_received`; accept menjalankan sesi; reject mengirim REJECT; timeout approval menolak; BUSY saat sesi lain aktif; koneksi terputus tidak mematikan listener; sesi berikutnya bisa dimulai setelah gagal.

### Tahap 3: Outgoing transfer

- `send_files`, lookup peer, worker thread, Sender per pengiriman, wrapper `connect`, event finish, error ke `last_error`.
- Test: peer tidak ada atau offline ditolak; BusyError saat sesi aktif; hasil sukses menyimpan `transfer_id`; error Sender tidak mematikan Application.

### Tahap 4: CLI dan main

- `src/cli.py` dengan perintah tabel di atas.
- `src/main.py` bootstrap dan return code.
- Perubahan `tests/test_main.py`: ganti `build_services` dengan test `Application` yang start dan shutdown pada direktori sementara. Test lama diganti karena fungsi lama dihapus, bukan dilemahkan.
- Test CLI memakai `io.StringIO` dan Application palsu minimal: perintah valid memanggil API yang benar, perintah tidak dikenal tidak menghentikan loop, `quit` memanggil shutdown.

### Tahap 5: Integration test, dokumentasi, verifikasi

- `tests/test_application_integration.py` memakai dua `Application` dalam satu proses, database dan direktori terpisah, port TCP ephemeral yang dicari lewat bind sementara, dan objek discovery yang disuntikkan.
- Untuk discovery nyata, test terpisah memakai dua `DiscoveryService` dan datagram ANNOUNCE melalui socket UDP loopback, lalu memeriksa `peers`. Broadcast lintas mesin tidak diuji otomatis.
- Update `docs/struktur-file.md`, `-project-progress.md`, `docs/LAN-TEST.md`, dan satu baris usang `docs/DEV_SETUP.md` bila ada.
- Jalankan seluruh test dengan interpreter proyek.

## Cakupan test integration dan pemetaan persyaratan

| # | Persyaratan | Cara diuji |
|---|---|---|
| 1 | Application startup dan shutdown | `start` lalu `shutdown`; tidak ada thread hidup, port bisa di-bind ulang |
| 2 | Persistent device identity | dua `Application` pada db sama menghasilkan `device_id` identik |
| 3 | Dua instance berjalan bersamaan | dua Application, db dan direktori berbeda, port TCP berbeda |
| 4 | Peer Discovery menemukan instance lain | dua DiscoveryService nyata, ANNOUNCE lewat socket UDP loopback, `peers` terisi |
| 5 | Outgoing dan incoming OFFER | A `send_files`, B menerima `offer_received` |
| 6 | Accept dan Reject | accept menyelesaikan transfer; reject membuat A menerima error REJECT |
| 7 | Transfer file kecil | satu file di bawah 1 MiB, isi dan hash cocok |
| 8 | Transfer file besar | file lebih dari 1 MiB, lebih dari satu chunk |
| 9 | Beberapa file berurutan | tiga file, urutan terjaga |
| 10 | Verifikasi SHA-256 | hash file tujuan dan `sha256_verified` di Storage |
| 11 | BUSY saat sesi aktif | C mengirim ke B saat B sedang menerima dari A, C mendapat REJECT BUSY |
| 12 | Discovery selama transfer | peer baru ditambahkan ke discovery saat transfer berjalan, `get_devices` melihatnya |
| 13 | Koneksi terputus tidak crash | client menutup socket di tengah chunk, Application tetap hidup |
| 14 | Listener dan Discovery tetap bisa dipakai | transfer berikutnya setelah sesi gagal berhasil |
| 15 | Shutdown tanpa resource aktif | cek thread Application, koneksi aktif, dan port TCP/UDP bisa dipakai ulang |

Catatan kejujuran: test 3, 4, 12 memakai discovery yang disuntikkan pada Application karena port UDP tetap. Transfer, protocol, Storage, `.part`, hashing, dan socket tetap komponen nyata lewat loopback. Broadcast discovery lintas mesin hanya diverifikasi manual di `docs/LAN-TEST.md`.

## File yang disentuh dan konflik dengan sesi lain

| File | Aksi | Catatan |
|---|---|---|
| `src/app.py` | baru | Application Layer |
| `src/cli.py` | baru | CLI sementara |
| `src/main.py` | ubah | bootstrap Application, return code, hapus `build_services` |
| `tests/test_app.py` | baru | lifecycle dan API |
| `tests/test_application_integration.py` | baru | 15 skenario |
| `tests/test_main.py` | ubah | test wiring baru |
| `docs/struktur-file.md` | ubah | conflict dengan sesi Sender, tambah baris setelah Sender selesai |
| `-project-progress.md` | ubah | tandai item yang benar-benar selesai |
| `docs/LAN-TEST.md` | baru | prosedur uji manual |
| `docs/DEV_SETUP.md` | ubah 1 baris bila usang | hanya koreksi status `main.py` |
| `src/transfer/sender.py`, `tests/test_sender.py` | jangan disentuh | milik sesi plan 3 |
| `src/transfer/receiver.py`, `src/storage/*`, `src/network/*` | jangan disentuh | di luar cakupan |

Bentrok yang harus dihindari: `docs/struktur-file.md` (sesi Sender juga menambah baris), dan `src/main.py` bila sesi lain menyentuhnya. `tests/test_main.py` hanya diubah plan ini.

## Keputusan yang perlu disetujui

1. Storage dibuka per thread atau per operasi, bukan mengubah `src/storage/store.py`. Ini menghindari error lintas thread tanpa menyentuh modul Task 1.
2. Approval memakai event dengan timeout 20 detik; timeout dianggap reject.
3. `send_files` tidak blocking. Kegagalan pengiriman muncul lewat event `transfer_finished` dan `get_transfer_status()["last_error"]`.
4. Progress outgoing hanya tersedia setelah `SendResult`, karena Sender tidak memberi hook progress. Tidak menambah polling tabel.
5. Application menerima parameter `tcp_port`, `udp_port`, dan `discovery` untuk test. Produksi memakai default 38471 dan 38470.
6. `build_services` dihapus dan `tests/test_main.py` diganti dengan test Application yang setara atau lebih kuat.
7. Konflik nama memakai default `rename`. CLI tidak menampilkan pilihan Overwrite/Rename/Skip pada task ini.
8. Database default `data/history.db` sesuai MVP 12, override `DIRECTP2P_DB`.
9. Test integrasi memakai dua Application dalam satu proses dan loopback. LAN fisik tetap manual.

## Risiko

- Sender plan 3 belum ada dan API-nya bisa berbeda. Tahap 0 wajib gate; Application tidak boleh menyalin logic Sender.
- Satu sesi aktif bergantung pada lock Application dan `is_busy` Listener. Ada jendela balapan kecil antara cek listener dan klaim Application; jalur REJECT BUSY di Application menutupnya.
- Poller 1 detik berarti progress UI tidak real-time. Ini batas MVP, bukan bug.
- Storage per sesi menambah biaya buka koneksi per transfer. Dapat diterima untuk satu sesi aktif.
- `DiscoveryService.stop` tidak menutup socket secara eksplisit; test memverifikasi port bisa dipakai ulang setelah shutdown. Jika gagal, perbaikan kecil di discovery perlu persetujuan terpisah.
- Uji LAN nyata pada Windows dan Linux belum bisa dijalankan dari sesi ini. `docs/LAN-TEST.md` akan menandainya belum diverifikasi.
- Firewall Windows dapat memblokir port 38470 dan 38471; prosedur manual harus mencantumkannya.

## Verifikasi akhir

Plan dianggap selesai bila seluruh unit test lama dan baru lulus, 15 skenario integration di atas punya test dan hasil, `src/main.py` menjalankan CLI dengan shutdown bersih, `docs/struktur-file.md` memuat `src/app.py`, `src/cli.py`, dan dua test baru, `-project-progress.md` diperbarui sesuai kondisi nyata, dan laporan memisahkan hasil test otomatis dari pengujian LAN fisik yang belum dilakukan.