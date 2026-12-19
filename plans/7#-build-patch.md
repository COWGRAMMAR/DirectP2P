# 7# Build Patch

Status: DRAFT. Plan for branch `nisko/build-patch` (based on `samuel/engineer-3-cli-tui` at `3d2930a`, now merged with `origin/main` at `c574f45`).
Scope: setup scripts, launch scripts, documentation rename (`build.md` ke `run.md`), dan evaluasi opsi distribusi.

No project files may be modified until clearance is given. Plan file ini saja yang boleh diubah saat ini.

## Facts terverifikasi

### Environment
- Branch kerja `nisko/build-patch` di `3ee5b84` setelah merge `origin/main`. Clean tree.
- Local Windows: Python 3.14.7 di base Miniforge, conda env `directp2p` dengan Python 3.15.2, uv 0.13.1.
- Remote Linux test machine (Fedora): conda env `directp2p` dengan Python 3.15.2, uv 0.13.15. Mesin ini memakai branch PR yang sudah di-push ke origin, bukan working tree lokal.
- WSL Debian tidak dipakai untuk pengujian dalam patch ini.

### Script saat ini
- `setup.ps1`: dua cabang (conda / venv). `conda env create` gagal jika env sudah ada. Tidak ada pesan akhir, tidak idempoten.
- `setup.sh`: sama seperti `setup.ps1`, tapi POSIX sh. Perlu `chmod +x` (huruf kecil) sebelum dijalankan. `. setup.sh` gagal di fish.
- `launch.ps1` / `launch.sh`: hanya baca `.env-active` dan jalankan `python -m src.main`. Tidak ada `--help`, tidak ada `--tui`, tidak ada auto-setup. Jika `.env-active` tidak ada, error "Run setup first".
- File `.bat` tidak dipakai. Windows memakai `setup.ps1`, `launch.ps1`, dan `build.ps1` langsung. Tidak ada pembungkus cmd.
- `src/main.py:43-46`: TUI hanya jalan jika `--tui` ada di argv. Default CLI. Akan diubah ke TUI default dengan `--cli` (item 5).

### Distribution
- `build.ps1` menghasilkan `dist/DirectP2P.exe` dengan PyInstaller `--onefile`. File lokal berukuran 10.671.579 byte (~10,2 MB), dibangun 30 Nov 2026.
- `dist/`, `build/`, dan `*.spec` sudah diabaikan git.
- README.md:14 masih merujuk `docs/build.md`. `docs/README.md:7` juga merujuk `build.md`.

### Test
- Windows: 349 test, OK.
- Fedora: 349 test, 1 error flaky (ephemeral TCP port collision), 2 skipped.
- WSL: 255 test, 5 error karena modul belum terpasang di Python sistem. Bukan bug kode.

## Requirements baru

### 1. `setup.*` (ps1, bat, sh)

Perilaku akhir:

- Deteksi conda. Jika ada, pakai jalur conda. Jika tidak ada, jangan paksa conda, pakai jalur venv.
- Jalur conda:
  1. Cek `conda env list` untuk `directp2p`. Buat dari `environment.yml` hanya jika belum ada. Jangan pakai `--prune`: paket dari `requirements.txt` dan uv dipasang lewat pip, tidak tercantum di `environment.yml`, jadi `--prune` akan membuangnya tiap kali setup.
  2. Pasang uv ke dalam env itu: `conda run -n directp2p python -m pip install uv`.
  3. Pasang dependency dengan uv: `conda run -n directp2p uv pip install -r requirements.txt`.
  4. Tulis `.env-active` = `conda`.
  5. Cetak pesan akhir: `Env is ready. Run ./launch.* to start.` (disesuaikan per platform).
  6. Selesai. Tidak menjalankan aplikasi.
- Jalur venv:
  1. Buat `.venv` di akar repo dengan interpreter sistem yang tersedia (`python`/`python3`).
  2. Pasang uv ke venv itu: `.venv/Scripts/python.exe -m pip install uv` di Windows, `.venv/bin/python -m pip install uv` di Linux/WSL.
  3. Pasang dependency dengan uv: `.venv/Scripts/python.exe -m uv pip install -r requirements.txt` atau path Linux yang sesuai.
  4. Tulis `.env-active` = `venv`.
  5. Cetak pesan akhir `Env is ready. Run ./launch.* to start.`
  6. Selesai. Tidak menjalankan aplikasi.
- Idempoten: menjalankan setup dua kali harus aman dan cepat.
- Tidak meng-commit perubahan mode eksekusi `.sh`. Tetap dokumentasikan `chmod +x setup.sh launch.sh` (huruf kecil `x`).

### 2. `launch.*` (ps1, bat, sh)

Perilaku akhir:

- `./launch.sh --help` dan `.\launch.ps1 --help` mencetak daftar flag dan contoh, lalu exit 0. Tidak menjalankan setup, tidak menjalankan aplikasi.
- Flag yang didukung, urutan bebas:
  - `--cli`: teruskan ke `python -m src.main --cli`. Tanpa flag ini, TUI yang jalan (lihat item 5).
  - `--tui`: diterima sebagai alias no-op untuk jalur default, agar perintah lama tidak rusak. Tidak ditampilkan di help.
  - `--no-setup`: lewati pemanggilan setup, langsung luncurkan aplikasi. Berguna jika environment sudah siap.
  - Flag tidak dikenal: cetak help ke stderr, exit 1.
- Default (tanpa flag): panggil setup yang sesuai dulu (`setup.sh` atau `setup.ps1`), lalu luncurkan aplikasi. Karena setup idempoten, ini aman tiap kali launch.
- Setelah setup selesai, launcher membaca `.env-active` dan memilih interpreter:
  - `conda`: `conda activate directp2p`, cek aktif lewat `conda env list`, lalu `python -m src.main [flag]` langsung. Jangan pakai `conda run` untuk launcher karena mengganggu TUI.
  - `venv`: `.venv/Scripts/python.exe -m src.main [flag]` atau `.venv/bin/python -m src.main [flag]`.
- Validasi environment: setelah setup, launcher cek bahwa env yang tercatat di `.env-active` benar-benar ada (conda env `directp2p` terdaftar, atau `.venv/bin/python` / `.venv\Scripts\python.exe` ada). Jika tidak ada, jalankan setup otomatis (kecuali `--no-setup`) atau error jelas. Jangan hanya percaya pada marker.
- Jika `.env-active` tidak ada setelah setup, error jelas, bukan "Run setup first" diam-diam.
- Tidak meng-commit perubahan mode eksekusi `.sh`.

### 3. Dokumentasi: `docs/build.md` → `docs/run.md`

- Rename file via `git mv docs/build.md docs/run.md` setelah clearance.
- Update referensi:
  - `README.md:14`: badge `build-exe` target ke `docs/run.md`.
  - `docs/README.md:7`: baris tabel `build.md` → `run.md` dan deskripsi diperbarui.
- Isi `docs/run.md` harus mencakup:
  - Dua jalur setup (conda dan venv) sesuai requirement 1.
  - Tabel launcher dengan flag `--help`, `--cli`, `--no-setup`, dan contoh penggunaan. Jelaskan bahwa TUI adalah default dan `--tui` masih diterima sebagai alias.
  - Pesan `Env is ready` yang akan muncul setelah setup.
  - Catatan Linux: `chmod +x setup.sh launch.sh` huruf kecil, jalankan `./script.sh`, jangan `. script.sh` dari fish.
  - Catatan bahwa `.venv` dan `.env-active` tidak masuk git.
  - Catatan build exe (dari bagian lama `build.md`) dipindahkan ke bagian "Distribusi" atau tetap di `run.md` sampai keputusan requirement 4 diambil.
  - Troubleshooting yang sudah ada, disesuaikan.

### 4. Opsi distribusi (evaluasi, belum implementasi)

Dua opsi yang diajukan:

**Opsi A: `.exe` bundled untuk GitHub Releases**
- `build.ps1` sudah menghasilkan PyInstaller `--onefile` ~10,2 MB. Ini sudah menggabungkan interpreter Python dan seluruh library ke satu file.
- Kelebihan: pengguna Windows tidak butuh Python/conda/uv. Tinggal download dan jalankan. Cocok untuk Releases.
- Kekurangan: perlu build ulang tiap rilis; hanya Windows (butuh mesin Windows untuk build); PyInstaller sering memicu false positive antivirus; ukuran ~10 MB per rilis.
- Yang perlu diputuskan: apakah CI akan membangun exe otomatis saat tag/release dibuat, atau build manual lokal lalu upload.

**Opsi B: one-line installer ala WinUtil/LinUtil (Chris Titus)**
- Bentuk PowerShell: `irm https://raw.<host>/install.ps1 | iex`.
- Bentuk Bash: `curl -fsSL https://raw.<host>/install.sh | sh`.
- Installer akan: clone repo ke folder pengguna, jalankan `setup.*`, lalu optionally jalankan launcher.
- Kelebihan: satu perintah, tidak perlu tahu path repo.
- Kekurangan: `irm | iex` dan `curl | sh` berisiko jika URL disusupi; butuh hosting skrip yang stabil (GitHub raw pada tag, bukan branch); harus pin versi dan/atau verifikasi checksum; pengguna harus percaya pada skrip remote.
- Rekomendasi awal: jika dipilih, host installer di GitHub raw pada tag rilis tertentu, bukan `main`, dan tampilkan checksum di halaman Releases. Jangan jadikan default tanpa keputusan eksplisit.

Keputusan yang dibutuhkan dari user: A, B, keduanya, atau tidak ada untuk sementara. Tidak ada perubahan kode untuk opsi ini sebelum keputusan.

### 5. Entry point: TUI sebagai default, CLI lewat `--cli`

