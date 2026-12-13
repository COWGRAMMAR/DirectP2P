# Plan 2: Receiver Engine Minimal

Status: selesai diimplementasikan 2026-12-11. Plan dipertahankan sebagai catatan modul dan troubleshooting.
Sumber: `docs/DirectP2P-MVP-v4.md` (4.5, 6, 6.1, 7.3, 8.1-8.5, 8.9, 8.10, 9.1-9.4, 13), `docs/PROTOCOL_CONTRACT.md`, `docs/storage-contract.md`, dan kode `src/network/protocol.py`, `src/network/listener.py`, `src/transfer/state.py`, `src/file_integrity.py`, `src/storage/store.py`.

## Tujuan

Menyediakan mesin penerima yang menangani OFFER sampai COMPLETE_ACK pada koneksi TCP yang sudah tersedia, memakai protocol framing, state model, file integrity, Storage, dan Temporary File Writer tanpa menduplikasi satu pun dari keempatnya.

## Fakta dependency saat plan dibuat

| Dependency | Status di repo | Yang dipakai Receiver |
|---|---|---|
| `src/network/protocol.py` | tersedia | `recv_message`, `send_message`, `ProtocolError`, `PROTOCOL_VERSION`, `MAX_PAYLOAD` |
| `src/network/listener.py` | tersedia | `on_offer(header, conn)` dipanggil di thread handler; listener tidak menutup `conn` setelah callback |
| `src/transfer/state.py` | tersedia | `file_transition`, `session_transition`, `FileState`, `SessionState`, event |
| `src/file_integrity.py` | tersedia | `sha256_file`, `CHUNK_SIZE` |
| `src/storage/store.py` | tersedia | `get_device_id`, `create_transfer_session`, `add_transfer_files`, `get_transfer_file`, `update_file_state`, `update_session_state`, `update_file_checkpoint`, `get_latest_checkpoint`, `mark_file_completed` |
| `src/transfer/part_file.py` | belum ada, plan 1 masih draf | dipakai lewat dependency injection; default resolve saat runtime |

Catatan hasil pembacaan kode:

- `protocol.validate` sudah memeriksa versi, tipe, UUID, `size`, panjang hash, dan `payload_size`. Receiver tetap memeriksa hex hash, nama file, identitas perangkat, dan duplikasi `file_id`.
- `Storage.update_file_checkpoint` yang terpasang tidak memeriksa state file, padahal `docs/storage-contract.md` 4.2 menyebut validasi state. Receiver memeriksa state sendiri sebelum menerima chunk.
- `Storage.update_file_state(Completed)` tidak memeriksa SHA, jadi finalisasi wajib lewat `mark_file_completed`.
- `listener._handle` memanggil `on_offer(header, conn)` sinkron di thread handler dan tidak menutup socket. Receiver memegang siklus hidup socket setelah callback menerima kendali.

## Batas cakupan

Masuk cakupan:
- Modul baru `src/transfer/receiver.py`.
- Test baru `tests/test_receiver.py`.
- Update `docs/struktur-file.md` untuk dua file baru.

Tidak masuk cakupan:
- Sender Engine, TUI, discovery.
- Resume negotiation, Pause/Resume, Retry, Skip, Cancel Session.
- Perubahan `src/network/protocol.py`, `src/network/listener.py`, `src/main.py`, `src/transfer/state.py`, `src/storage/*`, `docs/PROTOCOL_CONTRACT.md`, `docs/storage-contract.md`.
- `src/transfer/part_file.py` dan `tests/test_part_file.py` (milik plan 1, jangan disentuh).
- `git add`, `git commit`, `git push`.

## API yang direncanakan

```python
class ReceiverError(Exception): ...
class OfferValidationError(ReceiverError): ...   # metadata OFFER ditolak
class ProtocolViolation(ReceiverError): ...      # pesan sah secara framing, tidak sah untuk state

@dataclass(frozen=True)
class OfferFile:
    file_id: str
    name: str
    size: int
    sha256: str

@dataclass(frozen=True)
class Offer:
    transfer_id: str
    sender_device_id: str
    receiver_device_id: str
    files: tuple[OfferFile, ...]

class Receiver:
    def __init__(self, storage, *, device_id=None, base_dir=None,
                 approve=None, on_name_conflict=None, part_writer=None,
                 now_ns=time.time_ns) -> None: ...

    def is_busy(self) -> bool: ...
    def on_offer(self, header, conn) -> None: ...   # callback listener, blocking, memiliki conn
```

