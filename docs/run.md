# Panduan Menjalankan DirectP2P

Panduan ini mencatat alur lengkap dari klon kosong sampai aplikasi berjalan, lalu cara membangun executable. Bagian bisa ditambah saat modul baru masuk.

Aturan protokol ada di `protocol-contract.md`. Keputusan produk ada di `directp2p-mvp-v4.md`.

## Persyaratan

- Git.
- Windows: PowerShell 7 (`pwsh`) atau Windows PowerShell. Semua skrip Windows memakai `.ps1`.
- Linux/WSL/macOS: shell POSIX (`sh`). Skrip `.sh` perlu `chmod +x` sebelum dipakai.
- conda dengan Python 3.15.2, atau Python 3.11 atau lebih baru dari python.org. Minimum Python 3.11 karena Anaconda berhenti membangun paket 3.10 pada channel `defaults` setelah Oktober 2026. Gunakan 3.14.7 jika paket tidak punya wheel untuk 3.15.
- uv dipasang otomatis oleh skrip setup.

Aplikasi memakai UDP port 38470 untuk discovery dan TCP port 38471 untuk transfer. Izinkan traffic masuk pada kedua port di firewall sistem. Discovery hanya bekerja bila kedua perangkat berada dalam subnet IPv4 yang sama. Jaringan overlay seperti Tailscale tidak meneruskan broadcast.

## 1. Ambil kode

```bash
git clone https://github.com/COWGRAMMAR/DirectP2P.git
cd DirectP2P
git switch nisko/dev
```

Pilih cabang sesuai kebutuhan. `nisko/dev` adalah cabang integrasi tim. `main` dipakai setelah rilis.

## 2. Siapkan lingkungan

Jalankan setup sekali. Skrip mendeteksi kondisi mesin:

- Jika `conda` tersedia: buat environment `directp2p` dari `environment.yml` (atau diperbarui jika sudah ada), pasang uv di dalamnya, lalu pasang `requirements.txt` dengan uv.
- Jika `conda` tidak ada: buat `.venv` di akar repositori dengan Python sistem, pasang uv di dalamnya, lalu pasang `requirements.txt` dengan uv.

Selesai setup, pesan ini muncul:

```
Env is ready. Run ./launch.ps1 to start.
```

Windows PowerShell:

```powershell
.\setup.ps1
```

Linux, WSL, atau macOS:

```bash
chmod +x setup.sh
./setup.sh
```

Gunakan `./setup.sh`, bukan `. setup.sh`. Perintah `.` menyource skrip ke shell aktif; pada fish, sintaks POSIX `if ...; then` akan error.

`setup` bisa dijalankan ulang dengan aman. `.venv` dan `.env-active` tidak masuk git. Jangan commit keduanya.

## 3. Periksa hasil penyiapan

Dari akar repositori, di environment aktif:

```bash
python --version
python -c "import sys, textual, psutil, rich; print(sys.prefix)"
python -m unittest discover -s tests -v
```

Prefix harus menunjukkan `directp2p` atau `.venv`. Path sistem berarti environment belum aktif.

## 4. Jalankan aplikasi

TUI adalah mode default. Gunakan `--cli` untuk CLI interaktif. `--tui` tetap diterima sebagai alias untuk mode default.

Windows PowerShell:

```powershell
.\launch.ps1
```

Linux, WSL, atau macOS:

```bash
chmod +x launch.sh
./launch.sh
```

Launcher menjalankan setup otomatis sebelum aplikasi, lalu membaca `.env-active` untuk memilih interpreter. Untuk conda, launcher mengaktifkan `directp2p`, memastikan env aktif lewat `conda env list`, lalu menjalankan `python -m src.main` langsung. `conda run` tidak dipakai untuk meluncurkan aplikasi karena mengganggu TUI. Flag:

| Flag | Fungsi |
|------|--------|
| `--help` | Tampilkan bantuan lalu keluar |
| `--cli` | Jalankan CLI, bukan TUI |
| `--tui` | Alias untuk TUI default |
| `--no-setup` | Lewati setup, langsung jalankan aplikasi |

Contoh:

```powershell
.\launch.ps1 --help
.\launch.ps1 --cli
.\launch.ps1 --cli --no-setup
```
```bash
./launch.sh --cli
./launch.sh --cli --no-setup
```

Aplikasi juga bisa dijalankan langsung:

```bash
python -m src.main          # TUI
python -m src.main --cli    # CLI
```

Proses berhenti dengan Ctrl+C atau perintah `quit`.

Layar pertama TUI menampilkan daftar perangkat. Tekan `Enter` untuk masuk ke perangkat terpilih, lalu gunakan bar perintah di bawah untuk perintah seperti `send`, `dest`, `pause`, `resume`, dan `history`.

Variabel lingkungan:

| Variabel | Fungsi | Nilai awal |
|----------|--------|-----------|
| `DIRECTP2P_DEVICE_ID` | UUID perangkat untuk pesan `ANNOUNCE` | UUID baru tiap menjalankan |
| `DIRECTP2P_DEVICE_NAME` | Nama perangkat yang tampil pada peer | `COMPUTERNAME` di Windows, `DirectP2P` di sistem lain |
| `DIRECTP2P_DB` | Lokasi database SQLite | `data/history.db` |
| `DIRECTP2P_RECEIVE_DIR` | Folder terima | `~/Downloads/DirectP2P` |
| `DIRECTP2P_ALLOWED_DIRS` | Folder pengirim yang diizinkan, dipisah `;` di Windows | tidak ada |

## 5. Bangun executable Windows

Dari environment aktif:

```powershell
.\build.ps1
```

Skrip memilih environment sendiri: `conda run -n directp2p pyinstaller` jika conda tersedia, jika tidak `.venv\Scripts\python.exe -m PyInstaller`. Tidak perlu aktivasi manual.

Skrip memanggil PyInstaller mode onefile dengan `--paths .` agar paket `src` terbaca. Hasil: `dist/DirectP2P.exe`. Folder `build/`, `dist/`, dan `*.spec` tidak masuk git.

Bangun ulang setelah mengubah import atau menambah modul. Simpan hasil build terakhir sebagai artefak rilis bila diperlukan.

## 6. Log

Setiap start membuat file `directp2p-YYYYMMDD-HHMMSS.log` di folder temp sistem. Log hanya ke file, tidak ke layar, agar tidak mengganggu TUI.

| Sistem | Lokasi |
|--------|--------|
| Windows | `%TEMP%` |
| Linux, WSL, Fedora | `/tmp` |

Log mencatat versi Python, platform, mode (`cli` atau `tui`), environment yang dipilih, kegagalan startup, dan alasan shutdown.

## 7. Pengujian dan CI

```bash
python -m unittest discover -s tests -v
```

Workflow di `.github/workflows/tests.yml` menjalankan perintah yang sama pada Ubuntu dan Windows untuk push dan pull request ke `nisko/dev` serta `main`. Tidak ada tahap deploy otomatis.

## Pemecahan masalah

PowerShell menolak aktivasi skrip: jalankan `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` sekali pada terminal tersebut.

`conda` tidak ditemukan di shell `sh`: gunakan `setup.ps1` pada Windows, atau aktifkan hook conda dari `conda info --base` sebelum menjalankan `setup.sh`.

Prefix menunjukkan path sistem: aktifkan environment `directp2p` atau `.venv` sebelum menjalankan perintah.

Discovery tidak menemukan peer: periksa subnet IPv4 kedua perangkat, aturan firewall untuk UDP 38470 dan TCP 38471, serta pengaturan AP isolation.

### Port 38471 sudah dipakai

Ketika peer klien terputus, proses DirectP2P lokal bisa tetap hidup. Listener TCP 38471 masih terbuka, sehingga peluncuran berikutnya menampilkan `port 38471 unavailable`. Klien yang terputus tidak memegang port di mesin Anda; yang memegang port adalah proses lokal yang belum berhenti.

Cari proses pemilik port, pastikan proses itu DirectP2P, lalu hentikan.

Windows PowerShell:

```powershell
Get-NetTCPConnection -LocalPort 38471 -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess
Get-Process -Id <PID> | Select-Object Id,ProcessName,Path,StartTime
Stop-Process -Id <PID> -Force
```

Cara alternatif memakai `netstat`:

```cmd
netstat -ano | findstr :38471
taskkill /PID <PID> /F
```

Linux, WSL, dan Fedora:

```bash
ss -lntp | grep ':38471'
lsof -iTCP:38471 -sTCP:LISTEN -P -n
kill -TERM <PID>
```

Jika proses tidak merespons `TERM`:

```bash
kill -KILL <PID>
```

Untuk port discovery UDP 38470, periksa dengan:

```bash
ss -lnup | grep ':38470'
```

```powershell
Get-NetUDPEndpoint -LocalPort 38470 | Select-Object LocalAddress,LocalPort,OwningProcess
```

Hentikan proses hanya setelah `ProcessName`, `Path`, atau baris perintah menunjukkan `DirectP2P.exe` atau `python -m src.main`. Aplikasi lain yang memakai port harus ditutup lewat cara aplikasi itu sendiri.

Cara terbaik tetap menghentikan aplikasi dengan Ctrl+C atau perintah `quit`, supaya listener dilepas sebelum proses keluar.

Launcher mengeluarkan pesan `Environment marker missing`: jalankan `setup.ps1` atau `setup.sh` sekali, atau hapus `--no-setup` agar setup berjalan otomatis.

Executable Windows gagal dibangun: pastikan `.\setup.ps1` sudah dijalankan sehingga conda env atau `.venv` memiliki PyInstaller.
