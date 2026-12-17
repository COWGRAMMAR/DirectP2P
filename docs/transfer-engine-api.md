# Transfer Engine API

Referensi API untuk AI coding agent yang mengintegrasikan UI atau tooling dengan DirectP2P. Sumber kebenaran setiap signature adalah kode di `src/`. Dokumen ini tidak menggantikan kode; ia merangkum apa yang benar-benar ada.

Kontrak terkait:

- `docs/storage-contract.md` untuk desain skema dan semantik penyimpanan.
- `docs/protocol-contract.md` untuk format wire TCP.
- `docs/struktur-file.md` untuk struktur repo.

Istilah status di dokumen ini:

- **Publik**: aman dipanggil dari UI atau integrasi.
- **Internal**: dipakai engine dan test, bukan UI.
- **BELUM TERSEDIA**: fitur yang tidak ada di kode saat dokumen ditulis.

## A. Module map

| Path | Tanggung jawab | Public API | Internal yang tidak boleh dipanggil UI |
|---|---|---|---|
| `src/app.py` | Application Layer: lifecycle, klaim sesi, event, alur incoming/outgoing, approval bridge | `Application`, `AppEvent`, `ApplicationError`, `BusyError`, `PeerUnavailableError`, `NotRunningError` | `_send_worker`, `_on_offer`, `_approve`, `_poll_loop`, `_summarize`, `_claim`, `_release`, `_emit` |
| `src/cli.py` | CLI teks sementara lewat Application API | `run_cli(app, *, stdin, stdout)`, `HELP` | `_cmd_*`, `_format_event`, `_split` |
| `src/main.py` | Bootstrap Application dan CLI | `default_db_path()`, `create_application(...)`, `main()` | - |
| `src/transfer/sender.py` | Mesin pengirim: OFFER/ACCEPT, CHUNK Stop-and-Wait, COMPLETE, resume, mode folder | `Sender`, `prepare_files`, `OutgoingFile`, `SendResult`, `SenderError`, `OfferRejected`, `SenderProtocolViolation`, `SenderCancelled`, `OfferTooLargeError` | `_send_file`, `_send_chunks`, `_resume_file`, `_answer_resume`, `_pause_ack`, `_mark_*` |
| `src/transfer/receiver.py` | Mesin penerima: OFFER, CHUNK/ACK, verifikasi, finalisasi, resume, layout folder | `Receiver`, `OfferFile`, `Offer`, `ReceiverError`, `OfferValidationError`, `ProtocolViolation` | `_serve`, `_serve_resume`, `_parse_offer`, `_make_directories`, `_receive_files`, `_receive_chunks`, `_negotiate_resume`, `_verify_and_finalize`, `_fail*`, `_interrupt` |
| `src/transfer/folder_scan.py` | Scan folder rekursif: file reguler, direktori kosong, validasi path | `scan_folder`, `FolderScan`, `ScannedFile`, `MAX_COMPONENT_CHARS`, `MAX_RELATIVE_PATH_CHARS` | `_check_segment`, `_check_relative_path` |
| `src/transfer/part_file.py` | Penulis `.part`: durability chunk dan recovery checkpoint | `PartFileWriter`, `PartFileError`, `PartFileValidationError`, `PartFileStateError`, `PartFileRecoveryError` | - |
| `src/transfer/state.py` | Model lifecycle sesi/file, transisi dan guard (pure) | `SessionState`, `FileState`, `SessionEvent`, `FileEvent`, `session_transition`, `file_transition`, `session_transition_allowed`, `file_transition_allowed`, `StateTransitionError` | - |
| `src/storage/store.py` | Schema SQLite, pragma, transaksi, API Storage | `Storage`, `open_storage` | `_begin`, `_commit`, `_exec`, `_map_db_error`, `_validated_*` |
| `src/storage/models.py` | Dataclass record Storage | `TransferRecord`, `TransferFileRecord`, `TransferSessionDetail`, `CheckpointRecord`, `HistoryRecord` | - |
| `src/storage/errors.py` | Hierarchy exception Storage | `StorageError` dan turunannya | - |
| `src/network/protocol.py` | Framing TCP: length prefix + JSON header + payload | `validate`, `recv_exact`, `header_size`, `send_message`, `recv_message`, `ProtocolError`, konstanta | - |
| `src/network/listener.py` | TCP listener port 38471 | `TcpListener`, `PortUnavailable`, `TCP_PORT`, `CLIENT_TIMEOUT` | `_run`, `_handle`, `_send_reject` |
| `src/network/discovery.py` | UDP discovery port 38470 | `DiscoveryService`, `qualifying_broadcasts`, `UDP_PORT` | `_run`, `_record_announce`, `_prune` |
| `src/file_integrity.py` | SHA-256 streaming, source fingerprint/validation, chunk reader | `sha256_file`, `source_fingerprint`, `validate_source`, `read_chunk`, `SourceFingerprint`, `CHUNK_SIZE`, exception hierarchy | - |

`src/transfer/__init__.py` kosong. Import langsung dari modul, misalnya `from src.transfer.sender import Sender`.

## B. Public API reference

### B.1 Application Layer

Import:

```python
from src.app import (
    Application,
    AppEvent,
    ApplicationError,
    BusyError,
    PeerUnavailableError,
    NotRunningError,
)
```

Exception hierarchy:

