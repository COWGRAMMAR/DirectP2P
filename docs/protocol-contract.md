# Kontrak Protokol

Format wire untuk koneksi TCP DirectP2P. Diimplementasikan di `src/network/protocol.py`.

## Frame

1. Panjang awalan: 4 byte, unsigned integer big-endian, menghitung byte header JSON saja.
2. Header JSON: paling banyak 32 KiB, UTF-8, harus objek.
3. Payload biner: paling banyak 1 MiB, hanya ada untuk `CHUNK`.

`recv_exact` harus digunakan untuk ketiga bagian. Satu `recv()` bukan satu pesan.

## Field umum

Setiap header membawa `protocol_version` sebagai integer `1` dan `type` sebagai string yang dikenal. Field ekstra yang tidak dikenal diabaikan. Versi yang tidak cocok menutup koneksi. Field yang diperlukan tercantum di bawah.

| Tipe | Field yang diperlukan |
|------|-----------------|
| `OFFER` | `transfer_id`, `sender_device_id`, `receiver_device_id`, `files` |
| `ACCEPT` | `transfer_id` |
| `REJECT` | `transfer_id`, `reason` |
| `CHUNK` | `transfer_id`, `file_id`, `offset`, `payload_size` |
| `ACK` | `transfer_id`, `file_id`, `offset` |
| `PAUSE` | `transfer_id` |
| `PAUSE_ACK` | `transfer_id`, `file_id`, `offset` |
| `RESUME` | `sender_device_id`, `receiver_device_id`, `transfer_id`, `file_id`, `receiver_offset`, `expected_sha256` |
| `RESUME_ACCEPT` | `transfer_id`, `file_id`, `offset` |
| `RESUME_REJECT` | `transfer_id`, `file_id`, `reason` |
| `FILE_FAILED` | `transfer_id`, `file_id`, `reason` |
| `SKIP` | `transfer_id`, `file_id` |
| `CANCEL` | `transfer_id` |
| `COMPLETE` | `transfer_id`, `file_id` |
| `COMPLETE_ACK` | `transfer_id`, `file_id` |

`files` adalah daftar non-kosong objek dengan `file_id`, `name`, `size`, dan `sha256`. Hash adalah 64 karakter heksadesimal.

`offset` dan `receiver_offset` adalah integer byte non-negatif. `payload_size` adalah integer byte dari 0 sampai 1 MiB dan harus sama dengan panjang payload.

Alasan `RESUME_REJECT` adalah salah satu dari `SOURCE_MISSING`, `SOURCE_CHANGED`, `SESSION_MISMATCH`.

Alasan `FILE_FAILED` adalah salah satu dari `HASH_MISMATCH`, `SOURCE_INVALID`, `FILE_ERROR`.

## Kompatibilitas versi dan tipe pesan

`protocol_version` tetap `1` ketika tipe pesan ditambah. Spesifikasi menetapkan nilai pada 1: tidak ada negosiasi versi dan tidak ada kompatibilitas mundur. Tipe pesan baru adalah perubahan kontrak wire yang hanya berfungsi antara build yang identik. Peer lama menolak `FILE_FAILED` atau `SKIP` di `validate` dan menutup koneksi.

`RESUME`, `RESUME_ACCEPT`, dan `RESUME_REJECT` juga digunakan untuk pemulihan sesi setelah file gagal, bukan hanya untuk pemulihan lintas restart. `RESUME_TIMEOUT` adalah 20 detik, ditetapkan sekali di `src/network/protocol.py` dan diimpor oleh kedua mesin.

`CANCEL` dikirim oleh penerima saja. Pengirim tidak pernah meluncurkannya; pengirim menerima dan memprosesnya saat menunggu `ACK`, `COMPLETE_ACK`, atau keputusan file.

## Aturan untuk engineer lain

- Validasikan sebelum mengubah state atau menulis ke disk. Pesan yang tidak valid tidak menyentuh apa-apa.
- Field UUID adalah identitas, bukan autentikasi.
- Penerima mengontrol siklus hidup. `OFFER` baru selama sesi aktif mendapat `REJECT` dengan alasan `BUSY`.
- `offset` adalah posisi byte dalam file. Nomor urut chunk tidak digunakan.

## 📊 Silang Pengetahuan Graph

Dokumen ini adalah bagian dari komunitas `send_message` (Komunitas 0) dalam graf pengetahuan Graphify (`graphify-out/graph.json`). Abstraksi inti yang terjangkau dari kontrak ini:

| Node Graf | File | Hubungan |
|------------|------|----------|
| `send_message()` | `src/network/protocol.py` | mendefinisikan framing + validasi |
| `recv_message()` | `src/network/protocol.py` | memparsing framing + validasi |
| `ProtocolError` | `src/network/protocol.py` | error yang diakibatkan oleh kontrak ini |
| `TcpListener` | `src/network/listener.py` | mengonsumsi pesan bingkai pada port 38471 |
| `Receiver` | `src/transfer/receiver.py` | mengonsumsi `OFFER`/`CHUNK` sesuai kontrak ini |
| `Sender` | `src/transfer/sender.py` | menghasilkan `OFFER`/`CHUNK`/`COMPLETE` sesuai kontrak ini |

Lihat `docs/transfer-engine-api.md` untuk referensi API publik lengkap dari `send_message`, `recv_message`, `validate`, dan fungsi protokol terkait.

## Kompatibilitas versi dan tipe pesan

`protocol_version` tetap `1` ketika tipe pesan ditambah. Spesifikasi menetapkan nilai pada 1: tidak ada negosiasi versi dan tidak ada kompatibilitas mundur. Tipe pesan baru adalah perubahan kontrak wire yang hanya berfungsi antara build yang identik. Peer lama menolak `FILE_FAILED` atau `SKIP` di `validate` dan menutup koneksi.

`RESUME`, `RESUME_ACCEPT`, dan `RESUME_REJECT` juga digunakan untuk pemulihan sesi setelah file gagal, bukan hanya untuk pemulihan lintas restart. `RESUME_TIMEOUT` adalah 20 detik, ditetapkan sekali di `src/network/protocol.py` dan diimpor oleh kedua mesin.

`CANCEL` dikirim oleh penerima saja. Pengirim tidak pernah meluncurkannya; pengirim menerima dan memprosesnya sambil menunggu `ACK`, `COMPLETE_ACK`, atau keputusan file.