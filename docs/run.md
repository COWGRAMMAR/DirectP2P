# Panduan Build dan Menjalankan

Panduan ini mencatat cara menyiapkan, menguji, menjalankan, dan membungkus DirectP2P. Setiap bagian bisa diperluas ketika modul baru masuk. Tuliskan langkah baru di bagian yang sesuai, bukan di bagian yang sudah usang.

Aturan protokol ada di `protocol-contract.md`. Keputusan produk ada di `directp2p-mvp-v4.md`.

## Persyaratan

- Git.
- conda dengan Python 3.15.2, atau Python 3.11 atau lebih baru dari python.org. Minimum Python 3.11 karena Anaconda berhenti membangun paket 3.10 pada channel `defaults` setelah Oktober 2026. Gunakan 3.14.7 jika paket tidak punya wheel untuk 3.15.
- uv. Skrip setup memasangnya secara otomatis.
- Windows untuk membangun berkas `.exe`. Linux atau WSL untuk menjalankan skrip `.sh`.

Aplikasi memakai UDP port 38470 untuk discovery dan TCP port 38471 untuk transfer. Izinkan traffic masuk pada kedua port di firewall sistem. Discovery hanya bekerja bila kedua perangkat berada dalam subnet IPv4 yang sama. Jaringan overlay seperti Tailscale tidak meneruskan broadcast.

## Mengambil kode

```bash
git clone https://github.com/COWGRAMMAR/DirectP2P.git
cd DirectP2P
git switch nisko/dev
```

Pilih cabang sesuai kebutuhan. `nisko/dev` adalah cabang integrasi tim. `main` dipakai setelah rilis.

## Penyiapan dengan conda

Jalankan dari akar repositori pada Windows:

```powershell
.\setup.ps1
```

Skrip ini membuat environment `directp2p` dari `environment.yml`, memasang uv, memasang `requirements.txt`, memeriksa interpreter, dan menulis `.env-active` dengan nilai `conda`.

Perintah manualnya:

```bash
conda env create -f environment.yml
conda activate directp2p
uv pip install -r requirements.txt
```

Nama environment adalah `directp2p`, dicatat dalam `environment.yml`. `uv pip install` menargetkan `CONDA_PREFIX` yang aktif, jadi tidak ada yang masuk ke environment dasar.

## Penyiapan tanpa conda

Buat `.venv` di akar repositori agar environment ikut bersama checkout. Gunakan interpreter yang diinginkan, misalnya `py -3.15 -m venv .venv` pada Windows.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Windows cmd:

```bat
python -m venv .venv
.venv\Scripts\activate.bat
```

Linux, WSL, atau macOS:

```bash
python3 -m venv .venv
. .venv/bin/activate
```

Pasang dependensi dengan uv:

```bash
uv pip install -r requirements.txt
```

Jika uv belum ada, pasang sekali ke dalam environment aktif dengan `python -m pip install uv`, lalu pakai uv untuk segala hal setelahnya. `pip install` hanya sebagai cadangan, bukan default.

`setup.ps1` dan `setup.sh` menulis `.env-active` dengan nilai `venv` jika conda tidak tersedia. `.venv` dan `.env-active` tidak masuk git. Jangan commit keduanya.

## Memeriksa hasil penyiapan

Jalankan dari akar repositori di dalam environment aktif:

```bash
python --version
python -c "import sys, textual, psutil, rich; print(sys.prefix)"
python -m unittest discover -s tests -v
```

Prefix harus menunjukkan `directp2p` atau `.venv`. Path sistem berarti environment belum aktif. Jika prefix menunjukkan path sistem, environment belum aktif, maka hentikan dan perbaiki sebelum menjalankan aplikasi.

## Menjalankan aplikasi

Launcher menjalankan setup secara otomatis sebelum aplikasi. Setelah setup selesai, pesan `Env is ready. Run ./launch.* to start.` muncul.

TUI adalah mode default. Gunakan `--cli` untuk CLI interaktif. `--tui` tetap diterima sebagai alias untuk mode default.

| Platform | Perintah |
|----------|----------|
| Windows PowerShell | `.\launch.ps1` |
| Windows cmd | `launch.bat` |
| Linux, WSL, macOS | `./launch.sh` |

Flag yang didukung:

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

Aplikasi juga bisa dijalankan langsung dari environment aktif:

```bash
python -m src.main          # TUI
python -m src.main --cli    # CLI
```

Proses berhenti ketika pengguna menekan Ctrl+C atau mengetik `quit`.

Variabel lingkungan yang dikenal:

| Variabel | Fungsi | Nilai awal |
|----------|--------|-----------|
| `DIRECTP2P_DEVICE_ID` | UUID perangkat untuk pesan `ANNOUNCE` | UUID baru tiap menjalankan |
| `DIRECTP2P_DEVICE_NAME` | Nama perangkat yang tampil pada peer | `COMPUTERNAME` di Windows, `DirectP2P` di sistem lain |

## Membangun executable Windows

Jalankan dari akar repositori. PowerShell memerlukan awalan `.\`:

```powershell
.\build.bat
```

Skrip memilih environment sendiri. Jika `conda` ada di PATH, skrip memakai `conda run -n directp2p pyinstaller`. Jika tidak, skrip memakai `.venv\Scripts\python.exe -m PyInstaller`. Tidak perlu mengaktifkan environment terlebih dahulu.

Skrip memanggil PyInstaller mode onefile dengan `--paths .` agar paket `src` terbaca. Hasilnya ada di `dist/DirectP2P.exe`. Folder `build/`, `dist/`, dan berkas `*.spec` tidak masuk git.

Bangun ulang setelah mengubah impor atau menambah modul. Simpan hasil build terakhir sebagai artefak rilis bila diperlukan.

## Pengujian dan CI

Jalankan seluruh pengujian dengan:

```bash
python -m unittest discover -s tests -v
```

Workflow di `.github/workflows/tests.yml` menjalankan perintah yang sama pada Ubuntu dan Windows untuk push dan pull request ke `nisko/dev` serta `main`. Workflow memasang uv dan dependensi terlebih dahulu. Tidak ada tahap deploy otomatis.

## Log

Setiap kali aplikasi dimulai, file log dibuat di folder temp sistem dengan nama `directp2p-YYYYMMDD-HHMMSS.log`. Log hanya ditulis ke file, tidak ke layar, agar tidak mengganggu TUI.

| Sistem | Lokasi |
|--------|--------|
| Windows | `%TEMP%` |
| Linux, WSL, Fedora | `/tmp` |

Log mencatat versi Python, platform, mode (`cli` atau `tui`), environment yang dipilih, kegagalan startup, dan alasan shutdown.

## Pemecahan masalah

PowerShell menolak aktivasi skrip: jalankan `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` sekali pada terminal tersebut.

`conda` tidak ditemukan di shell `sh`: gunakan `setup.ps1` pada Windows, atau aktifkan hook conda dari `conda info --base` sebelum menjalankan `setup.sh`.

Prefix menunjukkan path sistem: aktifkan environment `directp2p` atau `.venv` sebelum menjalankan perintah.

Discovery tidak menemukan peer: periksa subnet IPv4 kedua perangkat, aturan firewall untuk UDP 38470 dan TCP 38471, serta pengaturan AP isolation.

Launcher mengeluarkan pesan `Environment marker missing`: jalankan `setup.ps1`, `setup.bat`, atau `setup.sh` sekali untuk membuat `.env-active`, atau hapus `--no-setup` agar setup berjalan otomatis.