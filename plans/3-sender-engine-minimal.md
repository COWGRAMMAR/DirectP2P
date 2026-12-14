# Plan 3: Sender Engine Minimal

Status: selesai dan terverifikasi per 11 Desember 2026 (Tahap 1-3). Diimplementasikan oleh sesi ini: src/transfer/sender.py, tests/test_sender.py, update docs/struktur-file.md. Hasil suite: 181 test lulus dengan interpreter %LOCALAPPDATA%\DirectP2P\.venv, exit code 0.
Sumber: `docs/DirectP2P-MVP-v4.md` (4.1, 4.3, 5.2, 7, 8.1-8.10, 9.1-9.4, 10, 11), `docs/PROTOCOL_CONTRACT.md`, dan kode `src/network/protocol.py`, `src/network/listener.py`, `src/file_integrity.py`, `src/transfer/state.py`, `src/transfer/part_file.py`, `src/transfer/receiver.py`, `src/storage/store.py`.

## Tujuan

Menyediakan Sender Engine minimal yang mengirim satu sesi berisi satu atau beberapa file ke Receiver yang sudah ada: menyiapkan metadata, mengirim `OFFER`, menunggu `ACCEPT` atau `REJECT`, mengirim chunk Stop-and-Wait, memvalidasi setiap `ACK`, mengirim `COMPLETE`, dan menunggu `COMPLETE_ACK`.

## Fakta dependency saat plan dibuat

| Dependency | Status di repo | Yang dipakai Sender |
|---|---|---|
| `src/network/protocol.py` | tersedia | `send_message`, `recv_message`, `ProtocolError`, `PROTOCOL_VERSION`, `MAX_PAYLOAD` |
| `src/network/listener.py` | tersedia | Tidak dipakai langsung. Sender membuat koneksi TCP keluar sendiri karena belum ada helper untuk itu |
| `src/file_integrity.py` | tersedia | `source_fingerprint`, `validate_source`, `read_chunk`, `CHUNK_SIZE`, error hierarchy |
| `src/transfer/state.py` | tersedia | `file_transition`, `session_transition`, `FileState`, `SessionState`, event |
| `src/transfer/part_file.py` | tersedia | Tidak dipakai. Itu milik sisi penerima |
| `src/transfer/receiver.py` | tersedia | Tidak diubah. Dipakai sebagai peer nyata di satu integration test |
| `src/storage/store.py` | tersedia | `get_device_id`, `create_transfer_session`, `add_transfer_files`, `get_transfer_file`, `update_file_state`, `update_session_state`, `update_file_checkpoint` |

Catatan hasil pembacaan kode:

- `protocol.send_message` sudah memvalidasi header `OFFER`, `CHUNK`, `ACK`, `COMPLETE`, dan `COMPLETE_ACK`, termasuk UUID, offset, dan `payload_size` sesuai panjang payload.
- `protocol.recv_message` sudah memvalidasi framing dan field wajib. Sender tetap harus memeriksa kecocokan semantik `transfer_id`, `file_id`, dan `offset`.
- Receiver mengirim `ACK` dengan `offset` awal chunk yang diterima (`receiver.py` `_send_ack`), bukan offset akhir. Sender membandingkan dengan offset chunk yang dikirim.
- Receiver mengirim `COMPLETE_ACK` hanya setelah verifikasi SHA-256 dan finalisasi berhasil.
- `Storage.update_file_state(Completed)` menolak jika `offset_bytes != size_bytes`. Sender harus memperbarui checkpoint ke ukuran file terlebih dahulu jika ingin menandai file `Completed`.
- Belum ada helper koneksi TCP keluar. Implementasi minimal diletakkan di `sender.py` dengan `socket.create_connection`.

## Batas cakupan

Masuk cakupan:
- Modul baru `src/transfer/sender.py`.
- Test baru `tests/test_sender.py`.
- Update `docs/struktur-file.md` untuk dua file baru.