```text
ApplicationError
|-- BusyError
|-- PeerUnavailableError
`-- NotRunningError
```

`AppEvent` adalah dataclass frozen dengan field `kind: str` dan `data: dict`.

#### Constructor

```python
Application(
    db_path,
    *,
    receive_dir=None,
    device_name=None,
    tcp_port=38471,
    discovery=None,
    now_ns=time.time_ns,
)
```

- `db_path`: path database SQLite.
- `receive_dir`: direktori tujuan file masuk. Default ditentukan `Receiver` (env `DIRECTP2P_RECEIVE_DIR` atau `~/Downloads/DirectP2P`).
- `device_name`: override nama perangkat. Bila kosong, dipakai env `DIRECTP2P_DEVICE_NAME`, `COMPUTERNAME`, atau `"DirectP2P"`.
- `tcp_port`: port listener TCP.
- `discovery`: instance discovery yang diinject; default dibuat saat `start()`.
- `now_ns`: callable pengembali waktu nanodetik.
- Konstanta kelas: `APPROVAL_TIMEOUT = 300`, `POLL_INTERVAL = 1.0`.

#### Lifecycle

```python
def start(self) -> None
def shutdown(self) -> None
def is_busy(self) -> bool
```

`start()` membuka Storage, menginisialisasi `device_id`, merekonsiliasi sesi `Transferring` menjadi `Interrupted`, menyalakan listener TCP dan discovery UDP, lalu menjalankan poller. Memanggil `start()` dua kali tidak berefek. Error yang bisa keluar: `PortUnavailable` (port TCP dipakai), `StorageError`, `OSError`. `shutdown()` menghentikan poller, listener, discovery, membatalkan sesi aktif, dan menutup Storage. Aman dipanggil saat tidak berjalan.

#### Folder tujuan

```python
def set_receive_dir(self, path) -> str
def get_receive_dir(self) -> str
```

`set_receive_dir(path)` membuat folder bila belum ada, menyimpan path absolut, dan mengembalikannya. `get_receive_dir()` mengembalikan folder aktif atau default `~/Downloads/DirectP2P`. Berlaku untuk transfer masuk berikutnya.

`is_busy()` mengembalikan `True` bila ada sesi incoming atau outgoing aktif.

#### Discovery dan pengiriman

```python
def get_devices(self) -> list[dict]
def send_files(self, device_id, paths) -> None
def send_folder(self, device_id, root) -> None
def send_paths(self, device_id, paths) -> None
def preview_folder(self, root) -> dict
```

`get_devices()` mengembalikan list dict berisi `device_id`, `device_name`, `ip`, `tcp_port`, `online`. Sebelum `start()` hasilnya `[]`.

`send_files()` memvalidasi lalu menjalankan worker outgoing di thread daemon. Return `None`. Efek: klaim sesi `outgoing`, buat sesi di Storage, kirim file, emit `transfer_finished` di akhir. Error:

- `NotRunningError` bila aplikasi belum berjalan.
- `PeerUnavailableError` bila peer tidak ada atau offline.
- `ApplicationError` bila path kosong atau bukan file.
- `BusyError` bila sudah ada sesi aktif.

`send_folder(device_id, root)` memvalidasi `root` dengan `Path(root).is_symlink()` dan `Path(root).is_dir()`, lalu menerapkan allowlist pada root. Root yang bukan direktori, berupa symlink, atau di luar allowlist ditolak `ApplicationError` sebelum sesi diklaim. Error `NotRunningError`, `PeerUnavailableError`, dan `BusyError` sama dengan `send_files`. Scan folder dan pengiriman berjalan di worker; error scan (direktori tidak terbaca, path tidak valid) tidak dilempar ke pemanggil, melainkan dilaporkan lewat `transfer_finished`.

`send_paths(device_id, paths)` adalah dispatcher:

- Satu path yang `is_dir()` dikirim ke `send_folder`.
- Semua path `is_file()` dan bukan symlink dikirim ke `send_files`.
- Selain itu, termasuk campuran file dan folder, ditolak `ApplicationError`.
- List kosong ditolak `ApplicationError`.

`preview_folder(root)` memvalidasi root seperti `send_folder` (harus berjalan, direktori, bukan symlink, di dalam allowlist), menjalankan `scan_folder`, lalu mengembalikan dict berisi `root_name`, `file_count`, `directory_count`, `total_size`, `skipped_symlinks`, `header_bytes`, `limit_bytes`, dan `files` (daftar relative path file untuk preview TUI). `header_bytes` adalah ukuran OFFER yang diperkirakan untuk metadata tersebut, dan `limit_bytes` adalah `MAX_HEADER` (32768). Error: `NotRunningError`, `ApplicationError` (root tidak valid, di luar allowlist, atau gagal di-scan). Preview tidak memulai transfer dan tidak membuat sesi.

```python
app.send_files(device["device_id"], ["C:/data/laporan.pdf"])
app.send_folder(device["device_id"], "C:/data/proyek")
app.send_paths(device["device_id"], ["C:/data/a.pdf", "C:/data/b.pdf"])
info = app.preview_folder("C:/data/proyek")
print(info["root_name"], info["file_count"], info["header_bytes"])
```

#### Resume

```python
def resume_transfer(self, transfer_id, file_id=None) -> bool
def get_resumable_sessions(self) -> list[dict]
```

`resume_transfer()` hanya untuk sesi `outgoing`. Return `True` bila worker resume dijalankan, `False` bila sesi `incoming` (penerima menunggu sender reconnect dan tidak bisa membuka koneksi sendiri). Error: `NotRunningError`, `ApplicationError` (transfer tidak dikenal, state bukan `Paused`/`Interrupted`/`Failed`, `file_id` tidak ada, atau file lain belum `Completed`), `PeerUnavailableError`, `BusyError`.

`get_resumable_sessions()` mengembalikan summary sesi `Paused`, `Interrupted`, atau `Failed` yang masih punya file resumable, atau `[]` bila aplikasi belum berjalan.

#### Approval dan kontrol sesi incoming

```python
def accept_transfer(self) -> bool
def reject_transfer(self) -> bool
def cancel_transfer(self) -> bool
def retry_file(self) -> bool
def skip_file(self) -> bool
```

- `accept_transfer()` / `reject_transfer()`: menjawab offer yang menunggu. Return `True` bila ada offer pending, `False` bila tidak.
- `cancel_transfer()`: hanya untuk sesi incoming aktif. Return `True` bila pembatalan dikirim, `False` bila tidak ada sesi incoming.
- `retry_file()` / `skip_file()`: hanya untuk sesi incoming aktif yang punya minimal satu file `Failed`. Return `True` bila permintaan dikirim, `False` bila tidak memenuhi syarat.

Tidak ada `pause_transfer` di Application. Lihat catatan pause di bagian G.

#### Status, riwayat, event

```python
def get_transfer_status(self) -> dict
def get_transfer_history(self, *, direction=None, limit=None) -> list[HistoryRecord]
def subscribe_events(self, callback) -> callable
```

`get_transfer_status()` mengembalikan:

```python
{
    "busy": bool,
    "direction": "outgoing" | "incoming" | None,
    "transfer_id": str | None,
    "pending_offer": {
        "transfer_id": str,
        "peer_device_id": str,
        "files": [str],
        "root_name": str | None,
        "directory_count": int,
    } | None,
    "session": {
        "transfer_id": str,
        "session_state": str,
        "direction": str,
        "peer_device_id": str,
        "last_error_code": str | None,
        "last_error_message": str | None,
        "files": [
            {
                "file_id": str,
                "original_name": str,
                "final_name": str | None,
                "file_state": str,
                "size_bytes": int,
                "offset_bytes": int,
            }
        ],
    } | None,
    "last_error": str | None,
}
```

`pending_offer["files"]` berisi `relative_path` bila ada, selain itu `name`. `root_name` bernilai `None` untuk offer plain. `directory_count` adalah `len(offer.directories)`.

`get_transfer_history()` memanggil `Storage.list_transfer_history`. `HistoryRecord` berisi `transfer_id`, `file_id`, `name`, `extension`, `size_bytes`, `transfer_time_ns`, `peer_device_name`, `direction`, `status`. `file_id == ""` menandai baris level sesi (misalnya sesi `Rejected`).

`subscribe_events(callback)` menerima callable `callback(event: AppEvent)` dan mengembalikan fungsi `unsubscribe`. Event dijelaskan di bagian C.

### B.2 Transfer Engine internal

Modul ini dipakai `Application`, test, dan tooling. UI tidak memanggilnya langsung.

#### Folder scanner (`src/transfer/folder_scan.py`)

```python
from src.transfer.folder_scan import (
    scan_folder, FolderScan, ScannedFile,
    MAX_COMPONENT_CHARS, MAX_RELATIVE_PATH_CHARS,
)

