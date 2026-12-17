# DirectP2P --- Dokumen MVP

> **Status dokumen:** Draft berdasarkan keputusan diskusi sampai 30
> November 2026 (v4).\
> **Status desain:** Fondasi produk, transfer lifecycle, resume
> negotiation, timeout, baseline keamanan, Protocol Framing, urutan
> durability checkpoint, strategi validasi sumber, serta pola dasar UDP
> discovery telah dibahas dan disepakati. Sejumlah detail implementasi
> masih terbuka dan dicatat pada Bagian 14.\
> **Tujuan dokumen:** Menjadi sumber konteks bersama untuk diskusi dan
> implementasi MVP DirectP2P.

------------------------------------------------------------------------

## 1. Ringkasan Proyek

**DirectP2P** adalah aplikasi transfer file langsung antarkomputer
melalui jaringan Local Area Network (LAN). Aplikasi menggunakan Python
dan menyediakan antarmuka Terminal User Interface (TUI).

Transfer dilakukan langsung dari perangkat pengirim ke perangkat
penerima tanpa cloud storage atau server penyimpanan perantara.
Perangkat yang mengirim bertindak sebagai pengirim, sedangkan perangkat
tujuan bertindak sebagai penerima untuk sesi tersebut.

### Tujuan MVP

-   Mengirim satu atau beberapa file antarkomputer melalui LAN.
-   Menemukan perangkat DirectP2P lain secara otomatis melalui UDP
    broadcast dan balasan UDP unicast.
-   Menggunakan TCP socket secara langsung untuk transfer file.
-   Meminta persetujuan penerima sebelum file dikirim.
-   Menampilkan progres dan status transfer.
-   Mendukung pause, resume, dan pemulihan transfer setelah aplikasi
    restart.
-   Memastikan integritas file menggunakan SHA-256.

### Di luar cakupan MVP

-   Transfer melalui internet/WAN.
-   Cloud relay atau penyimpanan cloud.
-   Sinkronisasi folder otomatis.
-   Remote folder browsing.
-   Recursive folder transfer.
-   Network drive atau pengganti SMB.
-   Banyak pengirim ke satu penerima atau banyak sesi transfer aktif
    secara bersamaan.
-   Fitur media streaming.

------------------------------------------------------------------------

## 2. Persyaratan Tugas Jaringan Komputer

MVP harus memenuhi ketentuan tugas akhir mata kuliah Jaringan Komputer:

1.  Aplikasi menerapkan komunikasi client-server menggunakan socket
    programming.
2.  Komunikasi menggunakan TCP dan/atau UDP socket.
3.  Penggunaan REST API atau framework web saja tidak memenuhi
    ketentuan.
4.  Aplikasi harus mendukung komunikasi antarperangkat melalui LAN,
    bukan hanya melalui `localhost`.
5.  Topologi jaringan, konfigurasi IP address, port, protokol, dan
    mekanisme komunikasi harus dapat dijelaskan dari implementasi.

**Implikasi desain DirectP2P:** UDP digunakan untuk discovery perangkat
dan TCP socket langsung digunakan untuk transfer file. Library atau
framework tingkat tinggi tidak boleh menggantikan implementasi socket
sebagai mekanisme komunikasi inti.

------------------------------------------------------------------------

## 3. Teknologi dan Lingkungan

  ---------------------------------------------------------------------
  Bagian                             Pilihan
  ---------------------------------- ----------------------------------
  Bahasa                             Python

  Sistem operasi pengembangan utama  Windows

  Sistem operasi sekunder            Linux

  TUI                                Textual

  Rendering terminal                 Rich (digunakan bersama Textual
                                     bila diperlukan)

  Discovery perangkat                UDP Broadcast

  Transfer file                      TCP Socket

  File picker                        `tkinter.filedialog`

  Operasi path/file                  `pathlib`

  Penyimpanan metadata               SQLite

  Identitas                          UUID

  Integritas file                    SHA-256

  Lingkungan Python                  `venv`
  ---------------------------------------------------------------------

Versi Python dan dependensi yang digunakan aplikasi harus dicatat dalam
konfigurasi proyek agar environment dapat direproduksi.

### Prinsip implementasi

-   Prioritaskan API dan library yang sudah tersedia.
-   Hindari membuat framework atau abstraction layer internal yang tidak
    diperlukan.
-   Pisahkan UI/presentation layer dari logic aplikasi dan networking.
-   Aksi dari tombol, shortcut keyboard, dan perintah CLI harus menuju
    logic aplikasi yang sama melalui command dispatcher.
-   TUI berfokus pada interaksi dan informasi; detail visual/layout
    dikerjakan oleh penanggung jawab UI.
-   Implementasi harus tetap sederhana dan sesuai cakupan MVP.

------------------------------------------------------------------------

## 4. Model Aplikasi dan Komunikasi

### 4.1 Model transfer

DirectP2P menggunakan model **Push Transfer**:

1.  Pengirim memilih file.
2.  Pengirim memilih perangkat tujuan.
3.  Pengirim mengirim penawaran transfer.
4.  Penerima memilih menerima atau menolak.
5.  Jika diterima, transfer file dimulai melalui TCP.

Peran pengirim dan penerima berlaku untuk satu sesi transfer. Satu
perangkat dapat menjadi pengirim pada satu sesi dan penerima pada sesi
lain.

### 4.2 Protokol jaringan

-   **UDP Broadcast + Unicast:** perangkat mengirim `DISCOVER` secara
    broadcast; perangkat DirectP2P yang menerima pesan tersebut langsung
    membalas dengan `ANNOUNCE` secara unicast ke alamat IP dan port
    sumber paket `DISCOVER`.
-   **TCP Socket:** mengirim metadata kontrol dan isi file.
-   Transfer file tidak menggunakan REST API atau framework web sebagai
    pengganti socket inti.

### 4.3 Batas sesi dan antrean

-   MVP hanya menangani satu sesi transfer aktif pada satu waktu.
-   Satu sesi dapat berisi beberapa file.
-   File dalam satu sesi dikirim secara berurutan, bukan paralel.
-   Satu sesi menghubungkan satu pengirim dengan satu penerima.
-   Jika satu file gagal atau sesi terputus, file yang sudah selesai
    tidak perlu dikirim ulang.

### 4.4 Discovery perangkat

Discovery digunakan untuk menemukan perangkat DirectP2P lain pada
jaringan lokal. Mekanisme yang disepakati:

1.  Setiap perangkat DirectP2P mengirim pesan `DISCOVER` melalui UDP
    Broadcast.