Callback dan dependency:

| Nama | Tanda tangan | Default | Perilaku |
|---|---|---|---|
| `approve` | `approve(offer: Offer) -> bool` | selalu menolak | dipanggil setelah validasi metadata, sebelum ACCEPT |
| `on_name_conflict` | `on_name_conflict(file: OfferFile, destination: Path) -> str` | `"rename"` | nilai `"overwrite"`, `"rename"`, `"skip"` |
| `part_writer` | `part_writer(path, size_bytes, file_id) -> writer` | impor `PartFileWriter` dari `src.transfer.part_file` saat dipakai | writer punya `.offset`, `.write_chunk(offset, payload)`, `.close()` |
| `base_dir` | `Path` | `Path.home()/ "Documents" / "DirectP2P"`, override env `DIRECTP2P_RECEIVE_DIR` | direktori dasar penyimpanan |

`part_writer` default memakai kontrak plan 1: `PartFileWriter.open(path, expected_size=size_bytes, storage=storage, file_id=file_id)`. Jika `src/transfer/part_file.py` belum ada, konstruksi gagal dengan pesan jelas. Test selalu menyuntikkan fake writer.

## Aturan alur yang harus dipenuhi

### OFFER

| Langkah | Aturan |
|---|---|
| Klaim sesi | `is_busy` dan `on_offer` memakai satu `threading.Lock`; penawaran kedua saat sesi aktif mendapat `REJECT` reason `BUSY` dari Receiver |
| Identitas | `receiver_device_id` sama dengan device lokal; `sender_device_id` valid dan bukan device lokal |
| File | `file_id` unik; `sha256` 64 hex; `name` lolos sanitasi; `size` integer >= 0 |
| Sanitasi nama | `Path(name).name == name`, bukan `.`/`..`, tanpa `\x00`, tanpa pemisah path |
| Approval | `approve(offer)`; exception di callback dianggap menolak |
| Persistensi | hanya penawaran yang diterima yang dicatat: `TransferRecord` state `AwaitingApproval`, lalu transisi `Accept` ke `Transferring`, lalu `add_transfer_files` dengan `part_path` dan `file_index` |
| Urutan pesan | `ACCEPT` dikirim setelah metadata tersimpan; kegagalan Storage mengirim `REJECT` reason `RECEIVER_ERROR` |
| Penolakan | `REJECT` reason `INVALID_OFFER`, `BUSY`, `REJECTED`, `RECEIVER_ERROR`; tidak mengubah metadata |

### CHUNK

| Kondisi | Tindakan |
|---|---|
| `transfer_id` atau `file_id` tidak cocok | `ProtocolViolation`, tidak menulis, koneksi ditutup |
| File tidak `Transferring` | `ProtocolViolation`, tidak menulis |
| `offset == writer.offset` | `writer.write_chunk(offset, payload)`, lalu `ACK` |
| `offset + payload_size <= writer.offset` | duplikat valid: tanpa tulis, kirim ulang `ACK` dengan offset chunk |
| `offset < writer.offset < offset + payload_size` | overlap, `ProtocolViolation` |
| `offset > writer.offset` | gap, `ProtocolViolation` |
| `payload_size == 0` dan `offset == writer.offset == size` | no-op, kirim `ACK` tanpa memanggil writer |
| `payload_size == 0` selain kondisi di atas | `ProtocolViolation`; writer plan 1 menolak payload kosong |
| `writer.write_chunk` gagal (tulis, fsync, atau checkpoint) | tanpa `ACK`, file dan sesi `Failed` dengan error code |
| `ACK` = `{"type": "ACK", "transfer_id", "file_id", "offset"}` | dikirim hanya setelah `write_chunk` sukses penuh |

### COMPLETE

