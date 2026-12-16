<div align="center">

# DirectP2P

**DirectP2P**. Aplikasi transfer file peer-to-peer berbasis TCP socket melalui jaringan Local Area Network (LAN)

[![status-active](https://img.shields.io/badge/status-active-brightgreen?style=for-the-badge)](https://github.com/COWGRAMMAR/DirectP2P)
[![Python-3.15](https://img.shields.io/badge/Python-3.15-294172?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![UDP+TCP](https://img.shields.io/badge/UDP+TCP-39ff14?style=for-the-badge)](https://github.com/COWGRAMMAR/DirectP2P)
[![x86_64](https://img.shields.io/badge/arch-x86_64-informational?style=for-the-badge)](https://github.com/COWGRAMMAR/DirectP2P)
[![license-MIT](https://img.shields.io/badge/license-MIT-green?style=for-the-badge)](LICENSE)
[![made%20in-Indonesia](https://img.shields.io/badge/made%20in-Indonesia-red?style=for-the-badge)](https://github.com/COWGRAMMAR/DirectP2P)

[![build-exe](https://img.shields.io/badge/build-exe-blue?style=flat-square)](docs/build.md)
[![PRs-welcome](https://img.shields.io/badge/PRs-welcome-brightgreen?style=flat-square)](CONTRIBUTING.md)

</div>

---

## 🔭 Gambaran Umum

DirectP2P adalah aplikasi transfer file peer-to-peer melalui jaringan LAN yang dibangun dengan socket Python. Perangkat menemukan satu sama lain melalui UDP broadcast dan mentransfer file langsung melalui TCP socket. Tidak ada cloud storage, tidak ada server perantara, tidak ada framework REST.

| Layer | Teknologi | Port | Tujuan |
|-------|-----------|------|--------|
| Discovery | UDP broadcast/unicast | 38470 | Temukan perangkat di LAN |
| Transfer | TCP socket | 38471 | Kirim dan terima file |
| Framing | Panjang awalan + header JSON + payload | - | Framing pesan melalui stream TCP |
| TUI | Textual + Rich | - | Antarmuka pengguna terminal |
| Metadata | SQLite | - | Riwayat transfer dan checkpoint resume |
| Integritas | SHA-256 | - | Validasi sumber dan file terima |

## ✨ Fitur

| Fitur | Deskripsi |
|-------|-----------|
| 🔍 Penemuan perangkat | UDP broadcast menemukan perangkat DirectP2P di subnet LAN; balasan unicast `ANNOUNCE` |
| 📦 Transfer file TCP | Framing panjang-awalan dengan header JSON dan payload biner, maksimal 1 MiB per chunk |
| ⏸️ Pause / Resume | Siklus transfer lifecycle dengan checkpoint resume, termasuk setelah restart aplikasi |
| 🔒 Validasi integritas | SHA-256 hash sumber dan file terima; ketidakcocokan gagalkan transfer |
| 🛡️ Keamanan jalur | Pengirim dibatasi pada direktori yang diizinkan; penerima memvalidasi jalur tujuan |
| 🧠 State machine | Status file dan sesi (`Pending`, `Transferring`, `Paused`, `Interrupted`, `Completed`, `Failed`, `Skipped`, `Cancelled`) |
| ⏱️ Penanganan timeout | Timeout bernama 20 detik per operasi; tidak ada retry otomatis atau backoff |
| 📁 Folder terima rapi | File masuk ke `~/Downloads/DirectP2P/<tanggal_jam>/` dengan file `<transfer-id>.txt` sebagai metadata |
| 🎯 Pilih folder tujuan | Folder tujuan bisa diganti lewat perintah `dest`, tombol `Folder`, atau pemilih folder |

## 📥 Unduhan

Berkas executable Windows belum diterbitkan sebagai aset rilis. Bangun sendiri dengan `.\build.bat` dari akar repositori, atau gunakan aplikasi langsung dari sumber dengan `python -m src.main`.

## 🚀 Mulai Cepat

Klon repositori dan siapkan lingkungan:

```bash
git clone https://github.com/COWGRAMMAR/DirectP2P.git
cd DirectP2P
git switch nisko/dev
```

Dengan **conda** (direkomendasikan):

```powershell
.\setup.ps1
```

Atau **tanpa conda** (`.venv` ketat, jangan Python sistem):

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1
uv pip install -r requirements.txt
```

Kemudian jalankan:

```powershell
.\launch.ps1
```

Atau jalankan langsung:

```bash
python -m src.main
```

Antarmuka TUI:

```bash
python -m src.main --tui
```

Tanpa flag `--tui`, aplikasi berjalan sebagai CLI interaktif. Gunakan `--tui` untuk antarmuka terminal penuh. File yang diterima disimpan ke `~/Downloads/DirectP2P/<tanggal_jam>/` secara default; ubah lewat perintah `dest`, perintah `dest --pick`, atau tombol `Folder` di TUI.

Layar pertama menampilkan daftar perangkat yang terhubung. Pilih perangkat lalu tekan `Enter` untuk masuk tampilan utama. Di tampilan utama ada bar perintah di bawah untuk mengetik perintah CLI (`help`, `send`, `dest`, `pause`, `resume`, `history`, dan lainnya) sekaligus tombol yang bisa diklik.

Verifikasi hasil penyiapan:

```bash
python -m unittest discover -s tests -v
```

## 🔨 Bangun dari Sumber

Bungkus executable Windows dengan PyInstaller:

```powershell
.\build.bat
```

Output: `dist/DirectP2P.exe`. Executable mandiri yang berjalan tanpa setup Python manual.

Bangun ulang setelah mengubah impor atau menambah modul. Simpan hasil build terakhir sebagai artefak rilis bila diperlukan.

## 🧰 Perintah Khusus

| Perintah | Tujuan |
|----------|--------|
| `.\setup.ps1` | Buat lingkungan conda `directp2p` dan pasang dependensi dengan uv |
| `.\launch.ps1` | Mulai aplikasi DirectP2P |
| `.\build.bat` | Bangun executable Windows via PyInstaller |
| `python -m unittest discover -s tests -v` | Jalankan seluruh suite tes |

### ⌨️ Pintasan Keyboard (TUI)

Di layar daftar perangkat:

| Pintasan | Tindakan |
|----------|----------|
| `Enter` | Buka perangkat terpilih ke tampilan utama |
| `r` | Segarkan daftar perangkat |
| `q` | Keluar |

Di tampilan utama:

| Pintasan | Tindakan |
|----------|----------|
| `s` | Kirim file ke perangkat terpilih |
| `y` / `n` | Terima / tolak tawaran masuk |
| `p` | Jeda transfer masuk |
| `x` | Batalkan transfer masuk |
| `t` / `k` | Ulangi / lewati file gagal |
| `h` | Riwayat transfer |
| `Esc` | Kembali ke daftar perangkat |
| `q` | Keluar |

## 📚 Dokumentasi

Lihat [docs/README.md](docs/README.md) untuk daftar lengkap dokumen desain dan setup.

## 📄 Lisensi

Didistribusikan di bawah Lisensi MIT. Lihat [LICENSE](LICENSE.md) untuk informasi selengkapnya.

<div align="center">

⭐ Berikan bintang repositori ini jika berguna

Dibuat dengan ❤️ di Indonesia

</div>