Tidak masuk cakupan:
- Integrasi Sender dan Receiver ke `main.py`, Session Manager, TUI, command layer, file picker.
- Resume negotiation, Pause/Resume, Retry/Skip/Cancel Session, automatic retry atau backoff.
- Perubahan `src/network/*`, `src/storage/*`, `src/transfer/state.py`, `src/transfer/part_file.py`, `src/transfer/receiver.py`, `src/main.py`.
- `git add`, `git commit`, `git push`.

## API yang direncanakan

```python
class SenderError(Exception): ...
class OfferRejected(SenderError):
    transfer_id: str
    reason: str
class SenderProtocolViolation(SenderError): ...

@dataclass(frozen=True)
class OutgoingFile:
    file_id: str
    path: Path
    name: str
    size: int
    sha256: str
    mtime_ns: int

@dataclass(frozen=True)
class SendResult:
    transfer_id: str
    completed_file_ids: tuple[str, ...]

def prepare_files(paths) -> list[OutgoingFile]: ...

class Sender:
    def __init__(self, storage, *, device_id=None, now_ns=time.time_ns,
                 connect=None, chunk_size=CHUNK_SIZE) -> None: ...

    def send(self, host, port, paths, *, receiver_device_id) -> SendResult: ...
```

Perilaku:

| Bagian | Aturan |
|---|---|
| `prepare_files` | Setiap path divalidasi ada dan dapat dibaca. Metadata diambil dengan `source_fingerprint`: `size`, `mtime_ns`, `sha256`. `file_id` dan `uuid4()`. `name` adalah nama file polos. Error sumber dipropagasi dari `file_integrity` |
| `connect` | Callable `connect(address, timeout) -> socket`. Default `socket.create_connection`. Dipakai test untuk menyuntikkan socket. |
| `device_id` | Default `storage.get_device_id()` saat `send` dipanggil. |
| `chunk_size` | Default `CHUNK_SIZE`, tidak boleh melebihi `CHUNK_SIZE`. |

Konstanta timeout di `sender.py`: `TCP_CONNECT_TIMEOUT = 20`, `OFFER_TIMEOUT = 20`, `ACK_TIMEOUT = 20`, `COMPLETE_TIMEOUT = 20` (detik, tanpa retry).

## Alur pengiriman

### A. OFFER

1. `prepare_files(paths)` menghasilkan metadata. Minimal satu file, `file_id` unik.
2. `transfer_id = uuid4()`. Header `OFFER` berisi `transfer_id`, `sender_device_id`, `receiver_device_id`, dan `files` (`file_id`, `name`, `size`, `sha256`).
3. Buat `TransferRecord` arah `outgoing`, state `AwaitingApproval`, lalu `create_transfer_session`. Lalu `add_transfer_files` dengan `file_index` sesuai urutan, `source_path`, `mtime_ns`, `sha256_expected`, `part_path=None`, `destination_path=None`.
4. Buat koneksi TCP, kirim `OFFER`, lalu tunggu satu pesan dengan timeout `OFFER_TIMEOUT`.
5. `REJECT`: transisi sesi `AwaitingApproval` + `Reject` menjadi `Rejected`, update Storage, tutup koneksi, raise `OfferRejected(transfer_id, reason)`.
6. `ACCEPT` dengan `transfer_id` cocok: transisi sesi `Accept` menjadi `Transferring`, update Storage, lanjut.
7. Tipe lain atau `transfer_id` tidak cocok: `SenderProtocolViolation`, sesi ditandai gagal, koneksi ditutup.

### B. CHUNK per file

1. Sebelum mengirim file, validasi ulang sumber dengan `validate_source(path, expected_size, expected_mtime_ns, expected_sha256)`. Jika gagal, file `Failed`, sesi `Failed`, raise.
2. Transisi file `Pending` + `Start` (kondisi `session_active=True`, `source_valid=True`) menjadi `Transferring`, update Storage.
3. Loop dari offset 0 sampai ukuran file:
   - `payload = read_chunk(path, offset)`.
   - Header `CHUNK`: `transfer_id`, `file_id`, `offset`, `payload_size=len(payload)`.
   - `send_message(conn, header, payload)`.
   - Tunggu satu pesan dengan timeout `ACK_TIMEOUT`.
   - Wajib `type == "ACK"` dan `transfer_id`, `file_id`, `offset` sama persis dengan chunk yang dikirim. Jika tidak, `SenderProtocolViolation`.
   - Baru setelah ACK valid, `offset += len(payload)`. Ini Stop-and-Wait: hanya satu chunk menunggu ACK.