| Langkah | Aturan |
|---|---|
| Prasyarat | `writer.offset == size_bytes` dan ukuran `.part` sama dengan `size_bytes`; jika belum, `ProtocolViolation` tanpa verifikasi |
| State | `file_transition(Transferring, AllBytesReceived)` -> `Verifying`, lalu `update_file_state(Verifying)` |
| Hash | `writer.close()` lalu `sha256_file(part_path)` streaming |
| Hash tidak cocok | `update_file_state(Failed, error_code="HASH_MISMATCH")`, `update_session_state(Failed)`, tanpa file final, tanpa `COMPLETE_ACK` |
| Hash cocok | resolve nama konflik, `os.replace(part_path, destination)`, `mark_file_completed(...)` |
| Urutan | `COMPLETE_ACK` hanya setelah finalisasi filesystem dan `mark_file_completed` sukses |
| Finalisasi gagal | `Failed` pada file dan sesi, tanpa `COMPLETE_ACK`; file lama tidak tersentuh |
| File berikutnya | file diantrekan berurutan; setelah file terakhir `session_transition(QueueComplete)` -> `Completed` |
| Koneksi putus atau timeout | file dan sesi `Interrupted`, `.part` dipertahankan, socket ditutup |

### Path dan finalisasi

- Direktori sesi: `base_dir / transfer_id`; dibuat dengan `mkdir(parents=True, exist_ok=True)`.
- `.part`: `session_dir / (file_id + ".part")`; `file_id` sudah UUID, jadi aman.
- Nama final: `session_dir / original_name`, dicek `resolve().is_relative_to(session_dir)`, jika gagal `OfferValidationError` saat OFFER.
- Konflik nama: cek `destination.exists()` saat menangani `COMPLETE`, lalu panggil `on_name_conflict`.
- `overwrite` memakai `os.replace` setelah hash cocok, sehingga file lama utuh sampai verifikasi lulus.
- `rename` menambah ` (n)` sebelum suffix sampai nama bebas.
- `skip` menolak seluruh OFFER (lihat keputusan 1).

## Tahapan

### Tahap 1: OFFER, validasi, dan approval

- Kelas `Offer`, `OfferFile`, error hierarchy, lock klaim sesi, `is_busy`.
- Parsing header OFFER ke `Offer` dengan validasi tambahan di atas.
- Sanitasi nama dan resolusi `session_dir`; penolakan traversal.
- Callback `approve`; pengiriman `ACCEPT`/`REJECT`.
- Persistensi sesi dan file lewat Storage API.
- Test: OFFER valid diterima; receiver id salah; sender id sama dengan lokal; hash bukan hex; nama traversal (`..\x`, `/etc/x`, `C:\x`, nama kosong); `file_id` duplikat; approval ditolak; BUSY saat sesi aktif; Storage gagal saat membuat sesi; isi pesan ACCEPT/REJECT.

### Tahap 2: CHUNK, durability, dan ACK

- Loop `recv_message` setelah ACCEPT; transisi file `Pending` -> `Transferring` dengan kondisi `session_active=True`, `source_valid=True`.
- Validasi transfer/file/offset/payload, aturan duplikat, dan payload kosong.
- Panggil writer, lalu `ACK`; tanpa `ACK` saat writer gagal.
- Tangani `ProtocolError`, `socket.timeout`, `OSError` sebagai `Interrupted` dan tutup socket.
- Test: chunk penuh dan chunk terakhir lebih kecil; payload kosong di akhir file dan di tengah file; offset gap dan overlap; duplikat mengirim ACK tanpa memanggil writer; transfer/file id salah; state file bukan `Transferring`; writer gagal sehingga ACK tidak dikirim; koneksi putus saat chunk; framing rusak menutup koneksi.

### Tahap 3: COMPLETE, verifikasi, dan finalisasi

- Prasyarat byte lengkap, transisi `Verifying`, `sha256_file`, perbandingan hash.
- Jalur hash cocok: konflik nama, `os.replace`, `mark_file_completed`, `COMPLETE_ACK`.
- Jalur gagal: hash mismatch, finalisasi `OSError`, `mark_file_completed` gagal; state `Failed`, tanpa `COMPLETE_ACK`.
- Sesi `Completed` setelah file terakhir.
- Test: COMPLETE sebelum semua byte; SHA cocok dan tidak cocok; finalisasi sukses dan gagal; konflik nama overwrite (file lama utuh sampai sukses) dan rename; `mark_file_completed` gagal; traversal ditolak sebelum menulis; `.part` hilang setelah finalisasi.

### Tahap 4: Integrasi listener, dokumentasi, dan verifikasi penuh

