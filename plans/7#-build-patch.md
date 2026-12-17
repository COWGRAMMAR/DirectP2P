# 7# Build Patch

Status: DRAFT. Plan for branch `nisko/build-patch` (based on `samuel/engineer-3-cli-tui` at `3d2930a`, now merged with `origin/main` at `c574f45`).
Scope: setup scripts, launch scripts, documentation rename (`build.md` ke `run.md`), dan evaluasi opsi distribusi.

No project files may be modified until clearance is given. Plan file ini saja yang boleh diubah saat ini.

## Facts terverifikasi

### Environment
- Branch kerja `nisko/build-patch` di `3ee5b84` setelah merge `origin/main`. Clean tree.
- Local Windows: Python 3.14.7 di base Miniforge, conda env `directp2p` dengan Python 3.15.2, uv 0.13.1.
- Fedora (`abdul@fedora-server`): conda env `directp2p` dengan Python 3.15.2, uv 0.13.15.
- WSL Debian: Python 3.13.5 sistem, tanpa `psutil`/`textual`, belum pernah di-setup.

### Script saat ini
- `setup.ps1`: dua cabang (conda / venv). `conda env create` gagal jika env sudah ada. Tidak ada pesan akhir, tidak idempoten.
- `setup.sh`: sama seperti `setup.ps1`, tapi POSIX sh. Perlu `chmod +x` (huruf kecil) sebelum dijalankan. `. setup.sh` gagal di fish.
- `launch.ps1` / `launch.sh`: hanya baca `.env-active` dan jalankan `python -m src.main`. Tidak ada `--help`, tidak ada `--tui`, tidak ada auto-setup. Jika `.env-active` tidak ada, error "Run setup first".
- `launch.bat` / `setup.bat`: pembungkus cmd untuk melihat kondisi yang sama di Windows.
- `src/main.py:43-46`: TUI hanya jalan jika `--tui` ada di argv.

### Distribution
- `build.bat` menghasilkan `dist/DirectP2P.exe` dengan PyInstaller `--onefile`. File lokal berukuran 10.671.579 byte (~10,2 MB), dibangun 30 Nov 2026.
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
  1. Buat environment `directp2p` dari `environment.yml`. Jika sudah ada, `conda env update -f environment.yml --prune` agar idempoten.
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

- `./launch.sh --help` (dan `.\launch.ps1 --help`, `launch.bat --help`) mencetak daftar flag dan contoh, lalu exit 0. Tidak menjalankan setup, tidak menjalankan aplikasi.
- Flag yang didukung, urutan bebas:
  - `--tui`: teruskan ke `python -m src.main --tui`. Default tetap CLI.
  - `--no-build`: lewati pemanggilan setup, langsung luncurkan aplikasi. Berguna jika environment sudah siap.
  - Flag tidak dikenal: cetak help ke stderr, exit 1.
- Default (tanpa flag): panggil setup yang sesuai dulu (`setup.sh`, `setup.ps1`, atau `setup.bat`), lalu luncurkan aplikasi. Karena setup idempoten, ini aman tiap kali launch.
- Setelah setup selesai, launcher membaca `.env-active` dan memilih interpreter:
  - `conda`: `conda run -n directp2p python -m src.main [flag]`.
  - `venv`: `.venv/Scripts/python.exe -m src.main [flag]` atau `.venv/bin/python -m src.main [flag]`.
- Jika `.env-active` tidak ada setelah setup, error jelas, bukan "Run setup first" diam-diam.
- Tidak meng-commit perubahan mode eksekusi `.sh`.

### 3. Dokumentasi: `docs/build.md` → `docs/run.md`

- Rename file via `git mv docs/build.md docs/run.md` setelah clearance.
- Update referensi:
  - `README.md:14`: badge `build-exe` target ke `docs/run.md`.
  - `docs/README.md:7`: baris tabel `build.md` → `run.md` dan deskripsi diperbarui.
- Isi `docs/run.md` harus mencakup:
  - Dua jalur setup (conda dan venv) sesuai requirement 1.
  - Tabel launcher dengan flag `--help`, `--tui`, `--no-build`, dan contoh penggunaan.
  - Pesan `Env is ready` yang akan muncul setelah setup.
  - Catatan Linux: `chmod +x setup.sh launch.sh` huruf kecil, jalankan `./script.sh`, jangan `. script.sh` dari fish.
  - Catatan bahwa `.venv` dan `.env-active` tidak masuk git.
  - Catatan build exe (dari bagian lama `build.md`) dipindahkan ke bagian "Distribusi" atau tetap di `run.md` sampai keputusan requirement 4 diambil.
  - Troubleshooting yang sudah ada, disesuaikan.

### 4. Opsi distribusi (evaluasi, belum implementasi)

Dua opsi yang diajukan:

**Opsi A: `.exe` bundled untuk GitHub Releases**
- `build.bat` sudah menghasilkan PyInstaller `--onefile` ~10,2 MB. Ini sudah menggabungkan interpreter Python dan seluruh library ke satu file.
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

## Definition of done

- `setup.*` idempoten, dua jalur (conda / venv), mencetak `Env is ready`, tidak menjalankan aplikasi.
- `launch.*` punya `--help`, `--tui`, `--no-build`; default auto-setup; flag tidak dikenal ditolak; tidak meng-commit mode eksekusi `.sh`.
- `docs/build.md` direname menjadi `docs/run.md`; semua referensi diperbarui; isi mencakup flag dan dua jalur setup.
- Keputusan distribusi (A/B) dicatat di plan ini setelah user memilih; belum ada implementasi.
- Test tetap lulus di Windows dan Fedora; WSL perlu dijalankan setup dulu.

## Constraints

- Sebelum clearance: hanya plan file yang diubah.
- Commit harus signed (`git commit -S`).
- Kerja hanya di `nisko/build-patch`. Jangan sentuh `main` atau branch lain.
- Jangan commit perubahan mode eksekusi `.sh`.
- Jangan push tanpa diminta.
- File privat tetap di `.opencode/private`, tidak masuk dokumen publik.