Reported by given (author of PR #6). `src/main.py` saat ini di `main`, `origin/main`, dan branch ini:

```python
if "--tui" in argv:
    run_tui(app)
else:
    run_cli(app)
```

Itu membuat CLI sebagai default dan TUI sebagai opsi. Maksud given: TUI default, CLI tetap ada sebagai opsi `--cli`, tidak dihapus. Logika target:

```python
if "--cli" in argv:
    run_cli(app)
else:
    run_tui(app)
```

Perubahan yang diperlukan:
- `src/main.py`: flip dispatch seperti di atas. Update `USAGE` dari `usage: python -m src.main [--tui]` menjadi `usage: python -m src.main [--cli]`, dan jelaskan bahwa TUI adalah default.
- `--help`/`-h` tetap bekerja. Putuskan apakah `--tui` tetap diterima sebagai alias no-op agar perintah lama tidak rusak. Rekomendasi: terima sebagai no-op, tapi tidak ditampilkan di help.
- `tests/test_main.py`: tambah test dispatch (default memanggil `run_tui`, `--cli` memanggil `run_cli`, `--help` mencetak usage baru). Test saat ini belum meng-cover dispatch `main()`.
- `docs/run.md` dan `README.md`: update contoh agar TUI default dan `--cli` sebagai opsi.

Ini membalik item 2 yang menyebut "CLI by default, TUI when `--tui` is passed". Launcher sekarang default TUI dan menerima `--cli`. `--tui` menjadi alias untuk jalur default.

Risiko untuk dikonfirmasi sebelum implementasi: TUI saat ini hang di Fedora dengan satu core penuh (sudah dinyatakan out of scope). Dengan TUI sebagai default, setiap launch di Fedora akan kena hang kecuali `--cli` dipakai. Ini masalah TUI/kolaborator, tapi perubahan default mengubah siapa yang terdampak.

### E. Logging untuk troubleshooting

Tidak ada logging di `src/` saat ini. Tambahkan logging dasar dengan output file `.log` yang diberi timestamp di folder temp sistem.

Keputusan desain:
- Modul baru `src/logging_config.py` dengan satu fungsi `setup_logging()`.
- Lokasi: `tempfile.gettempdir()` + nama file `directp2p-YYYYMMDD-HHMMSS.log`. Timestamp diambil saat proses start, bukan tiap baris.
- Format baris: `YYYY-MM-DD HH:MM:SS LEVEL logger: pesan`. Level default `INFO`.
- `logging.basicConfig` dengan `FileHandler` ke file tersebut. Jangan log ke console agar tidak mengganggu TUI.
- Dipanggil sekali di `src/main.py:main()` sebelum `create_application()`. Rekomendasi: di `main()`, bukan di `create_application()`, agar tidak aktif saat dipakai sebagai library.
- Yang dicatat minimal:
  - startup: versi Python, platform, mode (`cli`/`tui`), path env yang dipilih (`directp2p` / `.venv`).
  - kegagalan startup: `PortUnavailable`, import error, env tidak ditemukan.
  - shutdown: normal atau error.
- Tidak menambah dependency. `logging` dan `tempfile` adalah stdlib.
- File log tidak masuk git (berada di temp folder, bukan repo).
- Tidak perlu rotasi untuk MVP. Jika diperlukan, gunakan `RotatingFileHandler` dengan `maxBytes=5_000_000, backupCount=3`.
- `docs/run.md`: tambah bagian "Log" yang menyebut pola nama file dan cara mencarinya di Windows (`%TEMP%`), Linux/WSL (`/tmp`), dan Fedora (`/tmp`).

Definition of done item ini:
- `src/logging_config.py` ada dengan `setup_logging()`.
- `src/main.py` memanggil `setup_logging()` saat start.
- File `directp2p-*.log` muncul di temp folder setelah launch, berisi baris timestamp-level.
- Tidak ada perubahan ke file privat atau artifact build.

## Definition of done

- `setup.*` idempoten, dua jalur (conda / venv), mencetak `Env is ready`, tidak menjalankan aplikasi.
- `launch.*` punya `--help`, `--cli`, `--no-setup`; `--tui` diterima sebagai alias; default auto-setup lalu TUI; flag tidak dikenal ditolak; tidak meng-commit mode eksekusi `.sh`.
- `docs/build.md` direname menjadi `docs/run.md`; semua referensi diperbarui; isi mencakup flag dan dua jalur setup.
- Keputusan distribusi (A/B) dicatat di plan ini setelah user memilih; belum ada implementasi.
- Entry point memakai TUI sebagai default dan `--cli` sebagai opsi, dengan test dispatch di `tests/test_main.py`.
- Logging aktif: file `directp2p-*.log` dengan timestamp muncul di temp folder setelah launch, didokumentasikan di `docs/run.md`.
- Test tetap lulus di Windows dan Fedora. WSL tidak diuji.

## Constraints

- Sebelum clearance: hanya plan file yang diubah.
- Commit harus signed (`git commit -S`).
- Kerja hanya di `nisko/build-patch`. Jangan sentuh `main` atau branch lain.
- Jangan commit perubahan mode eksekusi `.sh`.
- Jangan push tanpa diminta.
- File privat tetap di `.opencode/private`, tidak masuk dokumen publik.