def scan_folder(root) -> FolderScan
```

`ScannedFile` (frozen): `path: Path`, `relative_path: str`.
`FolderScan` (frozen): `root_name: str`, `files: tuple`, `directories: tuple`, `skipped_symlinks: int = 0`. `file_count` dan `directory_count` adalah property yang mengembalikan panjang `files` dan `directories`.

`MAX_COMPONENT_CHARS = 255`, `MAX_RELATIVE_PATH_CHARS = 1024`.

`scan_folder(root)` berperilaku sebagai berikut:

- `root` diubah dengan `Path(root).absolute()`. Root yang bukan direktori atau berupa symlink dilempar `ValueError` dengan pesan `folder root must be an existing directory, not a symlink: <path>`. Nama root divalidasi sebagai satu segmen.
- Traversal memakai `os.walk(root, topdown=True, followlinks=False, onerror=...)`; error baca direktori dilempar ulang sebagai `OSError`.
- Symlink file dan symlink direktori dilewati dan dihitung di `skipped_symlinks`. File yang bukan regular file (`stat.S_ISREG` gagal) dilewati tanpa dihitung.
- `files` dan `directories` diurutkan berdasarkan `relative_path`. `directories` hanya berisi direktori yang tidak menjadi induk dari file mana pun, jadi folder kosong dan folder yang hanya berisi subfolder kosong tetap masuk.
- `relative_path` memakai `/` sebagai separator (`as_posix()`), bukan separator platform.
- Setiap segmen divalidasi: tidak kosong, tanpa karakter `:*?"<>|`, tidak berakhir titik atau spasi, bukan reserved name Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1` sampai `COM9`, `LPT1` sampai `LPT9`), maksimal 255 karakter per segmen dan 1024 karakter total. Pelanggaran melempar `ValueError` dengan pesan yang menyebut penyebabnya.

#### Sender (`src/transfer/sender.py`)

```python
from src.transfer.sender import (
    Sender, prepare_files, OutgoingFile, SendResult,
    SenderError, OfferRejected, SenderProtocolViolation, SenderCancelled,
    OfferTooLargeError,
)

def prepare_files(paths) -> list[OutgoingFile]

class Sender:
    def __init__(
        self,
        storage,
        *,
        device_id=None,
        now_ns=time.time_ns,
        connect=None,
        chunk_size=CHUNK_SIZE,
    )
    def send(
        self,
        host,
        port,
        paths,
        *,
        receiver_device_id,
        resume=None,
        receiver_device_name=None,
        on_session_started=None,
        folder=None,
    ) -> SendResult
```

`OutgoingFile` (frozen): `file_id`, `path`, `name`, `size`, `sha256`, `mtime_ns`, `relative_path: str = None`. `relative_path` hanya diisi pada mode folder.
`SendResult` (frozen): `transfer_id: str`, `completed_file_ids: tuple[str, ...]`.

- `prepare_files(paths)`: fingerprint setiap path. Raises `ValueError` bila list kosong, `FileIntegrityError` bila sumber tidak bisa dibaca.
- `Sender.__init__`: `chunk_size` harus `int` di rentang `1..CHUNK_SIZE`, selain itu `ValueError`. `connect` default `socket.create_connection`.
- `send()`: bila `resume is None`, membuat sesi baru lalu mengirim. Bila `resume` diisi `TransferSessionDetail`, melanjutkan sesi. `on_session_started(transfer_id)` dipanggil setelah sesi dibuat atau di awal resume. Return `SendResult`. Side effect: menulis state dan checkpoint ke Storage, I/O jaringan.
- Parameter `folder` menerima `FolderScan` dan hanya dipakai saat `resume is None`. File dipersiapkan dari `folder.files` lewat `prepare_files`, lalu `relative_path` tiap `OutgoingFile` diisi dari hasil scan. `folder.files` kosong tetap menghasilkan OFFER yang valid asalkan `root_name` ada; `directories` boleh kosong. `_offer_header` menambahkan `root_name`, `directories`, dan `files[].relative_path` hanya pada mode folder.
- Pre-flight ukuran header berjalan sebelum sesi dibuat. Bila `header_size(offer) > MAX_HEADER`, `send` melempar `OfferTooLargeError` dan tidak ada baris sesi baru. Atributnya: `actual_bytes`, `limit_bytes`, `file_count`, `directory_count`. Pesan exception: `offer header is <actual_bytes> bytes, limit is <limit_bytes> bytes (<file_count> files, <directory_count> directories)`.
- Saat resume, `folder` diabaikan: OFFER dibangun ulang dari record Storage, sehingga `root_name`, `directories`, dan `relative_path` tidak dikirim ulang.

Exception yang bisa keluar dari `send()`: `OfferRejected` (atribut `transfer_id`, `reason`), `SenderCancelled` (atribut `transfer_id`), `SenderProtocolViolation`, `OfferTooLargeError`, `OSError`, `FileIntegrityError`, `ProtocolError`, `StateTransitionError`, `StorageError`.

#### Receiver (`src/transfer/receiver.py`)

```python
from src.transfer.receiver import (
    Receiver, OfferFile, Offer,
    ReceiverError, OfferValidationError, ProtocolViolation,
)

class Receiver:
    def __init__(
        self,
        storage,
        *,
        device_id=None,
        base_dir=None,
        approve=None,
        on_name_conflict=None,
        part_writer=None,
        now_ns=time.time_ns,
        control=None,
        peer_name=None,
    )
    def is_busy(self) -> bool
    def on_offer(self, header, conn)
```

`OfferFile` (frozen): `file_id`, `name`, `size`, `sha256`, `relative_path: str | None = None`. Property `path` mengembalikan `relative_path` bila ada, selain itu `name`.
`Offer` (frozen): `transfer_id`, `sender_device_id`, `receiver_device_id`, `files: tuple`, `root_name: str | None = None`, `directories: tuple[str, ...] = ()`.

Hook constructor:

- `approve(offer) -> bool`: keputusan terima offer. Default menolak.
- `on_name_conflict(file, destination) -> "rename" | "overwrite" | "skip"`: default `"rename"`.
- `part_writer(path, size_bytes, file_id) -> PartFileWriter`: default membuka `PartFileWriter`.
- `peer_name(sender_id) -> str | None`: nama peer untuk metadata.
- `control`: dict dengan `cancel_event`, `pause_event` (opsional), `decision` (`{"event", "value"}`). Default membuat ketiganya.
- `base_dir`: default `DIRECTP2P_RECEIVE_DIR` atau `~/Downloads/DirectP2P`.
- `now_ns`: callable waktu nanodetik.

`on_offer(header, conn)` adalah entry point yang dipanggil listener. Return `None` bila sukses, atau instance `Exception` bila gagal. Method ini tidak pernah melempar ke thread listener. `is_busy()` menunjukkan apakah sedang ada sesi incoming aktif.

Layout folder di sisi penerima:

- Destination file adalah `session_dir / root_name / relative_path` bila `root_name` ada, atau `session_dir / relative_path` bila tidak ada. Pada offer plain tanpa `relative_path`, hasilnya `session_dir / name`.
- `root_name` dan setiap entri `directories` dibuat setelah approval dan sebelum ACCEPT, dengan `mkdir(parents=True, exist_ok=True)`. Kegagalan membuat direktori menghasilkan REJECT `RECEIVER_ERROR` dan tidak ada baris sesi.
- Saat resume, root dan direktori dibuat ulang. Komponen path yang berupa symlink atau file ditolak sebelum `mkdir`, dengan REJECT `RECEIVER_ERROR`.
- `ACCEPT` untuk offer folder membawa `folder_layout: true`. Offer plain mengirim ACCEPT tanpa field itu.
- `original_name` pada record file diisi `OfferFile.path` (relative path bila ada).

Validasi offer:

- `root_name`, `directories`, dan `relative_path` divalidasi oleh `_parse_offer` lewat `_validate_relative_path`, `_validate_root_name`, dan `_check_path_invariants`. Aturannya: separator `/`, tanpa segmen kosong, `.`, atau `..`, tanpa drive atau path absolut, tanpa backslash, tanpa NUL atau karakter kontrol, maksimal 255 karakter per segmen dan 1024 karakter total, tanpa reserved name Windows, karakter `:*?"<>|`, atau titik/spasi di akhir segmen. Segmen terakhir `relative_path` harus sama dengan `name`.
- Invariant lintas entri: `relative_path` unik, `directories` unik, path file tidak sama dengan entri direktori, tidak ada path file yang menjadi induk path file lain, dan tidak ada tabrakan setelah normalisasi case-insensitive (`casefold()`).
- Pelanggaran aturan atau invariant menghasilkan `OfferValidationError`, lalu REJECT `INVALID_OFFER` tanpa sesi dan tanpa direktori dibuat.
- `files` kosong hanya diterima bila `root_name` ada.
- Pada resume, `original_name` tersimpan harus sama dengan `OfferFile.path`; perbedaan menghasilkan REJECT `SESSION_MISMATCH`.

#### PartFileWriter (`src/transfer/part_file.py`)

```python
from src.transfer.part_file import (
    PartFileWriter,
    PartFileError, PartFileValidationError, PartFileStateError, PartFileRecoveryError,
)

class PartFileWriter:
    @classmethod
    def open(cls, path, *, expected_size, storage, file_id, now_ns=time.time_ns)
    @property
    def offset(self) -> int
    def write_chunk(self, offset, payload) -> CheckpointRecord
    def close(self) -> None
```

Mendukung context manager (`with`). `open()` memulihkan `.part` dari checkpoint: memotong byte di atas checkpoint, atau menolak bila file hilang/lebih pendek dari checkpoint. `write_chunk()` menulis payload, `flush`, `fsync`, lalu commit checkpoint dengan CAS `expected_previous_offset_bytes=offset`. Return `CheckpointRecord`. `offset` adalah offset durable terakhir.

Contoh:

```python
with PartFileWriter.open(
    part_path, expected_size=size, storage=storage, file_id=file_id
) as writer:
    writer.write_chunk(writer.offset, payload)
```

#### State model (`src/transfer/state.py`)

```python
from src.transfer.state import (
    SessionState, FileState, SessionEvent, FileEvent,
    session_transition, file_transition,
    session_transition_allowed, file_transition_allowed,
    StateTransitionError,
)

def session_transition(state, event, **conditions) -> SessionState
def file_transition(state, event, **conditions) -> FileState
def session_transition_allowed(current, target) -> bool
def file_transition_allowed(current, target) -> bool
```

Semua pure function, tanpa I/O. `*_transition` melempar `StateTransitionError` bila edge tidak ada, guard gagal, atau tipe state/event salah. `*_transition_allowed` hanya memeriksa ada tidaknya edge, bukan guard.

Contoh:

```python
next_state = file_transition(
    FileState.Pending, FileEvent.Start, session_active=True, source_valid=True
)
```

#### Transport dan jaringan

`src/network/protocol.py`:

```python
from src.network.protocol import (
    PROTOCOL_VERSION, RESUME_TIMEOUT, MAX_HEADER, MAX_PAYLOAD,
    MESSAGE_TYPES, REQUIRED_FIELDS, REJECT_REASONS, FILE_FAILED_REASONS,
    ProtocolError, validate, recv_exact, header_size, send_message, recv_message,
)

def validate(header) -> None
def recv_exact(sock, n) -> bytes
def header_size(header) -> int
def send_message(sock, header, payload=b"") -> None
def recv_message(sock) -> tuple[dict, bytes]
```

Nilai konstanta: `PROTOCOL_VERSION = 1`, `RESUME_TIMEOUT = 20`, `MAX_HEADER = 32 * 1024`, `MAX_PAYLOAD = 1024 * 1024`. `REJECT_REASONS` dipakai validasi `RESUME_REJECT` (`SOURCE_MISSING`, `SOURCE_CHANGED`, `SESSION_MISMATCH`). `FILE_FAILED_REASONS` (`HASH_MISMATCH`, `SOURCE_INVALID`, `FILE_ERROR`). Detail wire ada di `docs/protocol-contract.md`.

`header_size(header)` mengembalikan panjang byte hasil `json.dumps(header, separators=(",", ":")).encode()`, ekspresi yang sama dengan yang dipakai `send_message` untuk batas `MAX_HEADER`. `send_message` menolak header di atas `MAX_HEADER` dengan `ProtocolError("header too large")`; `recv_message` menolak panjang di luar `1..MAX_HEADER` dengan `ProtocolError("header length out of range")`.

Metadata OFFER:

- `root_name` opsional, harus string tidak kosong.
- `directories` opsional, harus list string tidak kosong.
- `files[].relative_path` opsional, harus string tidak kosong.
- `files` boleh kosong hanya bila `root_name` ada; tanpa `root_name`, `validate` melempar `ProtocolError("invalid files")`.
- `validate` tidak memakai whitelist kunci, jadi kunci tambahan diterima.