4. File berukuran 0 tidak mengirim chunk.

### C. COMPLETE

1. Setelah semua byte mendapat ACK, kirim `COMPLETE` (`transfer_id`, `file_id`).
2. Tunggu satu pesan dengan timeout `COMPLETE_TIMEOUT`.
3. Wajib `type == "COMPLETE_ACK"` dengan `transfer_id` dan `file_id` cocok. Jika tidak, `SenderProtocolViolation`.
4. Setelah `COMPLETE_ACK` valid: `update_file_checkpoint(file_id, new_offset_bytes=size_bytes, ...)`, transisi `Transferring` + `AllBytesReceived` menjadi `Verifying`, update Storage, transisi `Verifying` + `VerifySuccess` menjadi `Completed`, update Storage dengan `completed_at_ns`.
5. File berikutnya diproses berurutan. Setelah file terakhir: transisi sesi `Transferring` + `QueueComplete` menjadi `Completed`, update Storage dengan `completed_at_ns`.
6. `SendResult(transfer_id, completed_file_ids)` dikembalikan.

## Validasi dan penanganan kegagalan

| Kondisi | Tindakan |
|---|---|
| File sumber tidak ditemukan atau tidak dapat dibaca | Error dari `file_integrity` dipropagasi; sesi `Failed` bila sudah tercatat |
| Sumber berubah setelah fingerprint | `validate_source` gagal; file dan sesi `Failed` |
| Koneksi TCP gagal | `OSError` dari `connect` dipropagasi; sesi `Failed` |
| Peer mengirim `REJECT` | Sesi `Rejected`, raise `OfferRejected` |
| Tipe pesan tidak sesuai | `SenderProtocolViolation`; file dan sesi `Interrupted` |
| `ACK` dengan id atau offset salah | `SenderProtocolViolation`; file dan sesi `Interrupted` |
| Koneksi putus saat menunggu `ACK` atau `COMPLETE_ACK` | File dan sesi `Interrupted`, koneksi ditutup, error dipropagasi |
| Pesan protokol tidak valid | `ProtocolError` dipropagasi; file dan sesi `Interrupted` |

Aturan:
- Pesan yang tidak sesuai tidak pernah dianggap ACK sah.
- Setelah kegagalan yang membuat status tidak pasti, pengiriman tidak dilanjutkan.
- Exception tidak ditelan tanpa informasi. Error state-marking Storage pada jalur kegagalan dilaporkan sebagai penyebab tambahan, bukan mengganti error utama.
- Socket selalu ditutup di `finally`.

## Integrasi State dan Storage

| Kejadian | Transisi state | Storage |
|---|---|---|
| Sesi dibuat | `AwaitingApproval` | `create_transfer_session`, `add_transfer_files` |
| `ACCEPT` diterima | `AwaitingApproval` + `Accept` menjadi `Transferring` | `update_session_state` |
| `REJECT` diterima | `AwaitingApproval` + `Reject` menjadi `Rejected` | `update_session_state` |
| File mulai | `Pending` + `Start` menjadi `Transferring` | `update_file_state` |
| `COMPLETE_ACK` diterima | `Transferring` + `AllBytesReceived` menjadi `Verifying`, lalu `Verifying` + `VerifySuccess` menjadi `Completed` | `update_file_checkpoint`, `update_file_state` dua kali |
| Antrean selesai | `Transferring` + `QueueComplete` menjadi `Completed` | `update_session_state` |
| Kegagalan transfer | File `Interrupted` atau `Failed`, sesi mengikuti | `update_file_state`, `update_session_state` |

Tidak ada SQL langsung dari `sender.py` dan tidak ada state machine baru.

## Tahapan

### Tahap 1: Metadata, koneksi, dan OFFER

