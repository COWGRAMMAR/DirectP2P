# Prosedur Uji LAN

Dokumen ini adalah prosedur manual untuk memeriksa DirectP2P antara dua perangkat fisik di satu LAN. Dokumen mencakup Windows dan Linux. Dokumen bukan bukti bahwa uji LAN telah lulus. Uji otomatis berjalan di loopback dan tidak memverifikasi discovery broadcast, perilaku firewall, atau transfer antardiri.

## Tujuan dan cakupan

Jalankan langkah berikut pada dua perangkat yang berbagi segmen LAN. Setiap mesin menjalankan satu instance DirectP2P. Prosedur memeriksa discovery, satu offer masuk, terima dan tolak, verifikasi SHA-256, beberapa file dalam satu sesi, dan percobaan BUSY selama sesi aktif.

## Port dan firewall

- TCP 38471 membawa sesi transfer.
- UDP 38470 membawa datagram discovery.
- Izinkan traffic masuk TCP 38471 dan UDP 38470 pada kedua mesin.
- Windows: tambahkan aturan masuk untuk kedua port di Windows Defender Firewall with Advanced Security.
- Linux: buka port yang sama di firewall yang aktif, misalnya `sudo ufw allow 38471/tcp` dan `sudo ufw allow 38470/udp`.

## Pengaturan pada setiap mesin

Aktifkan environment proyek sebelum meluncurkan.

```sh
conda activate directp2p
python -m src.main
```

Overrides environment:

- `DIRECTP2P_DB` menetukan path basis data SQLite. Nilai default adalah `data/history.db`.
- `DIRECTP2P_RECEIVE_DIR` menetukan direktori terima. Nilai default adalah `Downloads/DirectP2P`.
- Folder tujuan juga bisa diganti saat aplikasi berjalan dengan perintah `dest <path>` atau `dest --pick`.
- `DIRECTP2P_ALLOWED_DIRS` membatasi direktori sumber yang boleh dikirim, dipisah `os.pathsep` (`;` di Windows, `:` di Linux). Kosong berarti tanpa batas.

Contoh peluncuran dengan override:

```powershell
$env:DIRECTP2P_DB="C:\tmp\d2p\history.db"
$env:DIRECTP2P_RECEIVE_DIR="C:\tmp\d2p\received"
python -m src.main
```

CLI mencetak `> ` untuk masukan. Ketik `help` untuk mencantumkan perintah. Ketik `devices` untuk mencantumkan peer yang ditemukan. Ketik `quit` untuk matikan.

## Langkah skenario

1. Mulai aplikasi pada kedua perangkat. Konfirmasi masing-masing mencetak prompt dan tetap berjalan.
2. Pada kedua perangkat jalankan `devices`. Konfirmasi masing-masing perangkat melihat nama perangkat lain, IP, dan port TCP setelah interval discovery.
3. Pada perangkat A jalankan `send 1 <path-to-file>` untuk menawarkan satu file ke perangkat B.
4. Pada perangkat B konfirmasi offer muncul, lalu jalankan `accept`. Konfirmasi perangkat A melaporkan sesi selesai dan perangkat B menulis file di direktori terima.
5. Bandingkan SHA-256 berkas sumber dan berkas terima dengan `sha256sum` pada Linux atau `Get-FileHash -Algorithm SHA256` pada Windows. Harus cocok. Jalankan `history` pada kedua perangkat untuk mengonfirmasi sesi tercantum.
6. Ulangi transfer dengan tiga file dalam satu perintah pada perangkat A, misalnya `send 1 <file1> <file2> <file3>`. Terima pada perangkat B dan konfirmasi ketiga file tiba dengan byte yang cocok.
7. Mulai offer lain dari A ke B dan jalankan `reject` pada B. Konfirmasi A melaporkan sesi ditolak dan tidak ada file yang tertulis.
8. Mulai offer dari A ke B dan biarkan pending. Dari perangkat ketiga, atau salinan kedua aplikasi yang diarahkan ke B, kirim ke B. Konfirmasi percobaan kedua ditolak dengan BUSY. Lalu terima offer pertama dan konfirmasi selesai.
9. Pause manual: mulai transfer file besar dari A ke B, lalu di B jalankan `pause` saat progress berjalan. Konfirmasi status menjadi `Paused` di kedua sisi. Di B jalankan `resume <transfer-id>`, lalu konfirmasi transfer selesai dan SHA-256 cocok.
10. BUSY tanpa perangkat ketiga: saat offer dari A masih pending di B, jalankan `python scripts/busy_sender.py --host <ip-B>`. Script mengirim offer kedua dan harus mencetak `BUSY test passed`. Script memakai discovery unicast untuk mendapat `device_id` B.

## Hasil

Isi hasil aktual dan status selama uji nyata. Biarkan `belum dijalankan` dan `belum diverifikasi` hingga uji direkam.