ACCEPT hanya mewajibkan `transfer_id`. Receiver menambahkan `folder_layout: true` pada ACCEPT untuk offer folder, dan `validate` menerima kunci tambahan itu.

`src/network/listener.py`:

```python
from src.network.listener import TcpListener, PortUnavailable, TCP_PORT, CLIENT_TIMEOUT

TcpListener(port=TCP_PORT, host="0.0.0.0", on_offer=None, is_busy=None, sock=None)
# .start() -> None
# .stop() -> None
```

`TCP_PORT = 38471`, `CLIENT_TIMEOUT = 20`. Listener hanya meneruskan header `OFFER` atau `RESUME` ke `on_offer`; pesan lain ditutup. Bila `is_busy()` benar, listener mengirim `REJECT` reason `BUSY`.

`src/network/discovery.py`:

```python
from src.network.discovery import DiscoveryService, qualifying_broadcasts, UDP_PORT

DiscoveryService(device_id, device_name, tcp_port, interfaces=None, sock=None, now=None)
# .peers -> dict[device_id, dict]
# .start() -> None
# .stop() -> None
# .send_discover(sock) -> None
# .handle_datagram(data, addr, sock) -> None
```

`UDP_PORT = 38470`. Tiap entry `peers` berisi `device_name`, `ip`, `tcp_port`, `last_seen`, `online`.

#### File integrity (`src/file_integrity.py`)

```python
from src.file_integrity import (
    CHUNK_SIZE, FileIntegrityError, SourceFingerprint,
    sha256_file, source_fingerprint, validate_source, read_chunk,
)

def sha256_file(path) -> str
def source_fingerprint(path) -> SourceFingerprint
def validate_source(path, *, expected_size, expected_mtime_ns, expected_sha256) -> SourceFingerprint
def read_chunk(path, offset, chunk_size=CHUNK_SIZE) -> bytes
```

`CHUNK_SIZE = 1_048_576`. `SourceFingerprint` (frozen): `file_size`, `mtime_ns`, `sha256`. Hierarchy error ada di bagian F.

### B.3 Storage

Import publik:

```python
from src.storage import (
    Storage, open_storage,
    TransferRecord, TransferFileRecord, TransferSessionDetail,
    CheckpointRecord, HistoryRecord,
    StorageError, StorageValidationError, StorageNotFoundError,
    StorageConflictError, StorageConsistencyError, StorageTransactionError,
)

storage = open_storage(db_path)
# ... pakai storage ...
storage.close()
```

`open_storage(db_path)` menerima `str` atau `Path`, membuat parent directory bila perlu, membuka koneksi SQLite, menerapkan pragma, dan membuat schema. Detail method ada di bagian E.

## C. Callback dan event contract

### Event Application

Semua event dikirim sebagai `AppEvent(kind, data)` lewat `subscribe_events`.

| Kind | Kapan | Isi `data` |
|---|---|---|
| `peers_changed` | Poller mendeteksi snapshot peer berubah | `{"devices": [{"device_id", "device_name", "ip", "tcp_port", "online"}]}` |
| `offer_received` | Offer masuk dan menunggu approval | `{"transfer_id", "peer_device_id", "files": [{"file_id", "name", "size", "sha256", "relative_path"?}], "root_name", "directory_count"}` |
| `transfer_updated` | Poller melihat summary sesi aktif berubah | `{"transfer_id", "session": {...}}` (bentuk sama dengan `session` di `get_transfer_status`) |
| `transfer_finished` | Worker outgoing atau handler incoming selesai | `{"transfer_id", "direction", "status": dict | None, "error": str | None}` |

Aturan thread:

- Callback dijalankan di thread yang mengemit: poller, worker outgoing, atau listener incoming.
- Application tidak memegang lock saat memanggil callback.
- Exception dari callback ditelan; callback yang error tidak menghentikan transfer.
- Tidak ada urutan global antar thread. Jangan mengandalkan urutan event dari thread berbeda.
- Callback harus thread-safe dan cepat. Jangan memanggil `shutdown()` dari callback.
- Satu `transfer_finished` dikirim per sesi, dengan `error` berformat `"NamaException: pesan"` atau `None`. `OfferTooLargeError` dipetakan Application menjadi teks yang menyebut batas, ukuran aktual, jumlah file, jumlah direktori, dan saran memisahkan folder.
- Pada worker outgoing, `status` diisi ringkasan sesi terakhir dari Storage bila baris sesi ada, termasuk saat transfer gagal. Untuk sesi yang dibatalkan tanpa baris sesi, `status` berisi `{"session_state": "Cancelled"}`.

### Callback engine

| Hook | Dipanggil oleh | Signature | Aturan |
|---|---|---|---|
| `approve` | Receiver | `(offer: Offer) -> bool` | Exception dianggap menolak. Timeout ditentukan Application (`APPROVAL_TIMEOUT = 300`). |
| `on_name_conflict` | Receiver | `(file: OfferFile, destination: Path) -> str` | `"rename"` (default), `"overwrite"`, atau `"skip"`. Nilai lain diperlakukan `"rename"`. |
| `part_writer` | Receiver | `(path, size_bytes, file_id) -> PartFileWriter` | Exception membuat file `Failed`. |
| `peer_name` | Receiver | `(sender_id: str) -> str | None` | Exception atau `None` jatuh ke `sender_id`. |
| `on_session_started` | Sender | `(transfer_id: str) -> None` | Dipanggil sebelum transfer jaringan dimulai. |
| `connect` | Sender | `(addr, timeout) -> socket` | Default `socket.create_connection`. |
| `now_ns` | Application, Sender, Receiver, PartFileWriter | `() -> int` | Waktu nanodetik. |

`control` Receiver bukan callback, tetapi kontrak mutable: `cancel_event` (`threading.Event`), `pause_event` (`threading.Event`, opsional), `decision` (`{"event": Event, "value": str | None}`). Application saat ini hanya mengisi `cancel_event` dan `decision`; `pause_event` tidak pernah diisi, sehingga pause dari Application BELUM TERSEDIA.

## D. State contract

### SessionState (8 nilai)

| State | Makna | Kondisi masuk |
|---|---|---|
| `AwaitingApproval` | Offer sudah dibuat/diterima, menunggu keputusan | Sesi baru dibuat |
| `Transferring` | Transfer aktif | `Accept` atau `Retry`/`Skip`/`Resume` |
| `Paused` | Berhenti setelah `PAUSE_ACK` | `Pause` dari `Transferring` |
| `Interrupted` | Koneksi/peer/error menghentikan transfer | `Interrupt` |
| `Failed` | Minimal satu file gagal | `FileFailed` |
| `Completed` | Semua file antrean selesai | `QueueComplete` |
| `Cancelled` | Dibatalkan | `Cancel` |
| `Rejected` | Offer ditolak penerima | `Reject` |

