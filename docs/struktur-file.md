# Struktur File

Sumber kebenaran struktur repo. Perbarui file ini pada perubahan yang sama saat menambah, menghapus, atau memindahkan file.

## Root

```text
AGENTS.md
README.md
commit-message.txt
environment.yml
requirements.txt
build.bat
setup.ps1 / setup.bat / setup.sh
launch.ps1 / launch.bat / launch.sh
.agents/skills/        skill proyek
docs/                  dokumen desain dan setup
issues/                catatan issue
plans/                 rencana implementasi
tests/                 unittest
```

## src/

```text
src/
|-- __init__.py
|-- app.py             Application Layer: lifecycle, klaim sesi, event, incoming/outgoing
|-- cli.py             CLI teks sementara lewat Application API
|-- file_integrity.py  SHA-256 streaming, source fingerprint/validation, chunk reader
|-- main.py            bootstrap Application dan CLI
|-- network/
|   |-- __init__.py
|   |-- protocol.py    framing TCP: length prefix + JSON header + payload
|   |-- listener.py    TCP listener port 38471
|   `-- discovery.py   UDP discovery port 38470
|-- picker.py          dialog Tkinter untuk memilih file dan folder
|-- storage/
|   |-- __init__.py    export publik storage
|   |-- errors.py      exception hierarchy storage
|   |-- models.py      dataclass record storage
|   `-- store.py       schema SQLite, pragma, transaksi, Storage API
|-- transfer/
|   |-- __init__.py
|   |-- folder_scan.py  scan folder rekursif: file reguler, direktori kosong, validasi path
|   |-- part_file.py   penulis .part: durability chunk dan recovery checkpoint
|   |-- receiver.py    mesin penerima: OFFER, CHUNK/ACK, verifikasi, finalisasi
|   |-- sender.py      mesin pengirim: OFFER/ACCEPT, CHUNK Stop-and-Wait, COMPLETE
|   `-- state.py       model lifecycle sesi/file, transisi dan guard (pure)
`-- tui/
    |-- __init__.py
    `-- app.py         layar Textual: device list, main, send, offer, history
```

## tests/

```text
tests/
|-- __init__.py
|-- test_app.py
|-- test_application_integration.py
|-- test_discovery.py
|-- test_file_integrity.py
|-- test_folder_scan.py
|-- test_listener.py
|-- test_main.py
|-- test_part_file.py
|-- test_protocol.py
|-- test_receiver.py
|-- test_sender.py
|-- test_state.py
|-- test_storage.py
`-- test_tui.py
```

## Aturan penempatan file transfer

- File di dalam `src/transfer/` yang menjadi dependency modul lain di luar `transfer`, atau membuka sistem internal transfer ke luar, diletakkan langsung di `src/`.
- File internal transfer yang tidak dipakai modul lain tetap di `src/transfer/`.
- `src/network/protocol.py` adalah pemilik framing TCP. `src/transfer/` mengimpor dari sana, bukan menyalin.