| Skenario | Langkah | Hasil yang diharapkan | Hasil aktual | Status |
|---|---|---|---|---|
| Aplikasi berjalan di dua perangkat | Langkah 1 | Kedua instance aktif dan menerima input | Kedua instance berhasil dijalankan dan menerima input. | berhasil |
| Discovery menemukan kedua perangkat | Langkah 2 | `devices` menampilkan perangkat lain dengan IP dan port TCP | Kedua perangkat saling menemukan dan menampilkan IP. | berhasil |
| Kirim satu file dari A ke B | Langkah 3 | B menerima penawaran satu file | File berhasil diterima secara utuh. | berhasil |
| Accept dan transfer selesai | Langkah 4 | Sesi selesai, file tertulis di direktori terima | Transfer selesai dan file dapat dibuka. | berhasil |
| Verifikasi SHA-256 | Langkah 5 | Hash sumber dan hasil identik, sesi tercatat di riwayat | Hash file sumber dan hasil identik. | berhasil |
| Beberapa file dalam satu sesi | Langkah 6 | Tiga file diterima dengan isi yang benar | Empat file berbeda berhasil dikirim dan diterima. | berhasil |
| Tolak penawaran | Langkah 7 | Sesi ditolak dan tidak ada file tertulis | Penerima menolak penawaran dan tidak mendapatkan file. | berhasil |
| BUSY saat sesi aktif | Langkah 8 | Percobaan kedua ditolak BUSY, sesi pertama selesai | Belum diuji karena tidak tersedia perangkat ketiga. | belum diverifikasi |
| Pause manual lalu resume | Langkah 9 | Status `Paused`, lalu selesai dengan SHA-256 cocok | Belum dijalankan di LAN. | belum diverifikasi |
| BUSY lewat script pengirim kedua | Langkah 10 | Script mencetak `BUSY test passed` | Belum dijalankan di LAN. | belum diverifikasi |

## Batasan dokumen ini

Uji hanya localhost tidak dihitung sebagai uji LAN. Discovery broadcast, aturan firewall, dan perilaku transfer antardiri hanya muncul ketika dua perangkat fisik menjalankan langkah di atas. Berkas ini mencatat prosedur. Berkas tidak mengklaim lulus hingga hasil tabel diisi dari uji nyata.


hasil log dari kedua device selama menjalankan sistem

device a
(.venv) PS D:\File_VScode_Biru\DirectP2P> python -m src.main
> [event] peers: 0 device(s)

> [event] peers: 1 device(s)
> devices
1. HP 192.(sensor tapi bener kok):38471 online=True
> help
commands: devices | send <peer-index> <path> [path...] | accept | reject | pending | status | history [n] | help | quit
> send 1 "E:\Downloads\Evaluasi Kinerja Marketing Tinta 2026.docx"
file paths must be existing files
> send 1 "D:\downloads\ENGINEERING_TODO.md"
sending 1 file(s) to HP
> [event] finished outgoing transfer=20a38a0a-7dbc-471f-b221-0b7ef2a662e2 error=-
[event] transfer 20a38a0a-7dbc-471f-b221-0b7ef2a662e2 state=Completed

> Get-FileHash -Algorithm SHA256 "D:\downloads\ENGINEERING_TODO.md"
unknown command: Get-FileHash
> [event] offer from 6c7af00c-a642-4977-8a5c-78b81d4f8662 transfer=99d43f59-0cb8-4717-931e-1e5f80af893b files=1

> accept
accepted
> [event] finished incoming transfer=99d43f59-0cb8-4717-931e-1e5f80af893b error=-
[event] offer from 6c7af00c-a642-4977-8a5c-78b81d4f8662 transfer=ce8f4969-8a57-4c5a-870b-d2af87cda229 files=4

> reject
rejected
> [event] finished incoming transfer=ce8f4969-8a57-4c5a-870b-d2af87cda229 error=-
[event] offer from 6c7af00c-a642-4977-8a5c-78b81d4f8662 transfer=a7582456-205a-470a-ad1b-7a52a443aeb6 files=4

> accept
accepted
> [event] transfer a7582456-205a-470a-ad1b-7a52a443aeb6 state=Transferring
[event] finished incoming transfer=a7582456-205a-470a-ad1b-7a52a443aeb6 error=-

device b
(.venv) PS E:\Vscode_Biru\DirectP2P> python -m src.main
> [event] peers: 1 device(s)

> device
unknown command: device
> devices
1. ASUS 192.(sensor tapi bener kok):38471 online=True
> [event] peers: 1 device(s)
[event] peers: 1 device(s)
[event] peers: 1 device(s)

> [event] offer from e1894611-bad5-46d8-a34f-57af923ba2b7 transfer=20a38a0a-7dbc-471f-b221-0b7ef2a662e2 files=1

> accept
accepted
> [event] finished incoming transfer=20a38a0a-7dbc-471f-b221-0b7ef2a662e2 error=-

> send 1 "E:\Downloads\Evaluasi Kinerja Marketing Tinta 2026.docx"
sending 1 file(s) to ASUS
> [event] finished outgoing transfer=99d43f59-0cb8-4717-931e-1e5f80af893b error=-
[event] transfer 99d43f59-0cb8-4717-931e-1e5f80af893b state=Completed

> send 2 "E:\Downloads\Gemini_Generated_Image_w0k86ew0k86ew0k8.jpeg" "E:\Downloads\Gemini_Generated_Image_l5g83al5g83al5g8.jpeg" "E:\Downloads\image_2026-12-08_174227053.png" "E:\Downloads\crosshair.png"
no peer at index 2
> send 1 "E:\Downloads\Gemini_Generated_Image_w0k86ew0k86ew0k8.jpeg" "E:\Downloads\Gemini_Generated_Image_l5g83al5g83al5g8.jpeg" "E:\Downloads\image_2026-12-08_174227053.png" "E:\Downloads\crosshair.png"
sending 4 file(s) to ASUS
> [event] finished outgoing transfer=ce8f4969-8a57-4c5a-870b-d2af87cda229 error=OfferRejected: REJECTED

> send 1 "E:\Downloads\Gemini_Generated_Image_w0k86ew0k86ew0k8.jpeg" "E:\Downloads\Gemini_Generated_Image_l5g83al5g83al5g8.jpeg" "E:\Downloads\image_2026-12-08_174227053.png" "E:\Downloads\crosshair.png"
sending 4 file(s) to ASUS
> [event] finished outgoing transfer=a7582456-205a-470a-ad1b-7a52a443aeb6 error=-
[event] transfer a7582456-205a-470a-ad1b-7a52a443aeb6 state=Completed