### FileState (9 nilai)

| State | Makna | Kondisi masuk |
|---|---|---|
| `Pending` | Antre, belum mulai | Sesi baru dibuat |
| `Transferring` | Byte sedang dikirim/diterima | `Start` |
| `Paused` | Berhenti di checkpoint | `Pause` dengan guard |
| `Interrupted` | Berhenti di tengah, bisa diresume | `Interrupt` |
| `Verifying` | Semua byte diterima, verifikasi/finalisasi berjalan | `AllBytesReceived` |
| `Completed` | Hash cocok dan file difinalisasi | `VerifySuccess` |
| `Failed` | Error, menunggu retry/skip | `FileError` atau `VerifyFailed` |
| `Cancelled` | Dibatalkan | `Cancel` |
| `Skipped` | Dilewati | `Skip` |

### Transisi sesi yang diizinkan

| Dari | Event -> Tujuan |
|---|---|
| `AwaitingApproval` | `Accept` -> `Transferring`; `Reject` -> `Rejected`; `Cancel` -> `Cancelled`; `Interrupt` -> `Interrupted`; `FileFailed` -> `Failed` |
| `Transferring` | `Pause` -> `Paused`; `Interrupt` -> `Interrupted`; `FileFailed` -> `Failed`; `QueueComplete` -> `Completed`; `Cancel` -> `Cancelled` |
| `Paused` | `Resume` -> `Transferring` (guard `resume_negotiated`); `Interrupt` -> `Interrupted`; `Cancel` -> `Cancelled` |
| `Interrupted` | `Resume` -> `Transferring` (guard `peer_available`, `resume_negotiated`); `ResumeUnavailable` -> `Interrupted`; `Cancel` -> `Cancelled` |
| `Failed` | `Retry` -> `Transferring`; `Skip` -> `Transferring`; `Cancel` -> `Cancelled` |

Tidak ada transisi keluar dari `Completed`, `Cancelled`, `Rejected`.

### Transisi file yang diizinkan

| Dari | Event -> Tujuan |
|---|---|
| `Pending` | `Start` -> `Transferring` (guard `session_active`, `source_valid`); `Skip` -> `Skipped`; `Cancel` -> `Cancelled`; `Interrupt` -> `Interrupted` |
| `Transferring` | `Pause` -> `Paused` (guard `chunk_finished`, `pause_confirmed`); `Interrupt` -> `Interrupted`; `AllBytesReceived` -> `Verifying`; `FileError` -> `Failed`; `Cancel` -> `Cancelled` |
| `Paused` | `Resume` -> `Transferring` (guard `resume_negotiated`); `Interrupt` -> `Interrupted`; `Cancel` -> `Cancelled` |
| `Interrupted` | `Resume` -> `Transferring` (guard `peer_available`, `source_valid`, `offset_agreed`); `ResumeUnavailable` -> `Interrupted`; `SourceInvalid` -> `Failed`; `Cancel` -> `Cancelled` |
| `Verifying` | `VerifySuccess` -> `Completed`; `VerifyFailed` -> `Failed`; `Cancel` -> `Cancelled` |
| `Failed` | `Retry` -> `Transferring` (guard `_retry`); `Skip` -> `Skipped`; `Cancel` -> `Cancelled` |

Guard `_retry` membutuhkan `source_valid`, `checkpoint_valid`, `resume_negotiated`, dan bila `offset != 0` maka `sha256_mismatch` harus `False`.

Tidak ada transisi keluar dari `Completed`, `Cancelled`, `Skipped`.

### Penegakan di Storage

`Storage.update_session_state` dan `update_file_state` memanggil `session_transition_allowed` / `file_transition_allowed`. Edge yang tidak ada ditolak dengan `StorageConflictError`. Guard tidak dievaluasi Storage; engine harus memastikannya sebelum menulis. `update_file_state` juga menolak `Completed` bila `offset_bytes != size_bytes`.

## E. Storage contract reference

Detail skema, kolom, dan aturan desain ada di `docs/storage-contract.md`. Bagian ini hanya merangkum API yang dipakai engine dan efeknya.

### Thread safety

`Storage` membungkus satu koneksi `sqlite3` dengan opsi default (`check_same_thread=True`) dan tidak thread-safe. Pakai satu instance `Storage` per thread, dibuka lewat `open_storage`. Pragma: `foreign_keys = ON`, `journal_mode = WAL`, `synchronous = FULL`, `busy_timeout = 5000`. Semua mutasi memakai `BEGIN IMMEDIATE`.

### Method publik

| Signature | Return | Fungsi | Efek DB |
|---|---|---|---|
| `get_device_id()` | `str` | Baca `device_id` | `SELECT app_metadata` |
| `initialize_device_id(device_id=None)` | `str` | Buat atau baca `device_id` | Insert bila belum ada, dalam transaksi |
| `create_transfer_session(record)` | `TransferRecord` | Buat sesi | Insert `transfers` |
| `add_transfer_files(transfer_id, files)` | `list[TransferFileRecord]` | Tambah file ke sesi | Insert `transfer_files` |
| `create_transfer_with_files(record, files)` | `TransferSessionDetail` | Buat sesi dan file sekaligus | Insert keduanya satu transaksi |
| `get_transfer_session(transfer_id)` | `TransferSessionDetail` | Baca sesi dan file | `SELECT` |
| `get_transfer_file(file_id)` | `TransferFileRecord` | Baca satu file | `SELECT` |
| `get_files_by_transfer(transfer_id)` | `list[TransferFileRecord]` | Baca file sesi | `SELECT ... ORDER BY file_index` |
| `get_resumable_sessions(local_device_id=None)` | `list[TransferSessionDetail]` | Sesi `Paused`/`Interrupted`/`Failed` yang masih punya file resumable | `SELECT` |
| `get_sessions_by_state(session_state, local_device_id=None)` | `list[TransferSessionDetail]` | Sesi dengan state tertentu | `SELECT` |
| `update_session_state(transfer_id, new_state, *, updated_at_ns, completed_at_ns=None, error_code=None, error_message=None)` | `TransferRecord` | Ubah state sesi | `UPDATE`, validasi edge |
| `update_file_state(file_id, new_state, *, updated_at_ns, completed_at_ns=None, error_code=None, error_message=None)` | `TransferFileRecord` | Ubah state file | `UPDATE`, validasi edge |
| `update_file_checkpoint(file_id, *, new_offset_bytes, updated_at_ns, expected_previous_offset_bytes=None)` | `CheckpointRecord` | Majukan offset durable | `UPDATE offset_bytes` |
| `get_latest_checkpoint(file_id)` | `CheckpointRecord` | Baca offset dan state | `SELECT` |
| `mark_file_completed(file_id, *, final_name, destination_path, sha256_verified, size_bytes, updated_at_ns, completed_at_ns)` | `TransferFileRecord` | Finalisasi metadata file | `UPDATE` ke `Completed` |
| `reset_file_for_retry(file_id, *, updated_at_ns, reset_offset_bytes)` | `TransferFileRecord` | Reset file `Failed` untuk retry | `UPDATE`, clear field verifikasi |
| `discard_file_partial(file_id, *, updated_at_ns)` | `TransferFileRecord` | Buang partial | `UPDATE` offset 0, `part_path` NULL |
| `list_transfer_history(*, direction=None, limit=None, offset=0)` | `list[HistoryRecord]` | Riwayat file terminal dan sesi `Rejected` | `SELECT` union |
| `delete_history_records(transfer_ids)` | `int` | Hapus riwayat | `DELETE` transfer dan file |
| `cleanup_transfer_metadata(transfer_id, *, mode)` | `None` | Hapus metadata menurut mode | `DELETE` |
| `close()` | `None` | Tutup koneksi | - |

