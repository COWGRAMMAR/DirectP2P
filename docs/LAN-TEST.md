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
| Aplikasi berjalan di dua perangkat | Langkah 1 | Kedua instance aktif dan menerima input | belum dijalankan | belum diverifikasi |
| Discovery menemukan kedua perangkat | Langkah 2 | `devices` menampilkan perangkat lain dengan IP dan port TCP | belum dijalankan | belum diverifikasi |
| Kirim satu file dari A ke B | Langkah 3 | B menerima penawaran satu file | belum dijalankan | belum diverifikasi |
| Accept dan transfer selesai | Langkah 4 | Sesi selesai, file tertulis di direktori terima | belum dijalankan | belum diverifikasi |
| Verifikasi SHA-256 | Langkah 5 | Hash sumber dan hasil identik, sesi tercatat di riwayat | belum dijalankan | belum diverifikasi |
| Beberapa file dalam satu sesi | Langkah 6 | Tiga file diterima dengan isi yang benar | belum dijalankan | belum diverifikasi |
| Reject penawaran | Langkah 7 | Sesi ditolak dan tidak ada file tertulis | belum dijalankan | belum diverifikasi |
| BUSY saat sesi aktif | Langkah 8 | Percobaan kedua ditolak BUSY, sesi pertama selesai | belum dijalankan | belum diverifikasi |

## Limits of this document

A localhost-only test does not count as LAN verification. Discovery broadcast, firewall rules, and cross-device transfer behavior only appear when two physical devices run the steps above. This file records a procedure. It does not claim a pass until the results table is filled from a real run.
