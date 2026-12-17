# Ringkasan DirectP2P dan Pembagian Kerja

Dokumen ini menjelaskan apa itu P2P, cara DirectP2P bekerja, dan bagian mana yang dikerjakan Engineer 3. Ditulis untuk dibaca ulang saat menyiapkan demo dan laporan.

## Apa itu P2P

P2P singkatan dari peer-to-peer. Setiap komputer (peer) bisa menjadi pengirim sekaligus penerima. Tidak ada server pusat yang menyimpan file.

Bandingkan dengan client-server: pada client-server, satu komputer menjadi server yang melayani banyak client. Pada P2P, dua komputer berbicara langsung.

DirectP2P memakai model P2P. Walaupun begitu, di dalamnya tetap ada peran client-server: saat mengirim, peer menjadi TCP client yang menyambung; saat menerima, peer menjadi TCP server yang mendengarkan. Peran ini berganti tergantung arah transfer.

## Lapisan DirectP2P

```
+--------------------------------------------------+
|  CLI / TUI        tampilan dan kontrol           |
+--------------------------------------------------+
|  Application      perekat, API ke tampilan       |
+--------------------------------------------------+
|  Transfer Engine  potong file, kirim, verifikasi |
+--------------------------------------------------+
|  Network          UDP discovery, TCP transfer    |
+--------------------------------------------------+
|  Storage          SQLite, .part, checkpoint      |
+--------------------------------------------------+
```

## Bagaimana satu transfer berjalan

1. Kedua laptop menjalankan aplikasi di LAN yang sama.
2. Discovery mengirim pesan UDP `DISCOVER` ke broadcast (port 38470).
3. Peer lain membalas `ANNOUNCE` berisi nama perangkat, IP, dan port TCP.
4. Pengirim memilih peer lalu menjalankan `send`.
5. Pengirim membuka koneksi TCP ke port 38471 dan mengirim `OFFER` berisi nama file, ukuran, dan SHA-256.
6. Penerima menyetujui (`ACCEPT`) atau menolak (`REJECT`).
7. File dikirim per potongan (chunk) maksimal 1 MiB.
8. Setiap chunk ditulis ke file `.part`, lalu checkpoint offset disimpan ke SQLite.
9. Setelah semua byte terkirim, penerima memeriksa SHA-256. Jika cocok, file `.part` diganti nama menjadi file final.
10. Riwayat transfer tersimpan di database.

## Apa yang dikirim lewat jaringan

| Lapisan | Protokol | Port | Isi |
| --- | --- | --- | --- |
| Discovery | UDP | 38470 | JSON kecil: DISCOVER dan ANNOUNCE |
| Transfer | TCP | 38471 | OFFER, potongan file, ACK, COMPLETE |

Database SQLite tidak ikut dikirim. Database hanya catatan lokal di tiap laptop.

## Pembagian peran tim

| Peran | Tanggung jawab |
| --- | --- |
| Engineer 1 | Networking, protokol, packaging dan launcher |
| Engineer 2 | Transfer engine, state machine, SHA-256, timeout, resume |
| Engineer 3 | Storage dan file management, ditambah CLI dan TUI |
| UI/UX | Rancangan alur dan tampilan |

## Bagian Engineer 3

Engineer 3 menyediakan tempat menyimpan dan cara memakai, lalu menyambungkan keduanya ke mesin transfer.

| Komponen | Fungsi | Lokasi |
| --- | --- | --- |
| Database SQLite | catat sesi, file, offset, riwayat | `src/storage/` |
| File `.part` dan checkpoint | tulis sementara dan pulihkan posisi | `src/transfer/part_file.py` |
| Validasi path dan sanitasi nama | cegah akses ke luar folder tujuan | `src/transfer/receiver.py` |
| Konflik nama file | pilihan overwrite, rename, skip | `src/app.py`, `src/cli.py` |
| Allowlist folder pengirim | batasi folder yang boleh dikirim | `src/app.py`, `src/main.py` |
| Application | perekat mesin transfer ke database dan UI | `src/app.py` |
| CLI | kontrol lewat teks | `src/cli.py`, `src/picker.py` |
| TUI | kontrol lewat layar terminal | `src/tui/app.py` |

Tabel database yang dipakai: `app_metadata` (device_id), `transfers` (satu baris per sesi), dan `transfer_files` (satu baris per file, termasuk checkpoint `offset_bytes`).

## Perbedaan CLI dan TUI

CLI memakai teks per baris. Cocok untuk uji cepat dan screenshot. Perintahnya antara lain `devices`, `dest`, `send`, `accept`, `reject`, `conflict`, `cancel`, `pause`, `resume`, `history`, `status`, `quit`.

CLI adalah mode default. TUI hanya aktif jika flag `--tui` diberikan.

Pause manual dipicu dari sisi penerima. Setelah `pause`, penerima mengirim `PAUSE` di batas chunk, pengirim membalas `PAUSE_ACK`, sesi masuk status `Paused`. Perintah `resume <transfer-id>` di sisi penerima melanjutkan sesi yang sedang dijeda. Pause protokol adalah mekanisme internal yang sama, tetapi dipicu otomatis oleh penerima, bukan oleh user.

TUI memakai layar penuh. Saat dibuka, layar pertama menampilkan daftar perangkat yang terhubung dan folder tujuan aktif. Pilih perangkat lalu tekan `Enter` untuk masuk tampilan utama. Tampilan utama berisi status, progress, log, tombol yang bisa diklik, dan bar perintah di bawah untuk mengetik perintah seperti di CLI. Tombol `Folder` atau perintah `dest --pick` membuka pemilih folder tujuan. Pindah kembali ke daftar perangkat dengan `Esc`. Di layar daftar, tombol `r` menyegarkan dan `q` keluar. Di tampilan utama, tombol `s` kirim, `y` terima, `n` tolak, `p` jeda, `x` batal, `t` retry, `k` skip, `h` riwayat, `q` keluar.

## Cara menjalankan

```
cd D:\TUGAS_PROJECT\JARKOM\DirectP2P
python -m src.main          # CLI (default)
python -m src.main --tui    # TUI
python -m unittest discover -s tests
```

File masuk disimpan ke `~/Downloads/DirectP2P/<tanggal_jam>/`. Di dalam folder itu ada file `<transfer-id>.txt` berisi metadata transfer. Folder tujuan bisa diganti saat runtime dengan perintah `dest <path>` atau `dest --pick`.

Variabel lingkungan yang relevan:

- `DIRECTP2P_DB`: lokasi database, default `data/history.db`.
- `DIRECTP2P_RECEIVE_DIR`: folder terima, default `Downloads/DirectP2P`.
- `DIRECTP2P_ALLOWED_DIRS`: folder yang boleh dikirim, dipisah `;` di Windows.

## Uji di LAN

Uji akhir memakai dua laptop dengan kabel Ethernet pada satu subnet. Izinkan UDP 38470 dan TCP 38471 di firewall kedua laptop. Prosedur lengkap dan catatan hasil ada di `docs/lan-test.md`.

## Dokumen terkait

- `README.md`: gambaran umum dan cara mulai.
- `docs/directp2p-mvp-v4.md`: spesifikasi MVP.
- `docs/protocol-contract.md`: kontrak pesan dan framing.
- `docs/storage-contract.md`: rancangan storage.
- `docs/transfer-engine-guide.md`: panduan mesin transfer.
- `docs/lan-test.md`: prosedur dan hasil uji LAN.