`mode` untuk `cleanup_transfer_metadata`: `rejected_session`, `cancelled_session`, `retire_unresumable`.

### Aturan checkpoint

- `BEGIN IMMEDIATE` menyerialkan penulis.
- `expected_previous_offset_bytes` adalah CAS: mismatch menghasilkan `StorageConflictError`.
- Offset tidak boleh mundur; gunakan `reset_file_for_retry`.
- `new_offset_bytes > size_bytes` ditolak `StorageValidationError`.
- Offset sama bersifat idempotent: tidak menulis, mengembalikan record saat ini.

Method yang dipakai engine:

- Sender: `get_transfer_file`, `get_transfer_session`, `create_transfer_with_files`, `update_session_state`, `update_file_state`, `update_file_checkpoint`, `get_files_by_transfer`, `discard_file_partial`.
- Receiver: `get_device_id`, `get_transfer_session`, `create_transfer_with_files`, `update_session_state`, `get_transfer_file`, `update_file_state`, `get_latest_checkpoint`, `mark_file_completed`, `reset_file_for_retry`, `discard_file_partial`, `get_files_by_transfer`.
- PartFileWriter: `get_latest_checkpoint`, `update_file_checkpoint`.
- Application: `open_storage`, `initialize_device_id`, `get_sessions_by_state`, `update_session_state`, `update_file_state`, `get_transfer_session`, `list_transfer_history`, `get_resumable_sessions`.

## F. Error contract

### Hierarchy per layer

```text
ApplicationError
|-- BusyError
|-- PeerUnavailableError
`-- NotRunningError

SenderError
|-- OfferRejected          (transfer_id, reason)
|-- SenderProtocolViolation
|-- SenderCancelled         (transfer_id)
`-- OfferTooLargeError     (actual_bytes, limit_bytes, file_count, directory_count)

ReceiverError
|-- OfferValidationError
`-- ProtocolViolation

PartFileError
|-- PartFileValidationError
|-- PartFileStateError
`-- PartFileRecoveryError

StateTransitionError(ValueError)

StorageError
|-- StorageValidationError
|-- StorageNotFoundError
|-- StorageConflictError
|-- StorageConsistencyError
`-- StorageTransactionError

ProtocolError

FileIntegrityError
|-- SourceAccessError
|   |-- SourceNotFoundError
|   `-- SourceUnreadableError
|-- SourceValidationError
|   |-- SourceSizeMismatchError
|   |-- SourceMtimeMismatchError
|   `-- SourceHashMismatchError
`-- ChunkReadError
    |-- ChunkOffsetError
    `-- ChunkSizeError
```

`PortUnavailable` adalah `Exception` biasa dari `src.network.listener`.

### Penyebab umum dan dampak

| Exception | Penyebab umum | Dampak state | Penanganan |
|---|---|---|---|
| `NotRunningError` | `send_files` / `resume_transfer` sebelum `start()` | Tidak berubah | Panggil `start()` dulu |
| `PeerUnavailableError` | Peer tidak ada atau offline | Tidak berubah | Refresh `get_devices()` |
| `BusyError` | Sesi lain aktif | Tidak berubah | Tunggu sesi selesai |
| `ApplicationError` | Path tidak valid, transfer tidak resumable | Tidak berubah | Perbaiki input |
| `OfferRejected` | Penerima menolak offer | Sesi `Rejected` | Tampilkan `reason` |
| `OfferTooLargeError` | Header OFFER folder melebihi `MAX_HEADER` | Tidak ada sesi dibuat | Pilih folder lebih kecil atau kirim terpisah |
| `SenderCancelled` | Penerima mengirim `CANCEL` | Sesi `Cancelled` | Berhenti |
| `SenderProtocolViolation` | Balasan protokol tidak sesuai | File/sesi `Interrupted` atau `Failed` | Laporkan, cek peer |
| `OSError` saat connect | Host tidak bisa dihubungi | Sesi `Failed` | Tawarkan retry |
| `OSError` saat OFFER | Koneksi putus | File `Interrupted` | Tawarkan resume |
| `FileIntegrityError` | Sumber berubah/hilang saat kirim | File `Failed` atau `Interrupted` | Retry setelah sumber valid |
| `ProtocolError` | Frame rusak atau field tidak valid | `Interrupted` | Tutup koneksi |
| `OfferValidationError` | Header OFFER tidak valid | Offer ditolak `INVALID_OFFER` | Jangan proses |
| `ProtocolViolation` | Urutan pesan/offset salah | `Interrupted` atau `Failed` | Tutup koneksi |
| `PartFileValidationError` | Argumen/offset/payload tidak valid | File `Failed` (`FILE_ERROR`) | Bug pemanggil |
| `PartFileStateError` | Offset tidak cocok atau writer tertutup | File `Failed` | Reset checkpoint |
| `PartFileRecoveryError` | `.part` hilang/lebih pendek dari checkpoint | File `Failed` | Retry dari nol |
| `StateTransitionError` | Edge/guard tidak legal | Engine menangkap dan tidak menulis | Cek state aktual |
| `StorageValidationError` | Nilai argumen tidak valid | Tidak berubah | Perbaiki argumen |
| `StorageNotFoundError` | ID tidak ada | Tidak berubah | Cek ID |
| `StorageConflictError` | Edge ilegal, CAS mismatch, prasyarat gagal | Tidak berubah | Baca state terbaru |
| `StorageConsistencyError` | Baris DB tidak konsisten | Tidak berubah | Investigasi DB |
| `StorageTransactionError` | Lock/busy/commit gagal | Transaksi di-rollback | Retry operasi |
| `PortUnavailable` | Port TCP 38471 dipakai | `start()` gagal | Pilih port lain |
| `SourceNotFoundError` | File sumber hilang | File `Failed`/ditolak | Minta file lagi |
| `SourceHashMismatchError` | Isi berubah | File `Failed`/ditolak | Kirim ulang |

Application tidak melempar error worker ke pemanggil `send_files`; error worker masuk ke `get_transfer_status()["last_error"]` dan event `transfer_finished`. Exception di callback event ditelan.

## G. Integration examples

### Mulai transfer dan pantau status

```python
from src.app import Application