- `OutgoingFile`, `SendResult`, error hierarchy, `prepare_files`.
- Koneksi TCP keluar minimal dan konstanta timeout.
- Penyimpanan sesi awal dan daftar file ke Storage.
- `OFFER`, `ACCEPT`, `REJECT` beserta update state.
- Test: metadata OFFER benar; ACCEPT; REJECT dengan reason; tipe respons salah; Storage gagal saat membuat sesi.

### Tahap 2: CHUNK Stop-and-Wait dan ACK

- Loop chunk dengan `read_chunk`, validasi ulang sumber per file, transisi file ke `Transferring`.
- Validasi ACK: tipe, `transfer_id`, `file_id`, `offset`.
- Penanganan koneksi putus dan pesan tidak valid menjadi `Interrupted`.
- Test: file kecil; file lebih dari 1 MiB; chunk terakhir lebih kecil; beberapa file berurutan; Stop-and-Wait (tidak ada chunk kedua sebelum ACK); ACK offset salah; ACK id salah; tipe pesan salah; sumber berubah; koneksi putus.

### Tahap 3: COMPLETE, integrasi state, dan verifikasi

- `COMPLETE` dan `COMPLETE_ACK`, update checkpoint dan state sampai `Completed`, penyelesaian sesi.
- Test: COMPLETE hanya setelah semua ACK; COMPLETE_ACK valid; COMPLETE_ACK tidak valid atau tidak diterima; file berukuran 0.
- Satu integration test memakai `TcpListener(on_offer=receiver.on_offer)` dan `Receiver` nyata pada port loopback ephemeral, dua database Storage sementara, dan direktori terima sementara.
- Jalankan seluruh test dengan interpreter proyek.

## File yang disentuh

| File | Aksi | Catatan |
|---|---|---|
| `src/transfer/sender.py` | baru | milik plan ini |
| `tests/test_sender.py` | baru | milik plan ini |
| `docs/struktur-file.md` | tambah 2 baris | `sender.py` dan `test_sender.py` |

Tidak ada file lain yang diubah.

## Keputusan yang perlu disetujui

1. Signature `send(host, port, paths, *, receiver_device_id)` dan fungsi publik `prepare_files(paths)`.
2. Sumber divalidasi ulang penuh (`file_size`, `mtime_ns`, SHA-256) sebelum tiap file dikirim, sesuai MVP 9.2.
3. `ACK` sah hanya jika tipe `ACK` dan `transfer_id`, `file_id`, `offset` sama persis dengan chunk terakhir.
4. `COMPLETE_ACK` dipetakan ke `Verifying` lalu `Completed` pada sisi sender, dengan checkpoint dinaikkan ke ukuran file terlebih dahulu.
5. Kegagalan setelah `ACCEPT` menandai file dan sesi `Interrupted`, kecuali kegagalan sumber saat memulai file yang menandai `Failed`.
6. `REJECT` menandai sesi `Rejected` dan koneksi ditutup.
7. `connect` dapat disuntikkan untuk test; default `socket.create_connection`.
8. Timeout 20 detik per fase tanpa retry.
9. Tidak ada perubahan Network Layer; koneksi keluar dibuat di `sender.py`.

## Risiko

- `Receiver` dikerjakan di sesi lain. Integration test bergantung pada API dan perilakunya saat ini; jika Receiver berubah, test perlu disesuaikan.
- Semantik `ACK.offset` adalah offset awal chunk. Perubahan di Receiver akan memutus Sender.
- `validate_source` menghitung SHA-256 penuh, sehingga file besar divalidasi dua kali (saat prepare dan sebelum kirim). Ini sesuai MVP, tetapi lambat untuk file besar.
- `Storage.update_file_state(Completed)` mensyaratkan offset sama dengan ukuran file, sehingga urutan checkpoint lalu state harus dipertahankan.
- Test memakai socket lokal dan Storage sementara; perilaku LAN nyata belum diuji.

## Verifikasi akhir

Plan dianggap selesai bila seluruh test repository lulus dengan interpreter proyek, `docs/struktur-file.md` memuat `src/transfer/sender.py` dan `tests/test_sender.py`, dan laporan memisahkan implementasi nyata, test dengan mock, serta bagian yang belum dapat diuji.
