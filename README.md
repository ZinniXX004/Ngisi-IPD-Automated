# Ngisi IPD Automated

Capek ngisi kuesioner IPD satu per satu tiap akhir semester? Aplikasi ini bantu kamu ngisi IPD mata kuliah dan IPD dosen di [SIAKAD ITS](https://akademik.its.ac.id) dari satu jendela. Kamu tetap yang nentuin nilainya, aplikasinya yang ngurus klik-kliknya.

![Demo aplikasi: baca daftar IPD, beri nilai dan komentar, lalu kirim](docs/screenshots/demo.gif)

_Semua nama mata kuliah dan dosen di gambar cuma contoh, bukan data asli._

## Baca ini dulu sebelum pakai

Aplikasinya gampang dipakai, tapi ada konsekuensinya. Tolong dibaca sebentar ya.

- **Nggak bisa di-undo.** Kalau **Kunci permanen** nyala (bawaannya nyala), jawaban yang sudah terkirim nggak bisa kamu ubah lagi. Cek ringkasannya dulu sebelum klik Kirim.
- **Satu IPD, satu nilai.** Semua pertanyaan di satu kuesioner diisi angka yang sama. Kalau kamu mau jawaban beda per pertanyaan, isi manual di SIAKAD.
- **Jawabanmu beneran dibaca.** ITS pakai IPD sebagai [masukan buat dosen dan kurikulum](https://www.its.ac.id/kpm/wp-content/uploads/sites/93/2020/03/Edaran-WR1-ttg-Pengisian-IPD.pdf). Kalau semua dikasih 4 tanpa mikir, dosen yang bagus dan yang perlu dibenahi jadi kelihatan sama. Isi sesuai pengalamanmu.
- **Ini bukan aplikasi resmi ITS.** Belum ada kepastian soal boleh atau nggaknya ngisi IPD pakai alat bantu begini. Kalau ragu, tanya dulu ke departemenmu. Risikonya kamu tanggung sendiri.
- **Cookie itu kunci akunmu.** Siapa pun yang pegang cookie-mu bisa masuk ke SIAKAD sebagai kamu selama sesinya masih aktif. Jangan kirim ke siapa pun, jangan ikut ke-screenshot. Kalau telanjur bocor, langsung logout dari SIAKAD.
- **Bisa diblokir sementara.** Kalau request-nya terlalu cepat, SIAKAD bisa menganggap kamu bot. Naikkan **Jeda** ke 1.0 sampai 1.5 detik kalau kejadian.
- **"Terkirim" belum tentu tersimpan.** Artinya SIAKAD menerima request-nya tanpa error. Klik **Cek ulang** setelahnya, dan pastikan statusnya jadi **Sudah terisi**.
- **Bisa rusak sewaktu-waktu.** Kalau tampilan SIAKAD berubah, aplikasi ini bisa gagal baca halamannya sampai di-update.

## Yang bisa dilakukan

- Lihat semua mata kuliah dan dosen dalam satu daftar, lengkap dengan statusnya.
- Kasih nilai 1 sampai 4 dan komentar yang beda-beda buat tiap mata kuliah dan tiap dosen.
- Pilih mana yang mau dikirim. Yang nggak dicentang nggak akan disentuh.
- Isi sekaligus kalau nilainya memang sama: atur di baris atas, lalu klik **Terapkan ke yang dicentang**.
- Cek ringkasan lengkap sebelum kirim, lihat progress-nya, dan hentikan kapan saja.
- Kalau ada satu yang gagal, sisanya tetap jalan. Yang gagal tinggal dikirim ulang.
- Jalan tanpa `pip install` apa pun, cukup Python. Ada mode terminal (CLI) juga.

![Daftar IPD dengan nilai, komentar, dan status per baris](docs/screenshots/daftar-ipd.png)

## Cara pakai

### 1. Buka aplikasinya

Kamu butuh Python 3.10 ke atas.

- **Windows:** klik dua kali `run_gui.bat`, atau jalankan `python gui_app.py`.
- **macOS / Linux:** jalankan `./run_gui.sh`, atau `python3 gui_app.py`.
- **Punya file `.exe`-nya?** Langsung buka `ITS-IPD-Auto-Submit.exe`, nggak perlu instal Python.

Windows SmartScreen mungkin kasih peringatan waktu kamu buka `.exe`, karena file-nya nggak punya sertifikat berbayar. Kalau kamu build sendiri atau percaya sumbernya, pilih **More info** lalu **Run anyway**. Kalau nggak yakin, jalankan dari source saja.

### 2. Ambil cookie

1. Login ke `https://akademik.its.ac.id/home.php` pakai MyITS SSO.
2. Tekan `F12`, buka tab **Network**, lalu tekan `F5`.
3. Klik `home.php`, cari **Request Headers**, lalu salin seluruh isi baris `Cookie`. Pastikan ada `PHPSESSID`, `BIGipServerpool_akademik.its.ac.id`, dan semua yang depannya `TS`.

Langkah yang sama ada di tab **Panduan Ambil Cookie** di dalam aplikasi.

### 3. Baca daftarnya

Klik **Tempel**, lalu **1. Cek Sesi & Daftar IPD**. Langkah ini cuma membaca, belum ada yang dikirim.

### 4. Kasih nilai, lalu kirim

Klik kotak 1 sampai 4 di tiap baris: 1 paling rendah, 4 paling tinggi. Tulis komentar kalau mau, lalu klik **2. Kirim**. Kamu bakal lihat ringkasan ini dulu:

![Ringkasan sebelum kirim: tiap IPD dengan nilai dan komentarnya](docs/screenshots/konfirmasi.png)

### 5. Kirim sekali lagi buat dosennya

SIAKAD biasanya baru memunculkan daftar dosen setelah IPD mata kuliahnya tersimpan. Jadi setelah kiriman pertama, dosennya muncul dengan status **Baru muncul**. Kasih nilai, lalu klik **Kirim** lagi.

Mau sekali jalan? Nyalakan **Dosen baru langsung diisi**. Dosen yang baru muncul langsung dapat nilai dan komentar dari baris atas, tanpa sempat kamu cek dulu.

## Kalau ada error

| Kode                                     | Artinya                      | Coba ini                                                                   |
| ---------------------------------------- | ---------------------------- | -------------------------------------------------------------------------- |
| `ERR_SESSION`                            | Sesi login habis             | Login lagi, salin cookie yang baru                                         |
| `ERR_WAF_BLOCKED`                        | SIAKAD mengira kamu bot      | Buka SIAKAD di browser, tekan `F5`, salin ulang semua cookie, naikkan jeda |
| `ERR_NETWORK_TIMEOUT`, `ERR_NETWORK_DNS` | Koneksi bermasalah           | Cek internet, VPN, atau firewall                                           |
| `ERR_TLS_CERT`                           | Sertifikat HTTPS gagal dicek | Pastikan jam komputermu benar dan antivirus nggak memblokir                |

Detail lengkapnya ada di tombol **Detail & Solusi** dan tab **Log Aktivitas**. Isi cookie disensor di log maupun laporan error.

## Mode CLI

Salin `settings.example.py` jadi `settings.py` (atau `.env.example` jadi `.env`), isi `COOKIE`, lalu:

```powershell
python auto_fill.py --dry-run
python auto_fill.py
```

**Hati-hati:** mode CLI memberi satu nilai dan satu komentar yang sama ke semua mata kuliah dan dosen, dan nggak nanya konfirmasi dulu. Kalau mau nilai yang beda-beda, pakai aplikasi desktopnya.

| Flag                      | Fungsi                                                           | Default         |
| ------------------------- | ---------------------------------------------------------------- | --------------- |
| `--dry-run`               | Cek sesi dan status saja, nggak kirim apa pun                    | `False`         |
| `--rating {1,2,3,4}`      | Nilai untuk semua IPD                                            | `4`             |
| `--comment TEXT`          | Komentar untuk semua IPD                                         | `""`            |
| `--draft`                 | Kirim tanpa kunci permanen (`chkPermanent=1` nggak ikut dikirim) | `False`         |
| `--only {all,mk,dosen}`   | Pilih mata kuliah saja, dosen saja, atau semua                   | `all`           |
| `--delay SECONDS`         | Jeda antar kiriman                                               | `0.5`           |
| `--timeout SECONDS`       | Batas tunggu tiap request                                        | `20`            |
| `--cookie-file PATH`      | Baca cookie dari file teks                                       | -               |
| `--settings PATH`         | Lokasi lain untuk `settings.py`                                  | `./settings.py` |
| `--semester-term {1,2,3}` | Paksa semester (1=Gasal, 2=Genap, 3=Pendek)                      | Auto            |
| `--tahun-ajaran YYYY`     | Paksa tahun ajaran                                               | Auto            |
| `--proxy URL`             | Lewat proxy HTTP/HTTPS                                           | -               |
| `--debug`                 | Tampilkan info halaman buat cari masalah, tanpa cookie           | `False`         |

`settings.py`, `.env`, dan `cookie.txt` sudah masuk `.gitignore`, jadi cookie-mu nggak ikut ke-commit. Aplikasi desktopnya nggak menulis cookie ke disk sama sekali.

## Build `.exe` sendiri

```powershell
pip install pyinstaller
.\build_exe.bat
```

Hasilnya ada di `dist\ITS-IPD-Auto-Submit.exe`. Untuk macOS/Linux ada `./build_exe.sh`.

Habis ganti kode, build ulang ya. `run_gui.bat` selalu buka `.exe` di folder ini kalau ada, jadi bisa saja yang kebuka versi lama.

## Tes

```powershell
python -m unittest discover -s tests -v
```

Tesnya jalan ke server tiruan di komputermu sendiri, nggak pernah menyentuh SIAKAD.

## Terima kasih

Aplikasi ini nggak bakal ada tanpa **[HyggeHalcyon/ITS-IPD-Auto-Submit](https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit)**. Cara ngobrol dengan SIAKAD (`home.php`, `ipd_kuesionermk.php`, `ipd_kuesionerdosen.php`) dan ide menyertakan sertifikat Sectigo OV R36 semuanya berawal dari sana. Terima kasih banyak buat HyggeHalcyon dan semua kontributornya yang sudah membagikan hasil kerjanya. Kalau aplikasi ini kepakai, mampir dan kasih star ke repo mereka juga ya.