- Test integrasi memakai `socket.socketpair()`: server `TcpListener(on_offer=receiver.on_offer)` di thread, client mengirim OFFER, CHUNK, COMPLETE lewat `send_message` dan membaca ACCEPT, ACK, COMPLETE_ACK.
- Buktikan listener tidak menutup socket sebelum Receiver selesai dan `is_busy` mengembalikan `True` selama sesi.
- Integrasi writer nyata hanya jika `src/transfer/part_file.py` sudah ada; jika belum, test integrasi memakai fake writer dan bagian ini dicatat sebagai menunggu plan 1.
- Update `docs/struktur-file.md`.
- Jalankan seluruh test dengan interpreter proyek.
- Laporkan file dan baris perubahan, hasil test, serta bagian yang menunggu dependency.

## File yang disentuh dan konflik dengan plan 1

| File | Aksi | Pemilik | Risiko bentrok |
|---|---|---|---|
| `src/transfer/receiver.py` | baru | plan 2 | tidak ada |
| `tests/test_receiver.py` | baru | plan 2 | tidak ada |
| `docs/struktur-file.md` | tambah 2 baris | bersama | plan 1 juga menambah 2 baris; kerjakan setelah plan 1 selesai atau rebase baris |
| `src/transfer/part_file.py` | jangan disentuh | plan 1 | plan 2 hanya mengimpor |
| `tests/test_part_file.py` | jangan disentuh | plan 1 | tidak ada |
| `src/network/*`, `src/storage/*`, `src/transfer/state.py`, `src/main.py`, `docs/*.md` lain | tidak diubah | pihak lain | tidak ada |

Fake writer untuk test diletakkan di `tests/test_receiver.py`, bukan di `src/`, supaya tidak menyerupai implementasi produksi plan 1.

## Keputusan yang perlu disetujui

1. `skip` pada konflik nama menolak seluruh OFFER, karena protokol tidak punya pesan skip per file dan sender tetap akan mengirim file tersebut.
2. Payload kosong hanya sah sebagai no-op saat `offset == checkpoint == size_bytes`; selain itu `ProtocolViolation`.
3. Duplikat valid berarti chunk seluruhnya di bawah checkpoint (`offset + payload_size <= checkpoint`). Overlap dan gap bukan duplikat.
4. Kegagalan tulis, fsync, atau checkpoint membuat file dan sesi `Failed`, bukan `Interrupted`, karena data tidak dapat diandalkan.
5. Pesan tidak valid dan offset tidak sah menutup koneksi dan membuat file serta sesi `Interrupted`; pesan tidak diterapkan ke disk atau metadata.
6. Penawaran yang ditolak (invalid, user reject, BUSY) tidak dicatat ke Storage; hanya sesi yang di-ACCEPT yang dipersist.
7. `peer_device_name` diisi `peer_device_id` karena OFFER tidak membawa nama perangkat.
8. Direktori dasar default memakai `Path.home()/ "Documents" / "DirectP2P"` dengan override `DIRECTP2P_RECEIVE_DIR`, dan satuan `shortcut` dicatat untuk lokasi Documents di Linux.
9. `main.py` dan `listener.py` tidak diubah; integrasi dibuktikan lewat test, wiring produksi menunggu UI approval.

## Risiko

- `PartFileWriter` dari plan 1 dipakai apa adanya lewat adapter `part_writer` di `Receiver.__init__`. Jika kontrak writer berubah, cukup ubah adapter itu.
- `Storage.update_file_checkpoint` menerima offset mundur tanpa error hanya jika offset sama; duplicate ditangani sebelum writer sehingga writer tidak pernah menerima offset mundur.
- `os.replace` aman di volume yang sama. `.part` dan file final berada di direktori sesi yang sama.
- `fsync` lewat SMB share bisa lambat. Test Receiver memakai writer nyata untuk jalur normal dan writer pengganti hanya untuk injeksi kegagalan; perilaku fsync nyata diuji di `tests/test_part_file.py`.
- File dengan `size_bytes == 0` tidak mengirim chunk; COMPLETE langsung diverifikasi. Test khusus menutup jalur ini.

## Verifikasi akhir

Plan dianggap selesai bila `python -m unittest discover -s tests -v` lulus dengan interpreter proyek, `docs/struktur-file.md` memuat `src/transfer/receiver.py` dan `tests/test_receiver.py`, dan laporan hasil memisahkan implementasi nyata dari bagian yang menunggu plan 1.

## Status implementasi dan peta file

### File yang tersentuh

