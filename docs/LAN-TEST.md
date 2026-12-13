# LAN Test Procedure

This document is a manual procedure for checking DirectP2P between two physical devices on one LAN. It covers Windows and Linux. It is not evidence that a LAN test passed. Automated tests run on loopback and do not verify real broadcast discovery, firewall behavior, or cross-device transfers.

## Purpose and scope

Run these steps on two machines that share a LAN segment. Each machine runs one DirectP2P instance. The procedure checks discovery, one incoming offer, accept and reject, SHA-256 verification, multiple files in one session, and a BUSY attempt during an active session.

## Ports and firewall

- TCP 38471 carries transfer sessions.
- UDP 38470 carries discovery datagrams.
- Allow inbound TCP 38471 and inbound UDP 38470 on both machines.
- Windows: add an inbound rule for the two ports in Windows Defender Firewall with Advanced Security.
- Linux: open the same ports in the active firewall, for example `sudo ufw allow 38471/tcp` and `sudo ufw allow 38470/udp`.

## Setup on each machine

Activate the project environment before launching.

```sh
conda activate directp2p
python -m src.main
```

Environment overrides:

- `DIRECTP2P_DB` sets the SQLite database path. The default is `data/history.db`.
- `DIRECTP2P_RECEIVE_DIR` sets the receive directory. The default is `Documents/DirectP2P`.

Example launch with overrides:

```powershell
$env:DIRECTP2P_DB="C:\tmp\d2p\history.db"
$env:DIRECTP2P_RECEIVE_DIR="C:\tmp\d2p\received"
python -m src.main
```

The CLI prints `> ` for input. Type `help` to list commands. Type `devices` to list discovered peers and `quit` to shut down.

## Scenario steps

1. Start the application on both devices. Confirm each prints a prompt and stays running.
2. On both devices run `devices`. Confirm each device sees the other device name, IP, and TCP port after the discovery interval.
3. On device A run `send 1 <path-to-file>` to offer one file to device B.
4. On device B confirm the offer appears, then run `accept`. Confirm device A reports the session finished and device B writes the file under the receive directory.
5. Compare the SHA-256 of the source file and the received file with `sha256sum` on Linux or `Get-FileHash -Algorithm SHA256` on Windows. They must match. Run `history` on both devices to confirm the session is listed.
6. Repeat the transfer with three files in one command on device A, for example `send 1 <file1> <file2> <file3>`. Accept on device B and confirm all three files arrive with matching bytes.
7. Start another offer from A to B and run `reject` on B. Confirm A reports a rejected session and no file is written.
8. Start an offer from A to B and leave it pending. From a third device, or a second copy of the app pointed at B, send to B. Confirm the second attempt is rejected with BUSY. Then accept the first offer and confirm it completes.

## Results

Fill the actual result and status during a real run. Leave `belum dijalankan` and `belum diverifikasi` until a run is recorded.

| Skenario | Langkah | Hasil yang diharapkan | Hasil aktual | Status |
|---|---|---|---|---|
| Aplikasi berjalan di dua perangkat | Langkah 1 | Kedua instance aktif dan menerima input | Kedua instance berhasil dijalankan dan menerima input. | berhasil |
| Discovery menemukan kedua perangkat | Langkah 2 | `devices` menampilkan perangkat lain dengan IP dan port TCP | Kedua perangkat saling menemukan dan menampilkan IP. | berhasil |
| Kirim satu file dari A ke B | Langkah 3 | B menerima penawaran satu file | File berhasil diterima secara utuh. | berhasil |
| Accept dan transfer selesai | Langkah 4 | Sesi selesai, file tertulis di direktori terima | Transfer selesai dan file dapat dibuka. | berhasil  |
| Verifikasi SHA-256 | Langkah 5 | Hash sumber dan hasil identik, sesi tercatat di riwayat |  Hash file sumber dan hasil identik. | berhasil  |
| Beberapa file dalam satu sesi | Langkah 6 | Tiga file diterima dengan isi yang benar | Empat file berbeda berhasil dikirim dan diterima. | berhasil |
| Reject penawaran | Langkah 7 | Sesi ditolak dan tidak ada file tertulis | Penerima menolak penawaran dan tidak mendapatkan file.	 | berhasil |
| BUSY saat sesi aktif | Langkah 8 | Percobaan kedua ditolak BUSY, sesi pertama selesai | Belum diuji karena tidak tersedia perangkat ketiga. | belum diverifikasi |

## Limits of this document

A localhost-only test does not count as LAN verification. Discovery broadcast, firewall rules, and cross-device transfer behavior only appear when two physical devices run the steps above. This file records a procedure. It does not claim a pass until the results table is filled from a real run.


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