2.  Perangkat DirectP2P yang menerima `DISCOVER` langsung mengirim
    `ANNOUNCE` melalui UDP Unicast kepada pengirim pesan tersebut.
3.  Balasan tidak menggunakan randomized delay.
4.  Alamat tujuan `ANNOUNCE` diambil dari alamat IP dan port sumber
    datagram `DISCOVER`; balasan tidak perlu disiarkan ulang ke seluruh
    jaringan.
5.  UDP hanya digunakan untuk discovery. Transfer file dan komunikasi
    kontrol transfer tetap menggunakan TCP sesuai protokol aplikasi pada
    Bagian 11.

Perilaku discovery:

-   Discovery berjalan otomatis saat aplikasi aktif.
-   Broadcast diulang setiap 5 detik.
-   Pengguna dapat melakukan rescan manual.
-   Hanya perangkat yang merespons sebagai DirectP2P yang ditampilkan.
-   Jika perangkat tidak merespons selama 15 detik, statusnya menjadi
    `Offline`.
-   Perangkat offline dipertahankan selama 2 menit sebelum dihapus dari
    daftar.
-   Jika perangkat merespons kembali sebelum dihapus, statusnya kembali
    `Online` tanpa membuat entri duplikat.
-   Pengumuman dari perangkat sendiri diabaikan berdasarkan `device_id`.
-   Perangkat yang sama dikenali berdasarkan `device_id`; informasi
    alamat dan waktu terakhir terlihat diperbarui ketika menerima
    pengumuman baru.

**Batas jaringan:** discovery dan transfer ditujukan untuk perangkat
dalam jaringan IPv4 lokal/subnet yang sama dan mengizinkan komunikasi
antar-client. AP/client isolation atau aturan firewall yang memblokir
komunikasi peer-to-peer dapat membuat discovery atau transfer gagal.

MVP mendukung koneksi melalui Ethernet maupun Wi-Fi selama perangkat
berada pada jaringan lokal yang memenuhi batasan tersebut. Ethernet
merupakan jalur jaringan yang wajib didukung sesuai persyaratan tugas;
Wi-Fi juga didukung sebagai jalur tambahan.

**Konfigurasi dan perilaku implementasi yang disepakati:**

-   Port UDP discovery tetap menggunakan `38470`.
-   Aplikasi mendeteksi seluruh interface IPv4 yang aktif dan memenuhi
    syarat untuk discovery. Enumerasi interface menggunakan `psutil`;
    perhitungan alamat broadcast menggunakan `ipaddress`; pengiriman dan
    penerimaan datagram menggunakan `socket`.
-   Discovery mengirim UDP directed broadcast pada setiap interface
    jaringan yang memenuhi syarat, berdasarkan subnet/interface terkait.
    Jika Ethernet dan Wi-Fi aktif bersamaan, keduanya tetap digunakan.
-   Perangkat mengirim `DISCOVER` setiap 5 detik melalui interface yang
    memenuhi syarat. Perilaku rescan, status Online/Offline, dan
    penggabungan peer berdasarkan `device_id` mengikuti aturan di atas.
-   Setiap `DISCOVER` yang valid langsung dibalas dengan `ANNOUNCE`
    melalui UDP unicast ke IP dan port sumber datagram tersebut.
-   Format pesan menggunakan JSON berikut:

    `DISCOVER`:

    ```json
    {
      "type": "DISCOVER",
      "protocol_version": 1
    }
    ```

    `ANNOUNCE`:

    ```json
    {
      "type": "ANNOUNCE",
      "protocol_version": 1,
      "device_id": "uuid-perangkat",
      "device_name": "Laptop ASUS",
      "tcp_port": 38471
    }
    ```

-   Alamat IP tidak dimasukkan ke field `ANNOUNCE`; penerima mengambil
    alamat IP dari metadata sumber datagram UDP.
-   Pesan yang diterima harus berupa JSON object dengan tipe `ANNOUNCE`,
    `protocol_version` bernilai `1`, `device_id` berupa UUID valid,
    `device_name` valid, dan `tcp_port` berada pada rentang port TCP yang
    valid. Pesan dari `device_id` sendiri dan datagram malformed
    diabaikan.

### 4.5 TCP listener dan koneksi masuk

-   Port TCP untuk menerima koneksi ditetapkan secara tetap pada
    `38471`.
-   TCP listener melakukan bind ke `0.0.0.0` agar dapat menerima koneksi
    melalui seluruh interface IPv4 yang tersedia.
-   Jika port `38471` tidak dapat digunakan karena konflik, aplikasi
    menampilkan error. Aplikasi tidak memilih port acak sebagai fallback.
-   Saat tidak ada sesi aktif, `OFFER` yang valid diteruskan ke alur
    persetujuan receiver.
-   Saat satu sesi sedang aktif, listener tetap dapat menerima koneksi,
    tetapi `OFFER` baru ditolak dengan status/reason `BUSY`.
-   Pesan tidak valid ditutup/ditolak tanpa mengubah state sesi atau
    data transfer.
-   Discovery tetap berjalan secara independen ketika sesi sedang
    menunggu persetujuan, transfer, pause, resume, atau penyelesaian.

------------------------------------------------------------------------

## 5. Pemilihan dan Akses File

### 5.1 Pemilihan file

-   Pemilihan file menggunakan native file picker melalui
    `tkinter.filedialog`.
-   MVP mendukung satu file atau beberapa file sekaligus.
-   Recursive folder transfer belum termasuk MVP.
-   File picker hanya menghasilkan path pilihan pengguna; aplikasi tetap
    melakukan validasi sebelum file dapat dikirim.

### 5.2 Allowlist direktori pengirim

-   Pengirim hanya boleh mengirim file yang berada di dalam direktori
    yang telah dimasukkan ke allowlist.
-   Aplikasi tidak boleh memberikan akses ke seluruh partisi atau
    seluruh filesystem.
-   Penerima tidak dapat melakukan remote browsing terhadap direktori
    pengirim.
-   Path file harus divalidasi terhadap direktori yang diizinkan sebelum
    transfer.

------------------------------------------------------------------------

## 6. Penyimpanan File di Penerima

