# Ngisi IPD Automated

Tired of filling in IPD questionnaires one by one at the end of every semester? This app helps you fill in the course and lecturer IPD on [SIAKAD ITS](https://akademik.its.ac.id) from a single window. You still pick the scores, the app just does the clicking.

![App demo: read the IPD list, set scores and comments, then send](docs/screenshots/demo.gif)

_All course and lecturer names in the pictures are made up._

The app itself is in Indonesian, so button names below are written the way you'll see them, with a translation where it helps.

> **IPD** is the lecturer and course evaluation survey that ITS students fill in each semester. **SIAKAD** is the ITS academic information system.

## Read this before you use it

The app is easy to use, but using it has consequences. Please take a minute to read these.

- **There's no undo.** While **Kunci permanen** (permanent lock) is on, and it's on by default, you can't change an answer once it's sent. Check the summary before you hit send.
- **One questionnaire, one score.** Every question in a questionnaire gets the same number. If you want different answers per question, fill it in by hand on SIAKAD.
- **Your answers actually matter.** ITS uses IPD as [feedback on lecturers and the curriculum](https://www.its.ac.id/kpm/wp-content/uploads/sites/93/2020/03/Edaran-WR1-ttg-Pengisian-IPD.pdf). If everyone gets a 4 without a second thought, great lecturers and struggling ones look the same. Answer based on your real experience.
- **This isn't an official ITS app.** We don't know for sure whether filling in IPD with a tool like this is allowed. If you're unsure, ask your department first. You use it at your own risk.
- **Your cookie is the key to your account.** Anyone who has it can get into SIAKAD as you while the session is active. Don't send it to anyone and keep it out of screenshots. If it leaks, log out of SIAKAD right away.
- **You can get blocked for a while.** Send requests too fast and SIAKAD may think you're a bot. If that happens, raise **Jeda** (delay) to 1.0 to 1.5 seconds.
- **"Terkirim" (sent) doesn't always mean saved.** It means SIAKAD accepted the request without an error. Click **Cek ulang** (check again) afterwards and make sure the status says **Sudah terisi** (already filled in).
- **It can break at any time.** If SIAKAD changes its pages, the app may not be able to read them until it's updated.

## What it can do

- Show all your courses and lecturers in one list, each with its status.
- Give every course and every lecturer its own score from 1 to 4 and its own comment.
- Send only what you pick. Anything unchecked is left alone.
- Fill in many at once when the score really is the same: set it in the top row, then click **Terapkan ke yang dicentang** (apply to checked items).
- Show a full summary before sending, track progress, and stop whenever you want.
- Keep going if one item fails. You can resend just the ones that failed.
- Run without any `pip install`, plain Python is enough. There's a command line mode too.

![IPD list with a score, comment, and status on every row](docs/screenshots/daftar-ipd.png)

## How to use it

### 1. Open the app

You need Python 3.10 or newer.

- **Windows:** double-click `run_gui.bat`, or run `python gui_app.py`.
- **macOS / Linux:** run `./run_gui.sh`, or `python3 gui_app.py`.
- **Got the `.exe`?** Just open `ITS-IPD-Auto-Submit.exe`, no Python needed.

Windows SmartScreen may warn you about the `.exe` because it isn't signed with a paid certificate. If you built it yourself or trust where it came from, choose **More info**, then **Run anyway**. If you're not sure, run it from source instead.

### 2. Grab your cookie

1. Log in to `https://akademik.its.ac.id/home.php` with MyITS SSO.
2. Press `F12`, open the **Network** tab, then press `F5`.
3. Click `home.php`, find **Request Headers**, and copy the whole value of the `Cookie` line. Make sure it includes `PHPSESSID`, `BIGipServerpool_akademik.its.ac.id`, and everything that starts with `TS`.

The same steps are in the **Panduan Ambil Cookie** (cookie guide) tab inside the app.

### 3. Read the list

Click **Tempel** (paste), then **1. Cek Sesi & Daftar IPD** (check session and IPD list). This only reads. Nothing is sent yet.

### 4. Set your scores and send

Click a box from 1 to 4 on each row: 1 is the lowest, 4 is the highest. Add a comment if you like, then click **2. Kirim** (send). You'll see this summary first:

![Summary before sending: each IPD with its score and comment](docs/screenshots/konfirmasi.png)

### 5. Send once more for the lecturers

SIAKAD usually lists the lecturers only after the course IPD is saved. So after your first send, they show up with the status **Baru muncul** (just appeared). Score them, then click **Kirim** again.

Want to do it all in one go? Turn on **Dosen baru langsung diisi** (fill in new lecturers right away). Lecturers that just appeared get the score and comment from the top row, without a chance for you to check them first.

## When something goes wrong

| Code                                     | What it means                      | Try this                                                                             |
| ---------------------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------ |
| `ERR_SESSION`                            | Your login session expired         | Log in again and copy a fresh cookie                                                 |
| `ERR_WAF_BLOCKED`                        | SIAKAD thinks you're a bot         | Open SIAKAD in your browser, press `F5`, copy all cookies again, and raise the delay |
| `ERR_NETWORK_TIMEOUT`, `ERR_NETWORK_DNS` | Connection trouble                 | Check your internet, VPN, or firewall                                                |
| `ERR_TLS_CERT`                           | The HTTPS certificate check failed | Make sure your computer's clock is right and your antivirus isn't blocking it        |

For the full story, click **Detail & Solusi** (details and fixes) or open the **Log Aktivitas** (activity log) tab. Cookie values are hidden in logs and error reports.

## Command line mode

Copy `settings.example.py` to `settings.py` (or `.env.example` to `.env`), fill in your cookie, then run:

```powershell
python auto_fill.py --dry-run
python auto_fill.py
```

**Careful:** this mode gives every course and lecturer the same score and comment, and it doesn't ask you to confirm. If you want different scores, use the desktop app.

| Flag                      | What it does                                                   | Default         |
| ------------------------- | -------------------------------------------------------------- | --------------- |
| `--dry-run`               | Only check the session and statuses, send nothing              | `False`         |
| `--rating {1,2,3,4}`      | Score for every IPD                                            | `4`             |
| `--comment TEXT`          | Comment for every IPD                                          | `""`            |
| `--draft`                 | Send without the permanent lock (leaves out `chkPermanent=1`)  | `False`         |
| `--only {all,mk,dosen}`   | Everything, courses only (`mk`), or lecturers only (`dosen`)   | `all`           |
| `--delay SECONDS`         | Wait between submissions                                       | `0.5`           |
| `--timeout SECONDS`       | How long to wait for each request                              | `20`            |
| `--cookie-file PATH`      | Read the cookie from a text file                               | -               |
| `--settings PATH`         | Use a `settings.py` from somewhere else                        | `./settings.py` |
| `--semester-term {1,2,3}` | Force the semester (1=Gasal/odd, 2=Genap/even, 3=Pendek/short) | Auto            |
| `--tahun-ajaran YYYY`     | Force the academic year                                        | Auto            |
| `--proxy URL`             | Go through an HTTP/HTTPS proxy                                 | -               |
| `--debug`                 | Show page info for troubleshooting, without cookies            | `False`         |

`settings.py`, `.env`, and `cookie.txt` are in `.gitignore`, so your cookie won't end up in a commit. The desktop app never writes your cookie to disk.

## Build your own `.exe`

```powershell
pip install pyinstaller
.\build_exe.bat
```

You'll find it at `dist\ITS-IPD-Auto-Submit.exe`. On macOS/Linux, use `./build_exe.sh`.

Changed the code? Build it again. `run_gui.bat` always opens an existing `.exe` first, so you might end up running the old version.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The tests talk to a fake server on your own computer and never touch SIAKAD.

## Thank you

This app wouldn't exist without **[HyggeHalcyon/ITS-IPD-Auto-Submit](https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit)**. The way it talks to SIAKAD (`home.php`, `ipd_kuesionermk.php`, `ipd_kuesionerdosen.php`) and the idea of bundling the Sectigo OV R36 certificate both started there. Huge thanks to HyggeHalcyon and everyone who contributed for sharing their work. If this app saves you some time, go give their repo a star too.