app = Application("data/history.db", receive_dir="D:/Downloads/DirectP2P")
app.start()

def on_event(event):
    if event.kind == "transfer_updated":
        print("state:", event.data["session"]["session_state"])
    elif event.kind == "transfer_finished":
        print("selesai:", event.data["transfer_id"], "error:", event.data["error"])

unsubscribe = app.subscribe_events(on_event)

devices = [d for d in app.get_devices() if d["online"]]
app.send_files(devices[0]["device_id"], ["C:/data/laporan.pdf"])

status = app.get_transfer_status()
print(status["busy"], status["direction"], status["transfer_id"])
for file in (status["session"] or {}).get("files", []):
    print(file["original_name"], file["file_state"], file["offset_bytes"], file["size_bytes"])

unsubscribe()
app.shutdown()
```

### Kirim folder

```python
info = app.preview_folder("C:/data/proyek")
print(info["root_name"], info["file_count"], info["directory_count"])
print(info["header_bytes"], info["limit_bytes"])

app.send_folder(devices[0]["device_id"], "C:/data/proyek")
# atau dispatcher yang sama untuk file dan folder:
app.send_paths(devices[0]["device_id"], ["C:/data/proyek"])
```

Pada engine langsung, hasil scan diteruskan lewat parameter `folder`:

```python
from src.transfer.folder_scan import scan_folder
from src.transfer.sender import Sender

scan = scan_folder("C:/data/proyek")
sender = Sender(storage, device_id=storage.get_device_id())
result = sender.send(
    "192.168.1.20",
    38471,
    None,
    receiver_device_id="11111111-1111-1111-1111-111111111111",
    folder=scan,
)
```

### Approval offer masuk

```python
def on_event(event):
    if event.kind == "offer_received":
        # putuskan di luar callback bila butuh UI; accept_transfer aman dipanggil cepat
        app.accept_transfer()

app.subscribe_events(on_event)
```

`accept_transfer()` mengembalikan `False` bila tidak ada offer pending. Offer kedaluwarsa setelah `APPROVAL_TIMEOUT = 300` detik dan dianggap ditolak.

### Resume setelah restart

```python
for session in app.get_resumable_sessions():
    if session["direction"] != "outgoing":
        continue
    try:
        app.resume_transfer(session["transfer_id"])
    except Exception as exc:
        print("tidak bisa resume", session["transfer_id"], exc)
```

Untuk sesi incoming, `resume_transfer` mengembalikan `False`; penerima menunggu sender reconnect.

### Pause dan resume

Pause dari Application BELUM TERSEDIA: tidak ada `Application.pause_transfer`, dan Application tidak mengisi `pause_event` pada `control` Receiver. Yang tersedia adalah resume sesi `outgoing`:

```python
app.resume_transfer(transfer_id)            # seluruh sesi
app.resume_transfer(transfer_id, file_id)   # satu file, hanya bila file lain Completed
```

`Sender` dan `Receiver` sendiri mendukung alur `PAUSE`/`PAUSE_ACK` lewat protokol, tetapi pemanggil harus menyediakan `pause_event` pada `control` Receiver. UI tidak punya jalur resmi untuk itu saat ini.

### Retry, skip, cancel

```python
app.cancel_transfer()  # incoming aktif
app.retry_file()       # incoming, hanya bila ada file Failed
app.skip_file()        # incoming, hanya bila ada file Failed
```

Masing-masing mengembalikan `bool`: `True` bila permintaan dikirim.

### Riwayat

```python
for record in app.get_transfer_history(direction="outgoing", limit=10):
    print(record.name, record.status, record.size_bytes, record.peer_device_name)
```

### Engine langsung (tooling, bukan UI)

```python
from src.storage import open_storage
from src.transfer.sender import Sender

storage = open_storage("data/history.db")
try:
    sender = Sender(storage, device_id=storage.get_device_id())
    result = sender.send(
        "192.168.1.20",
        38471,
        ["C:/data/laporan.pdf"],
        receiver_device_id="11111111-1111-1111-1111-111111111111",
    )
    print(result.transfer_id, result.completed_file_ids)
finally:
    storage.close()
```

### Storage langsung (tooling)

```python
from src.storage import open_storage

storage = open_storage("data/history.db")
try:
    detail = storage.get_transfer_session(transfer_id)
    checkpoint = storage.get_latest_checkpoint(detail.files[0].file_id)
    print(checkpoint.offset_bytes, checkpoint.file_state)
finally:
    storage.close()
```

## H. Integration rules

- UI memakai `Application` saja. Jangan buka SQLite langsung, jangan import `src.storage.store` untuk query ad hoc, dan jangan panggil `Sender`/`Receiver` dari UI.
- Satu `Storage` per thread. Jangan berbagi instance antar thread.
- Jangan mengubah state lewat SQL. Semua perubahan state lewat API Storage agar edge dan invariant diperiksa.
- Jangan menduplikasi fungsi yang sudah ada: hashing dari `src.file_integrity`, transisi dari `src.transfer.state`, framing dari `src.network.protocol`.
- Callback event berjalan di thread emitter, tanpa lock Application, tanpa urutan global. Jangan memblokir, jangan memanggil `shutdown()`, dan tangani data secara thread-safe.
- `send_files`, `send_folder`, `send_paths`, dan `resume_transfer` asinkron. Baca hasil dari `get_transfer_status()`, `transfer_updated`, dan `transfer_finished`.
- `send_paths` hanya dispatcher: satu direktori menjadi `send_folder`, kumpulan file reguler menjadi `send_files`, campuran ditolak. Satu folder root per sesi; multi-file plain tetap boleh dalam satu sesi.
- Direktori bukan entitas state. `directories` tidak pernah menjadi `OutgoingFile`, tidak menerima `file_id`, dan tidak masuk antrean CHUNK atau ACK.
- Semua path di wire (`root_name`, `directories`, `relative_path`) memakai `/` dan bersifat relatif. Jangan membangun path wire dari separator platform.
- `resume_transfer` hanya untuk sesi `outgoing`; sesi `incoming` mengembalikan `False`.
- `cancel_transfer`, `retry_file`, `skip_file` hanya berlaku untuk sesi incoming aktif.
- Approval offer dijawab dalam `APPROVAL_TIMEOUT` detik.
- Jangan menebak nama method, parameter, atau event. Cek `src/` bila ragu; daftar BELUM TERSEDIA di dokumen ini bisa berubah.