-   Direktori dasar penyimpanan default adalah folder **Downloads/DirectP2P/**
    milik pengguna.
-   Direktori dibuat otomatis jika belum tersedia.
-   Lokasi Downloads harus mengikuti lokasi standar sistem operasi;
    jangan mengasumsikan path Windows ketika aplikasi berjalan di Linux.
-   Setiap sesi transfer memiliki subfolder sendiri bernama `<tanggal_jam>`.
-   Semua file dalam sesi yang sama disimpan di subfolder sesi tersebut.
-   Setiap subfolder sesi berisi file `<transfer-id>.txt` sebagai metadata.
-   Pengguna dapat memilih folder tujuan lain lewat perintah `dest`,
    pemilih folder di TUI, atau API `set_receive_dir`.

### 6.1 Konflik nama file

Jika file dengan nama yang sama sudah ada, penerima dapat memilih:

-   `Overwrite`
-   `Rename`
-   `Skip`

Tidak ada opsi `Apply to All` pada MVP.

**Aturan overwrite:** file lama tidak boleh dihapus atau ditimpa sebelum
file baru selesai diterima dan lolos verifikasi integritas. Dengan
demikian, transfer yang terputus tidak merusak file lama.

------------------------------------------------------------------------

## 7. Perilaku Transfer

### 7.1 Progress dan informasi

Tampilan utama menunjukkan progres keseluruhan sesi. Detail per file
dapat dibuka ketika dibutuhkan.

Informasi transfer yang perlu tersedia:

-   Nama file.
-   Ukuran file.
-   Progres file.
-   Kecepatan transfer.
-   Status file.
-   Kecepatan keseluruhan sesi.
-   Estimasi waktu tersisa (ETA).

Pengguna dapat membatalkan transfer.

### 7.2 Transfer berurutan

-   File dikirim satu per satu sesuai urutan antrean.
-   File yang telah selesai tetap tersimpan walaupun file berikutnya
    gagal atau transfer dibatalkan.
-   Jika sesi terputus pada file tertentu, file sebelumnya yang sudah
    selesai tidak dikirim ulang.
-   File setelah file yang terputus tetap berstatus menunggu sampai file
    yang terputus diselesaikan atau sesi dibatalkan.

### 7.3 File sementara

-   File yang sedang diterima ditulis ke file sementara dengan ekstensi
    `.part`.
-   Metadata resume disimpan secara lokal.
-   Setelah seluruh isi file diterima dan SHA-256 cocok, file sementara
    difinalisasi menjadi nama file tujuan.
-   File final tidak boleh dianggap selesai sebelum verifikasi
    integritas berhasil.

------------------------------------------------------------------------

## 8. Transfer Lifecycle dan State Machine

Lifecycle transfer dibagi menjadi dua tingkat:

-   **Session State:** status yang menggambarkan keseluruhan sesi/batch
    transfer.
-   **File State:** status yang menggambarkan proses satu file di dalam
    sesi.

Satu sesi dapat memiliki beberapa file dengan status berbeda. File
berjalan secara berurutan; file berikutnya tidak dimulai selama file
aktif masih `Failed`, `Paused`, atau `Interrupted`.

### 8.1 File State

Status file yang digunakan pada MVP:

  -----------------------------------------------------------------------
  Status                              Arti
  ----------------------------------- -----------------------------------
  `Pending`                           File menunggu giliran dalam
                                      antrean.

  `Transferring`                      File sedang dikirim dan diterima.

  `Paused`                            Transfer dihentikan sementara atas
                                      tindakan pengguna.

  `Interrupted`                       Transfer terhenti karena kondisi
                                      tak terduga, misalnya koneksi
                                      terputus, timeout, atau aplikasi
                                      berhenti.

  `Verifying`                         Seluruh byte telah diterima dan
                                      menunggu verifikasi SHA-256 serta
                                      finalisasi.

  `Completed`                         SHA-256 cocok dan file berhasil
                                      difinalisasi.

  `Failed`                            Proses file mengalami kegagalan
                                      definitif dan menunggu tindakan
                                      pengguna.

  `Cancelled`                         File dibatalkan sebagai bagian dari
                                      pembatalan sesi.

  `Skipped`                           File dilewati dan tidak akan
                                      diproses lagi dalam sesi tersebut.
  -----------------------------------------------------------------------

### 8.2 Transisi File State

  -----------------------------------------------------------------------
  Status saat ini         Aksi/kondisi            Status berikutnya
  ----------------------- ----------------------- -----------------------
  `Pending`               Giliran file dimulai,   `Transferring`
                          sesi aktif, dan         
                          validasi sumber         
                          berhasil                

  `Pending`               Pengguna memilih Skip   `Skipped`
                          ketika sumber berubah   
                          sebelum giliran file    

  `Pending`               Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Transferring`          Pause diminta dan telah `Paused`
                          dikonfirmasi setelah    
                          chunk yang sedang       
                          berjalan diselesaikan   

  `Transferring`          Koneksi terputus,       `Interrupted`
                          operasi mengalami       
                          timeout, atau aplikasi  
                          berhenti/crash          

  `Transferring`          Seluruh byte file       `Verifying`
                          diterima                

  `Transferring`          Terjadi kesalahan       `Failed`
                          definitif pada proses   
                          file                    

  `Transferring`          Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Paused`                Pengguna meminta Resume `Transferring`
                          dan negosiasi resume    
                          berhasil                

  `Paused`                Koneksi terputus atau   `Interrupted`
                          aplikasi berhenti/crash 

  `Paused`                Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Interrupted`           Resume diminta, kedua   `Transferring`
                          peer tersedia, validasi 
                          berhasil, dan offset    
                          disepakati              

  `Interrupted`           Pengirim sedang         Tetap `Interrupted`
                          offline/tidak tersedia  
                          atau negosiasi timeout  

  `Interrupted`           Pengirim tersedia       `Failed`
                          tetapi sumber terbukti  
                          hilang/berubah, atau    
                          checkpoint lokal        
                          terbukti tidak valid    

  `Interrupted`           Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Verifying`             SHA-256 cocok dan       `Completed`
                          finalisasi berhasil     

  `Verifying`             SHA-256 tidak cocok     `Failed`
                          atau finalisasi gagal   

  `Failed`                Pengguna memilih Retry  `Transferring`
                          dan validasi/negosiasi  
                          yang diperlukan         
                          berhasil                

  `Failed`                Pengguna memilih Skip   `Skipped`

  `Failed`                Pengguna memilih Cancel `Cancelled`
                          Session                 
  -----------------------------------------------------------------------

`Retry` tidak langsung mengubah status menjadi `Transferring`. File
menunggu sampai validasi sumber, pemeriksaan checkpoint, dan negosiasi
resume selesai. Jika kegagalan sebelumnya adalah SHA-256 mismatch, retry
dimulai dari offset `0`; data `.part` yang tidak valid dan metadata
resume terkait dibersihkan. Pengirim harus memvalidasi ulang sumber dan
menghitung ulang SHA-256 sebelum retry.

Jika pengirim offline ketika Resume diminta, file tetap `Interrupted`.
File `.part` dan metadata resume dipertahankan agar pengguna dapat
mencoba Resume kembali setelah pengirim tersedia. Kondisi offline atau
timeout tidak dianggap sebagai kegagalan permanen.

Jika sumber berubah sebelum file mendapat giliran, file tidak dikirim
sebagai versi yang berbeda dari penawaran awal. Pengguna diberi pilihan
`Skip` atau `Cancel Session`. Jika sumber terbukti hilang/berubah saat
validasi untuk melanjutkan file yang sebelumnya terputus, file menjadi
`Failed` dan dapat ditangani dengan `Retry`, `Skip`, atau
`Cancel Session`.

### 8.3 Session State

Status sesi yang digunakan pada MVP:

  -----------------------------------------------------------------------
  Status                              Arti
  ----------------------------------- -----------------------------------
  `AwaitingApproval`                  Penawaran sesi telah dikirim dan
                                      menunggu keputusan penerima.

  `Transferring`                      Sesi sedang berjalan atau antrean
                                      sedang dilanjutkan.

  `Paused`                            File aktif dihentikan sementara
                                      atas tindakan pengguna.

  `Interrupted`                       Sesi terhenti karena kondisi tak
                                      terduga dan dapat dipulihkan.

  `Completed`                         Antrean selesai diproses; file yang
                                      dilewati tetap tercatat sebagai
                                      `Skipped`.

  `Failed`                            File aktif gagal dan antrean
                                      berhenti sampai pengguna memilih
                                      tindakan.

  `Cancelled`                         Pengguna membatalkan seluruh sesi.

  `Rejected`                          Penerima menolak penawaran sesi.
  -----------------------------------------------------------------------

### 8.4 Transisi Session State

  -----------------------------------------------------------------------
  Status saat ini         Aksi/kondisi            Status berikutnya
  ----------------------- ----------------------- -----------------------
  `AwaitingApproval`      Penerima menerima       `Transferring`
                          penawaran dan transfer  
                          dimulai                 

  `AwaitingApproval`      Penerima menolak        `Rejected`
                          penawaran               

  `AwaitingApproval`      Sesi dibatalkan sebelum `Cancelled`
                          disetujui               

  `Transferring`          File aktif berhasil     `Paused`
                          di-pause                

  `Transferring`          Koneksi/app terputus    `Interrupted`
                          atau operasi timeout    

  `Transferring`          File aktif masuk        `Failed`
                          `Failed`                

  `Transferring`          Seluruh antrean selesai `Completed`
                          diproses                

  `Transferring`          Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Paused`                Resume berhasil         `Transferring`
                          dinegosiasikan          

  `Paused`                Koneksi/app terputus    `Interrupted`

  `Paused`                Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Interrupted`           Kedua peer tersedia dan `Transferring`
                          resume berhasil         
                          dinegosiasikan          

  `Interrupted`           Pengirim offline/tidak  Tetap `Interrupted`
                          tersedia atau negosiasi 
                          timeout                 

  `Interrupted`           Pengguna memilih Cancel `Cancelled`
                          Session                 

  `Failed`                Pengguna memilih Retry  `Transferring`
                          dan file berhasil       
                          melanjutkan proses      

  `Failed`                Pengguna memilih Skip   `Transferring`
                          dan antrean dilanjutkan 

  `Failed`                Pengguna memilih Cancel `Cancelled`
                          Session                 
  -----------------------------------------------------------------------

`PartiallyCompleted` bukan Session State. Istilah tersebut hanya boleh
digunakan sebagai ringkasan hasil, misalnya `2/3 file berhasil`, ketika
sebagian file `Completed` dan sebagian lainnya `Skipped`. Status sesi
tetap mengikuti lifecycle sebenarnya, misalnya `Completed` jika antrean
selesai setelah file yang gagal dilewati, atau `Cancelled` jika pengguna
membatalkan sesi.

### 8.5 Aturan Antrean dan Penanganan Failed

-   File dikirim satu per satu sesuai urutan antrean.
-   Jika satu file menjadi `Failed`, antrean berhenti. File berikutnya
    tetap `Pending` sampai file yang gagal ditangani.
-   Pada status `Failed`, penerima dapat memilih:
    -   `Retry`: validasi ulang dan lanjutkan file. Jika sebelumnya
        terjadi SHA-256 mismatch, mulai kembali dari offset `0`.
    -   `Skip`: ubah file menjadi `Skipped` dan lanjutkan antrean secara
        otomatis tanpa konfirmasi tambahan.
    -   `Cancel Session`: batalkan seluruh file yang belum selesai.
-   Jika file berhasil di-retry, antrean dilanjutkan ke file berikutnya
    setelah file tersebut selesai.
-   File yang sudah `Completed` tidak dikirim ulang dan tidak dihapus
    ketika sesi dibatalkan.

### 8.6 Otoritas Kontrol Transfer

Receiver menjadi pengendali lifecycle sesi dan tindakan pengguna.
Tindakan yang dikendalikan receiver meliputi:

-   `Accept` atau `Reject` penawaran.
-   `Pause` dan `Resume`.
-   `Retry` dan `Skip` untuk file `Failed`.
-   `Cancel Session`.

Sender bertugas menawarkan file, menyediakan data, memvalidasi file
sumber, dan merespons perintah receiver. Sender melaporkan jika sumber
hilang/berubah atau jika terjadi masalah di sisi pengirim. Kedua peer
tetap harus bertukar pesan protokol untuk menyepakati tindakan; sender
tidak memerlukan popup persetujuan manual tersendiri untuk Pause,
Resume, Retry, atau Cancel pada MVP.

### 8.7 Resume dan Pemulihan setelah Restart

-   Resume didukung lintas restart aplikasi dan dilakukan per file.
-   Receiver menjadi sumber kebenaran untuk offset terakhir yang telah
    tersimpan secara valid.
-   Receiver memulai permintaan Resume. Sender secara otomatis
    memvalidasi ketersediaan dan integritas file sumber, lalu menerima
    atau menolak permintaan melalui protokol.
-   Receiver memvalidasi checkpoint dan file `.part` lokal.
-   Kedua peer harus tersedia dan menyepakati offset yang sama sebelum
    transfer dilanjutkan.
-   Jika sender belum online, file dan sesi tetap `Interrupted`; file
    `.part` serta metadata resume tidak dihapus.
-   File yang sudah `Completed` tidak dikirim ulang. File yang belum
    dimulai tetap `Pending`.

Jika aplikasi penerima dijalankan kembali dan menemukan sesi yang belum
selesai, aplikasi memeriksa metadata lokal dan menampilkan popup
**Interrupted Transfers** sebagai tampilan pertama. Popup menampilkan
informasi sesi, progres file, dan ringkasan status. Pengguna dapat
memilih Resume atau Cancel Session. Popup hanya muncul jika memang ada
sesi yang perlu dipulihkan.

Contoh informasi yang ditampilkan:

-   Nama perangkat pengirim.
-   Nama file yang sedang diproses.
-   Progres terakhir, misalnya `450 MB / 1 GB (45%)`.
-   Status file: `Interrupted`.
-   Ringkasan file dalam sesi, misalnya `Completed`, `Interrupted`, dan
    `Pending`.

### 8.8 Cancel Session

`Cancel Session` membatalkan seluruh bagian sesi yang belum selesai,
bukan hanya file aktif.

-   File yang sudah `Completed` tetap utuh dan tidak dihapus.
-   File yang sedang `Transferring`, `Paused`, `Interrupted`,
    `Verifying`, `Failed`, atau `Pending` menjadi `Cancelled`.
-   File `.part` dan metadata resume untuk file yang belum selesai
    dihapus.
-   Sesi menjadi `Cancelled`.
-   Aplikasi menampilkan ringkasan file yang berhasil diselesaikan
    sebelum pembatalan.

Contoh: jika A dan B sudah `Completed`, C sedang `Transferring`, dan D
serta E masih `Pending`, setelah Cancel Session A dan B tetap
`Completed`, sedangkan C, D, dan E menjadi `Cancelled`. Session State
menjadi `Cancelled`; ringkasan hasil menunjukkan `2/5` file berhasil.

### 8.9 State Guard dan Validasi Operasi

Setiap operasi yang mengubah lifecycle atau memproses data wajib
memvalidasi state saat ini sebelum dijalankan. Jika state tidak sesuai,
tidak dikenal, atau transisi tidak diizinkan, operasi harus ditolak
tanpa mengubah data transfer.

Aturan minimum:

-   Pengiriman/penulisan chunk hanya boleh dilakukan saat file
    `Transferring`.
-   Pause hanya berlaku untuk file `Transferring` dan baru dianggap
    berhasil setelah chunk yang sedang berjalan diselesaikan serta pause
    dikonfirmasi melalui protokol.
-   Resume hanya boleh dimulai dari `Paused` atau `Interrupted`.
-   Retry hanya boleh dimulai dari `Failed`.
-   Verifikasi hanya boleh dilakukan saat file `Verifying`.
-   Finalisasi hanya boleh dilakukan saat file `Verifying` dan SHA-256
    cocok.
-   File `Completed`, `Skipped`, dan `Cancelled` tidak boleh diproses
    kembali dalam sesi yang sama.
-   Pembersihan file sementara dilakukan ketika Cancel Session atau
    ketika data terbukti tidak valid dan memang harus dibuang.
-   State yang tidak dikenal harus ditangani secara fail-closed: jangan
    menebak status atau menjalankan operasi.

### 8.10 Timeout dan Gangguan Jaringan

Timeout untuk operasi komunikasi pada MVP ditetapkan **20 detik**.
Timeout tetap didefinisikan secara terpisah per operasi, bukan memakai
satu variabel timeout global:

-   `OFFER_TIMEOUT = 20`
-   `ACK_TIMEOUT = 20`
-   `RESUME_TIMEOUT = 20`
-   `TCP_CONNECT_TIMEOUT = 20`

`ACK_TIMEOUT` berlaku untuk setiap chunk. Nilai-nilai tersebut memakai
satuan detik.

-   Tidak ada automatic retry atau backoff pada MVP.
-   Timeout atau hilangnya koneksi saat transfer berlangsung membuat
    file dan sesi menjadi `Interrupted`, bukan `Failed`.
-   Data `.part` dan metadata resume dipertahankan selama masih dapat
    dipulihkan.

------------------------------------------------------------------------

## 9. Desain Resume dan Integritas Data

### 9.1 Ukuran chunk dan mekanisme pengiriman

-   Ukuran chunk: **1 MiB (1.048.576 byte)**.
-   Mekanisme: **Stop-and-Wait**.
-   Pengirim mengirim satu chunk, lalu menunggu ACK dari penerima
    sebelum mengirim chunk berikutnya.
-   Penerima melakukan checkpoint setiap chunk.
-   Penerima mengirim ACK setelah data chunk ditulis ke file sementara
    dan checkpoint metadata diperbarui.

### 9.2 Validasi integritas

-   Algoritma integritas: SHA-256.
-   Hash dihitung secara streaming agar file tidak perlu dimuat
    seluruhnya ke RAM.
-   Hash sumber dihitung dan dicatat saat proses penawaran/awal
    transfer.
-   Setiap kali validasi sumber dilakukan, aplikasi memeriksa
    `file_size`, lalu `mtime_ns`, kemudian menghitung ulang SHA-256
    secara penuh dan membandingkannya dengan hash yang diharapkan.
-   Strategi tersebut juga digunakan ketika memvalidasi sumber sebelum
    transfer awal dan ketika memeriksa sumber untuk Resume/Retry.
-   Setelah seluruh file diterima, penerima menghitung SHA-256 dan
    membandingkannya dengan hash sumber.
-   File hanya difinalisasi jika hash cocok.

**Keputusan validasi sumber:** menggunakan pemeriksaan berurutan
`file_size` → `mtime_ns` → SHA-256 penuh pada setiap validasi.
Pemeriksaan metadata tidak menggantikan perhitungan hash. Perhitungan
hash penuh memberi pemeriksaan konsistensi yang lebih kuat, dengan
konsekuensi waktu validasi lebih lama untuk file besar.

### 9.3 Pemulihan checkpoint

-   Receiver menjadi sumber kebenaran untuk offset resume.
-   Ukuran file `.part` diperiksa terhadap checkpoint yang tersimpan.
-   Jika ukuran `.part` lebih besar daripada checkpoint, data ekstra
    dipotong kembali ke offset checkpoint.
-   Jika ukuran `.part` lebih kecil daripada checkpoint, kondisi
    dianggap tidak konsisten dan tidak boleh dilanjutkan secara membabi
    buta.
-   ACK yang hilang dapat menyebabkan pengirim mengirim ulang chunk.
    Penerima harus dapat mengenali chunk duplikat dan mengirim ulang ACK
    tanpa menulis data dua kali.

### 9.4 Urutan Durability Chunk dan Checkpoint

Urutan yang disepakati untuk setiap chunk:

1.  Receiver menulis payload chunk ke file `.part`.
2.  Receiver melakukan `flush()` dan `fsync()` pada file `.part` agar
    penulisan diteruskan ke media penyimpanan.
3.  Receiver memperbarui offset/checkpoint pada SQLite di dalam
    transaksi dan melakukan commit.
4.  Setelah kedua langkah penyimpanan berhasil, receiver mengirim `ACK`
    kepada sender.

Dengan urutan tersebut, ACK tidak dikirim sebelum data chunk dan
checkpoint-nya berhasil disimpan. Jika aplikasi berhenti sebelum commit
checkpoint, ukuran `.part` mungkin lebih besar daripada checkpoint dan
data ekstra dipotong ketika pemulihan. Jika checkpoint sudah di-commit
tetapi ACK hilang, sender mungkin mengirim ulang chunk; receiver harus
mengenali chunk duplikat dan mengirim ACK kembali tanpa menulis data dua
kali.

### 9.5 Rancangan Penyimpanan Metadata SQLite

Rancangan awal yang disepakati menggunakan dua tabel:

-   `transfers`: metadata dan status tingkat sesi, termasuk identitas
    peer, arah transfer, dan timestamp.
-   `transfer_files`: metadata dan status setiap file, termasuk ukuran,
    hash, offset/checkpoint, dan informasi resume.

Riwayat transfer merupakan hasil query/view dari kedua tabel tersebut,
bukan tabel riwayat terpisah. SQLite menyimpan metadata dan state;
konten file `.part` maupun file final tetap disimpan di filesystem.

Nama tabel dan pembagian tanggung jawab ini merupakan rancangan yang
disepakati. Daftar kolom final, constraint, index, aturan transaksi
selain checkpoint, dan kebijakan penghapusan metadata masih perlu
ditetapkan.

------------------------------------------------------------------------

## 10. Identitas dan Metadata Transfer

Identitas yang direncanakan:

-   `device_id`: UUID permanen yang dibuat sekali per instalasi aplikasi
    dan disimpan lokal.
-   `transfer_id`: UUID untuk satu sesi/batch transfer.
-   `file_id`: UUID unik untuk setiap file dalam sesi.

Metadata transfer setidaknya perlu menghubungkan:

-   `sender_device_id`
-   `receiver_device_id`
-   `transfer_id`
-   `file_id`
-   nama file
-   ukuran file
-   `mtime_ns`
-   SHA-256 sumber
-   offset yang telah diterima
-   status file

`device_id` berfungsi sebagai identitas perangkat, **bukan** sebagai
bukti autentikasi atau mekanisme keamanan. UUID dibuat sekali dan
disimpan lokal. Jika data identitas aplikasi hilang atau aplikasi
dipasang ulang sehingga UUID baru dibuat, sesi lama dianggap stale dan
tidak dapat dilanjutkan menggunakan identitas baru. File final yang
sudah selesai tetap berada di disk; transfer berikutnya dimulai sebagai
sesi baru. MVP tidak menyediakan mekanisme pemulihan identitas lama.

Pembagian tabel tingkat sesi dan file telah dirancang pada Bagian 9.5. Daftar kolom final serta constraint dan index masih belum ditetapkan.

------------------------------------------------------------------------

## 11. Protokol Aplikasi dan Protocol Framing

Nama berikut merupakan pesan tingkat aplikasi yang digunakan di atas
TCP, bukan fitur bawaan TCP:

  -----------------------------------------------------------------------
  Pesan                               Tujuan
  ----------------------------------- -----------------------------------
  `OFFER`                             Pengirim menawarkan sesi/file.

  `ACCEPT`                            Penerima menerima penawaran.

  `REJECT`                            Penerima menolak penawaran.

  `CHUNK`                             Pengirim mengirim data file.

  `ACK`                               Penerima mengonfirmasi chunk.

  `PAUSE`                             Meminta penghentian sementara.

  `PAUSE_ACK`                         Mengonfirmasi pause setelah chunk
                                      yang sedang berjalan diselesaikan.

  `RESUME`                            Penerima meminta pemulihan
                                      transfer.

  `RESUME_ACCEPT`                     Pengirim menerima resume dan
                                      mengonfirmasi offset yang
                                      disepakati.

  `RESUME_REJECT`                     Pengirim menolak resume beserta
                                      alasan penolakan.

  `CANCEL`                            Mengirim permintaan pembatalan
                                      sesi.

  `COMPLETE`                          Pengirim memberi tahu bahwa seluruh
                                      data file telah dikirim.

  `COMPLETE_ACK`                      Penerima mengonfirmasi verifikasi
                                      dan finalisasi.
  -----------------------------------------------------------------------

### 11.1 Struktur Framing TCP

TCP merupakan byte stream, sehingga aplikasi menentukan framing pesan
sendiri. Format yang digunakan adalah **Length Prefix + JSON Header +
Binary Payload**:

1.  **Length Prefix** menyatakan panjang JSON Header dalam byte. Bagian
    ini tidak menyatakan ukuran file atau mengidentifikasi file.
2.  **JSON Header** menyatakan jenis pesan dan metadata/konteks yang
    diperlukan, misalnya `type`, `transfer_id`, `file_id`, `offset`, dan
    `payload_size`.
3.  **Binary Payload** membawa data file aktual untuk pesan `CHUNK`.
    Pesan kontrol dapat tidak memiliki payload.

Ketiga bagian memiliki fungsi berbeda dan bukan lapisan verifikasi
bertingkat.

### 11.2 Batas Ukuran dan Representasi

-   Length Prefix: integer 4 byte dengan urutan byte **big-endian**.
-   JSON Header: maksimal **32 KiB (32.768 byte)**.
-   Binary Payload: maksimal **1 MiB (1.048.576 byte)** per pesan.
-   Ukuran chunk transfer tetap 1 MiB; chunk terakhir dapat lebih kecil.
-   `offset` dan `payload_size` menggunakan integer dengan satuan byte,
    bukan floating point atau MiB.
-   `file_id` mengidentifikasi file, sedangkan `offset` menentukan
    posisi byte chunk dalam file. Nomor urut chunk terpisah tidak
    diperlukan.
-   Penerima harus membaca tepat sejumlah byte yang ditentukan oleh
    framing; implementasi tidak boleh menganggap satu pemanggilan
    `recv()` selalu mengembalikan seluruh bagian pesan.

Pembacaan dan pemrosesan pesan dilakukan berurutan: Length Prefix, JSON
Header, lalu Binary Payload jika ada, baru kemudian pesan berikutnya.
Pengiriman file memakai Stop-and-Wait: satu chunk dikirim, penerima
menulis data dan memperbarui checkpoint, lalu mengirim ACK sebelum
pengirim mengirim chunk berikutnya. File tidak dimuat seluruhnya ke RAM;
data diproses per chunk.

### 11.3 Protocol Versioning

Setiap JSON Header membawa field `protocol_version` dengan nilai tetap
`1` untuk MVP.

-   Tidak ada version negotiation.
-   Tidak ada backward compatibility.
-   Jika versi tidak cocok, koneksi ditolak.
-   Tidak diperlukan sistem migrasi atau dukungan beberapa versi pada
    MVP.

### 11.4 Validasi JSON Header

-   JSON harus valid dan hasil parsing harus berupa object.
-   `protocol_version` wajib berupa integer dan harus bernilai `1`.
-   `type` wajib berupa string dan harus termasuk jenis pesan yang
    dikenal.
-   Field wajib dan tipe datanya divalidasi sesuai jenis pesan; tidak
    semua jenis pesan membutuhkan field yang sama.
-   `transfer_id` dan `file_id` divalidasi sebagai UUID pada pesan yang
    memang memerlukan identitas sesi atau file tersebut.
-   `offset` wajib integer dan tidak boleh negatif pada pesan yang
    menggunakannya.
-   `payload_size` wajib integer dan berada pada rentang 0 sampai 1 MiB
    pada pesan yang menggunakannya. Nilainya harus sesuai dengan jumlah
    byte payload yang dibaca.
-   Field tambahan yang tidak dikenal diterima tetapi diabaikan selama
    seluruh validasi yang diwajibkan tetap lolos.
-   Field wajib yang hilang, tipe data salah, JSON tidak valid, atau
    jenis pesan tidak dikenal menyebabkan pesan ditolak.
-   Versi protokol tidak cocok menyebabkan koneksi ditolak.
-   Ukuran header atau payload yang melampaui batas menyebabkan koneksi
    ditutup.
-   Pesan tidak valid tidak boleh mengubah state transfer atau menulis
    data ke disk.

### 11.5 Resume Negotiation

Receiver memulai proses Resume dan menjadi sumber kebenaran untuk offset
terakhir yang tersimpan secara valid. Pesan `RESUME` membawa informasi
identitas dan posisi yang diperlukan, sekurang-kurangnya:

-   `sender_device_id`
-   `receiver_device_id`
-   `transfer_id`
-   `file_id`
-   `receiver_offset`
-   `expected_sha256`

Sender memeriksa kecocokan identitas/sesi/file serta ketersediaan dan
integritas file sumber. Receiver secara terpisah memvalidasi checkpoint
dan file `.part` lokal. Resume hanya dilanjutkan jika kedua peer
tersedia, pemeriksaan berhasil, dan kedua pihak menyepakati offset yang
sama.

Jika diterima, sender mengirim `RESUME_ACCEPT` dengan offset yang
dikonfirmasi. Jika ditolak, `RESUME_REJECT` menggunakan reason code:

-   `SOURCE_MISSING`: file sumber tidak tersedia.
-   `SOURCE_CHANGED`: file sumber berubah dari versi yang ditawarkan.
-   `SESSION_MISMATCH`: identitas atau metadata sesi/file tidak cocok.

Jika sender offline atau negosiasi mengalami timeout, file tetap
`Interrupted`; kondisi tersebut bukan penolakan permanen dan data
sementara dipertahankan. Jika sender tersedia tetapi sumber terbukti
hilang/berubah atau checkpoint lokal terbukti tidak valid, file menjadi
`Failed` sesuai aturan lifecycle.

------------------------------------------------------------------------

## 12. Riwayat Transfer

-   Metadata riwayat disimpan menggunakan SQLite secara lokal pada
    masing-masing perangkat.
-   Riwayat pengiriman dan penerimaan ditampilkan sebagai tampilan
    terpisah.
-   Riwayat bersifat global pada perangkat, bukan dipisahkan per peer.
-   Data riwayat minimal:
    -   nama file
    -   ekstensi
    -   ukuran
    -   waktu transfer
    -   nama peer
    -   arah transfer (pengirim/penerima)
    -   status: `Completed`, `Failed`, `Cancelled`, atau `Skipped`
-   Contoh lokasi database: `data/history.db`.

Riwayat ditampilkan dari data pada tabel `transfers` dan
`transfer_files` sebagaimana dijelaskan pada Bagian 9.5. Riwayat tidak
dihapus otomatis berdasarkan umur atau jumlah record; pengguna dapat\ menghapus metadata secara manual. Penghapusan metadata riwayat tidak
 boleh menghapus file final yang sudah diterima. Aturan penghapusan
 record yang masih aktif atau dapat di-resume masih perlu diputuskan.

------------------------------------------------------------------------

## 13. Keamanan

Baseline keamanan MVP menggunakan pendekatan sederhana berikut:

-   Tidak ada sistem pairing khusus.
-   Receiver wajib menyetujui setiap pesan/penawaran `OFFER` sebelum
    transfer dimulai.
-   UUID perangkat hanya berfungsi sebagai identitas, bukan autentikasi.
-   Koneksi TCP tidak diwajibkan terenkripsi pada baseline MVP.
-   Semua pesan harus divalidasi berdasarkan struktur, tipe, dan batas
    ukuran yang ditetapkan pada Bagian 11.
-   Nama file dan path tujuan harus divalidasi untuk mencegah path
    traversal.
-   Akses file sumber sender dibatasi oleh allowlist.
-   Pesan atau koneksi yang tidak valid ditolak sesuai aturan protokol.

TLS melalui modul standar Python `ssl` boleh dipertimbangkan hanya jika
konfigurasi dan implementasinya ringan serta tidak menambah beban
signifikan pada waktu pengembangan. Tidak ada kewajiban membuat sistem
sertifikat, pairing, atau manajemen identitas yang kompleks. Jika TLS
menambah pekerjaan yang berarti, TLS tidak dimasukkan ke MVP.

Jika TLS digunakan tanpa verifikasi sertifikat peer, TLS hanya memberi
enkripsi koneksi dan tidak membuktikan identitas peer. Implementasi
tidak boleh mengklaim autentikasi peer hanya berdasarkan UUID, discovery
LAN, atau enkripsi tanpa verifikasi identitas.

------------------------------------------------------------------------

## 14. Daftar Topik yang Belum Selesai Dibahas

Bagian ini membedakan keputusan yang sudah disepakati dari detail yang
belum dibahas atau belum dikunci. Detail yang belum dikunci tidak boleh
dianggap sebagai spesifikasi final.

### 14.1 Detail implementasi yang masih perlu diputuskan

1.  **Database SQLite**
    -   Daftar kolom final untuk tabel `transfers` dan `transfer_files`.
    -   Primary key, foreign key, unique constraint, dan index.
    -   Aturan transaksi untuk perubahan state selain checkpoint.
    -   Kebijakan penghapusan metadata, khususnya ketika sesi masih
        aktif, `Interrupted`, atau masih dapat di-resume.
    -   Retensi riwayat dan perilaku penghapusan record. Keputusan yang
        sudah dibahas: riwayat tidak dihapus otomatis berdasarkan
        umur/jumlah; penghapusan manual tidak boleh menghapus file final
        yang sudah diterima.
    -   Pengaturan SQLite seperti `journal_mode=WAL` dan
        `synchronous=FULL` masih berupa rekomendasi teknis, belum
        menjadi keputusan final.
2.  **Detail validasi dan batas datagram UDP Discovery**
    -   Batas ukuran datagram UDP yang diterima.
    -   Detail validasi format `device_name` dan perilaku untuk setiap
        jenis datagram malformed.
3.  **Detail pesan protokol aplikasi**
    -   Daftar field wajib dan opsional untuk setiap jenis pesan
        (`OFFER`, `ACCEPT`, `REJECT`, `CHUNK`, `ACK`, `PAUSE`,
        `PAUSE_ACK`, `RESUME`, `RESUME_ACCEPT`, `RESUME_REJECT`,
        `CANCEL`, `COMPLETE`, `COMPLETE_ACK`).
    -   Format payload kontrol, reason code penolakan/kegagalan, dan
        aturan respons untuk pesan yang datang pada state tidak sesuai.
    -   Struktur `OFFER` untuk beberapa file dalam satu sesi dan batas
        jumlah file/ukuran metadata penawaran.
4.  **Perilaku file dan filesystem**
    -   Aturan sanitasi nama file dan penanganan nama/path yang tidak
        valid pada Windows maupun Linux.
    -   Pola penamaan hasil pilihan `Rename` ketika terjadi konflik
        nama.
    -   Detail atomisitas finalisasi file dan implementasi aman untuk
        `Overwrite` agar file lama tetap utuh jika finalisasi gagal.
    -   Perilaku ketika ruang disk tidak cukup atau media penyimpanan
        terlepas.
5.  **Keamanan**
    -   Keputusan akhir apakah TLS masuk MVP atau tidak. Baseline saat
        ini tetap tidak mewajibkan TLS.
    -   Jika TLS dipilih: bagaimana peer memverifikasi identitas
        sertifikat. TLS tanpa verifikasi identitas hanya memberi
        enkripsi, bukan autentikasi peer.
    -   Batasan firewall dan validasi koneksi masuk yang akan
        diterapkan.
6.  **Pengalaman pengguna dan konfigurasi**
    -   Alur UI rinci untuk memilih peer, meninjau daftar file, menerima
        penawaran, memilih konflik nama, dan melihat riwayat.
    -   Pengelolaan direktori allowlist pengirim.
    -   Pengaturan nama perangkat yang ditampilkan saat discovery.
    -   Pengaturan jaringan yang perlu tersedia bagi pengguna, jika ada.

### 14.2 Keputusan yang sudah dibahas dan disepakati

-   Model Push Transfer, satu sesi aktif, dan pengiriman file berurutan.
-   Receiver mengendalikan lifecycle sesi.
-   State file/session, Retry, Skip, Cancel Session, dan Resume.
-   TCP framing, batas ukuran header/payload, protocol version 1, serta
    validasi JSON Header.
-   Chunk 1 MiB dengan Stop-and-Wait.
-   Urutan durability: tulis `.part` → `flush()`/`fsync()` → commit
    checkpoint SQLite → ACK.
-   Rancangan dua tabel SQLite: `transfers` dan `transfer_files`;
    riwayat merupakan query/view, bukan tabel terpisah.
-   Validasi sumber Opsi A: periksa `file_size`, `mtime_ns`, lalu hitung
    ulang SHA-256 penuh pada setiap validasi.
-   Discovery menggunakan UDP directed broadcast per interface IPv4
    aktif yang memenuhi syarat, dengan port tetap `38470`; interface
    Ethernet dan Wi-Fi diproses bersamaan jika keduanya aktif.
-   Enumerasi interface menggunakan `psutil`, perhitungan broadcast
    menggunakan `ipaddress`, dan komunikasi datagram menggunakan
    `socket`.
-   Format `DISCOVER` dan `ANNOUNCE` mengikuti JSON yang ditetapkan pada
    Bagian 4.4. `ANNOUNCE` dikirim unicast ke IP:port sumber `DISCOVER`;
    IP tidak menjadi field payload.
-   TCP listener menggunakan port tetap `38471` dan bind `0.0.0.0`.
    Konflik port menghasilkan error, bukan pemilihan port acak.
-   Ketika sesi aktif, listener tetap tersedia tetapi menolak `OFFER`
    baru dengan `BUSY`; pesan tidak valid tidak mengubah state transfer.
-   Cakupan jaringan Ethernet dan Wi-Fi adalah subnet lokal yang
    mengizinkan komunikasi peer-to-peer. Persyaratan penggunaan Ethernet
    berasal dari instruksi tugas.

------------------------------------------------------------------------

## 15. Catatan Status Dokumen

Dokumen ini berisi persyaratan aplikasi DirectP2P, keputusan desain
MVP yang telah disepakati, serta detail spesifikasi teknis yang masih
perlu diputuskan. Pembagian tugas, alur kerja tim, dan rencana pengujian
berada di dokumen terpisah.

Dokumen ini **bukan** bukti bahwa fitur sudah diimplementasikan.
Keputusan desain yang tercantum sebagai kesepakatan merupakan spesifikasi
MVP; bagian yang tercantum pada Daftar Topik yang Belum Selesai Dibahas
masih memerlukan pembahasan sebelum implementasi terkait dianggap final.
