# ITS IPD Auto-Submitter

Aplikasi desktop (Tkinter) dan CLI untuk mengisi kuesioner IPD Mata Kuliah dan IPD Dosen di [SIAKAD ITS](https://akademik.its.ac.id) menggunakan sesi cookie browser masing-masing pengguna.

Aplikasi ini memakai Python standard library saja (tanpa `pip install` saat runtime) dan dapat dijalankan lewat file `.exe` Windows, script `.bat`/`.sh`, atau CLI.

## Referensi

Alur HTTP SIAKAD ITS (`home.php`, `ipd_kuesionermk.php`, `ipd_kuesionerdosen.php`) serta penyertaan intermediate CA Sectigo OV R36 merujuk pada [HyggeHalcyon/ITS-IPD-Auto-Submit](https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit).

## Yang dikerjakan aplikasi ini

- Menyediakan antarmuka desktop Tkinter bertema 8-bit dengan panduan ambil cookie di dalam aplikasi, tombol buka SIAKAD ITS, input cookie tersembunyi, jeda animasi (`Animasi: ON/OFF`), mode Dry-Run, dialog konfirmasi sebelum submit permanen, dan tombol Hentikan.
- Memverifikasi sesi dan mendeteksi periode semester (`Gasal`, `Genap`, `Pendek`) serta tahun ajaran secara otomatis dari `home.php`.
- Mengisi kuesioner IPD Mata Kuliah dan IPD Dosen dengan deteksi dinamis field radio `MK1..MKn` dan `DO1..DOn` (fallback `1..10`) serta auto-decode entitas HTML (`&amp;`) pada tautan dosen.
- Mengisolasi kegagalan per mata kuliah atau dosen, mengklasifikasikan gangguan jaringan/TLS/WAF ke kode error yang jelas beserta saran perbaikan, dan menyensor token cookie (`<REDACTED>`) pada log maupun crash report.
- Menyimpan cookie hanya di memori selama GUI berjalan; `settings.py`, `.env`, `cookie.txt`, dan `error_report.log` dikecualikan di `.gitignore` serta tidak dibundel ke `.exe`.

## Cara pakai

### 1. Menjalankan `.exe` di Windows (tanpa instal Python)

1. Jalankan `ITS-IPD-Auto-Submit.exe`.
2. Ikuti langkah pada tab Panduan Ambil Cookie: login ke `https://akademik.its.ac.id/home.php` dengan MyITS SSO, tekan `F12`, buka tab Network, tekan `F5`, klik `home.php`, lalu salin seluruh nilai header `Cookie` pada Request Headers (sertakan `PHPSESSID`, `BIGipServerpool_akademik.its.ac.id`, dan semua cookie `TS*`).
3. Tempel cookie, klik `1. Cek Sesi & Daftar IPD (Dry-Run)` untuk memeriksa daftar mata kuliah, lalu klik `2. Mulai Submit IPD`.

Catatan SmartScreen: executable PyInstaller lokal belum memiliki sertifikat code-signing berbayar, sehingga Windows SmartScreen dapat menampilkan peringatan. Pilih More info lalu Run anyway, atau jalankan dari source lewat opsi di bawah.

### 2. Menjalankan GUI dari source (Windows, macOS, Linux)

Membutuhkan Python 3.10+ tanpa instalasi paket tambahan:

- Windows: klik ganda `run_gui.bat` atau jalankan `python gui_app.py`.
- macOS / Linux: jalankan `./run_gui.sh` atau `python3 gui_app.py`.

### 3. Mode CLI (`auto_fill.py`)

Salin `settings.example.py` menjadi `settings.py` (atau `.env.example` menjadi `.env`), isi `COOKIE`, lalu uji dengan dry-run sebelum submit:

```powershell
python auto_fill.py --dry-run
python auto_fill.py
```

| Flag | Fungsi | Default |
|---|---|---|
| `--dry-run` | Memeriksa sesi dan status form tanpa mengirim POST submit | `False` |
| `--rating {1,2,3,4}` | Skor penilaian (1 = Sangat Tidak Setuju sampai 4 = Sangat Setuju) | `4` |
| `--comment TEXT` | Isi field `txtKomentar` | `""` |
| `--draft` | Tidak mengirim `chkPermanent=1` | `False` |
| `--only {all,mk,dosen}` | Membatasi pengisian ke mata kuliah, dosen, atau keduanya | `all` |
| `--delay SECONDS` | Jeda antar request submit | `0.5` |
| `--cookie-file PATH` | Membaca header Cookie dari file teks | - |
| `--settings PATH` | Path kustom ke `settings.py` | `./settings.py` |
| `--semester-term {1,2,3}` | Override manual `semesterTerm` (1=Gasal, 2=Genap, 3=Pendek) | Auto |
| `--tahun-ajaran YYYY` | Override manual `thnAjaran` | Auto |
| `--debug` | Menampilkan diagnostik URL, title, dan cuplikan halaman tanpa cookie | `False` |

## Build `.exe` sendiri

Hanya membutuhkan `pyinstaller` di mesin build:

```powershell
pip install pyinstaller
.\build_exe.bat
```

Output build berada di `dist\ITS-IPD-Auto-Submit.exe`. Untuk macOS/Linux tersedia `./build_exe.sh`.

## Pengujian

```powershell
python -m unittest discover -s tests -v
```