| File | Baris | Isi | Cek saat trouble |
|---|---|---|---|
| `src/transfer/receiver.py` | 1-615 (baru) | mesin penerima penuh | titik masuk `Receiver.on_offer` baris 158 |
| `src/transfer/receiver.py` | 143-172 | klaim BUSY dan lifecycle socket | dua OFFER bersamaan, socket tidak tertutup |
| `src/transfer/receiver.py` | 174-219 | validasi OFFER, konflik nama, approval, ACCEPT | penawaran ditolak atau tidak dipersist |
| `src/transfer/receiver.py` | 221-315 | parsing OFFER, kebijakan konflik, sesi dan file di Storage | metadata tidak cocok atau Storage error |
| `src/transfer/receiver.py` | 317-417 | loop CHUNK, duplikat, payload kosong, ACK | ACK hilang, offset salah, chunk tidak tertulis |
| `src/transfer/receiver.py` | 419-492 | SHA-256, `os.replace`, rename unik | hash mismatch, finalisasi gagal, file lama rusak |
| `src/transfer/receiver.py` | 494-615 | transisi Failed/Interrupted, pengiriman pesan, close | state tidak berpindah atau pesan tidak terkirim |
| `tests/test_receiver.py` | 1-744 (baru, 30 test) | Offer, Chunk, Complete, Conflict, Integration | regresi perilaku receiver |
| `docs/struktur-file.md` | 43, 58 | entri `receiver.py` dan `test_receiver.py` | struktur file tidak sesuai repo |

Module yang diimpor `receiver.py` dan pemilik perubahannya: `src/network/protocol.py` (framing), `src/network/listener.py` (callback dan `is_busy`), `src/transfer/state.py` (transisi), `src/transfer/part_file.py` (durability `.part`), `src/file_integrity.py` (`sha256_file`), `src/storage/*` (metadata). Receiver tidak mengubah satu pun modul tersebut.

### Hasil verifikasi

- Command: `python -m unittest discover -s tests -v`
- Interpreter: `C:\Users\ASUS\scoop\apps\python\current\python.exe` (Python 3.15.2)
- Hasil: 160 test, 0 failure, 0 error, OK. `tests.test_receiver` 30 test, semuanya lulus.
- Baseline sebelum plan 2: 130 test OK.
- Catatan lingkungan: `psutil` dipasang ke interpreter tersebut agar test discovery dan main ikut berjalan.

### Deviasi dari plan

1. Test integrasi memakai `socket.socketpair()` dengan client di thread dan `TcpListener._handle` di thread test. Plan menyebut listener di thread, tetapi `Storage` membuka SQLite dengan `check_same_thread=True` (`src/storage/store.py:1002`), sehingga `on_offer` dari thread handler akan gagal.
2. `ACK.offset` memakai offset chunk yang diterima, termasuk saat mengirim ulang ACK untuk duplikat. Kontrak protokol hanya menyebut offset sebagai posisi byte.

### Catatan troubleshooting

- **Storage thread-bound**: listener memanggil `on_offer` dari thread handler, sedangkan koneksi SQLite dibuat di thread lain. Wiring produksi akan gagal dengan `sqlite3.ProgrammingError` sampai Storage dibuat thread-safe (`check_same_thread=False` dengan serialisasi, atau koneksi per thread). Ini di luar plan 2 dan belum dikerjakan.
- **`mark_file_completed` gagal setelah `os.replace`**: file final sudah ada di disk, metadata menjadi Failed. Konten aman, metadata perlu rekonsiliasi manual. Urutan ini disengaja agar file final hanya muncul setelah verifikasi.
- **`transfer_id` sudah ada di Storage**: penawaran ditolak dengan `RECEIVER_ERROR` dan sesi lama tidak diubah. Ada test khusus untuk ini.
- **`.part` dipertahankan** saat hash mismatch dan saat koneksi terputus. `.part` hilang hanya setelah `os.replace` sukses.
- **File berukuran 0**: sender tidak mengirim chunk, receiver langsung menunggu `COMPLETE`, lalu memverifikasi hash file kosong.
- **Konflik nama** diputuskan saat OFFER. `skip` menolak seluruh penawaran karena protokol tidak punya pesan skip per file.
- **`peer_device_name`** diisi `sender_device_id` karena OFFER tidak membawa nama perangkat.
- **Payload kosong** hanya sah saat `offset == checkpoint == size`; selain itu `ProtocolViolation`.
- **Gap dan overlap offset** bukan duplikat: koneksi ditutup, file dan sesi `Interrupted`.
