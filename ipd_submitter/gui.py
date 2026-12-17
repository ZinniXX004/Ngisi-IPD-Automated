"""Tkinter desktop GUI with animated 8-bit pixel hacker theme and crash-proof error handling."""

from __future__ import annotations

import datetime
import queue
import sys
import threading
import tkinter as tk
import traceback
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk
from typing import Any

from ipd_submitter import __version__
from ipd_submitter.config import (
    AppConfig,
    load_dotenv_file,
    load_settings_module,
    parse_cookie_string,
    resolve_bundled_ca_cert,
)
from ipd_submitter.errors import IPDError, RunCancelled, SessionError, WafBlockedError, sanitize_error_text
from ipd_submitter.logger import Logger
from ipd_submitter.pixel_bg import GradientAccentStrip, PixelHackerBanner
from ipd_submitter.runner import IPDRunner, RunSummary


SIAKAD_HOME_URL = "https://akademik.its.ac.id/home.php"
REFERENCE_REPO_URL = "https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit"

THEME_BG = "#0c1222"
THEME_SURFACE = "#131c31"
THEME_SURFACE_ALT = "#0f172a"
THEME_BORDER = "#5a749f"
THEME_FG = "#e2e8f0"
THEME_MUTED = "#94a3b8"
THEME_CYAN = "#38bdf8"
THEME_GREEN = "#34d399"
THEME_GREEN_HOVER = "#6ee7b7"
THEME_GREEN_INK = "#042013"
THEME_RED = "#f87171"

RATING_LABELS: tuple[tuple[int, str], ...] = (
    (1, "1 - Sangat Tidak Setuju"),
    (2, "2 - Tidak Setuju"),
    (3, "3 - Setuju"),
    (4, "4 - Sangat Setuju"),
)

SCOPE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("all", "Semua (Mata Kuliah + Dosen)"),
    ("mk", "Mata Kuliah saja"),
    ("dosen", "Dosen saja"),
)

GUIDE_TEXT = """Panduan mengambil header Cookie SIAKAD ITS

1. Login ke SIAKAD ITS
   Buka https://akademik.its.ac.id/home.php lewat tombol Buka SIAKAD ITS di atas,
   lalu masuk menggunakan akun MyITS SSO Anda sampai halaman utama tampil.

2. Buka Developer Tools di browser
   Tekan F12 (atau Ctrl + Shift + I), buka tab Network, lalu tekan F5 untuk memuat ulang.

3. Salin header Cookie secara lengkap
   Klik request home.php di daftar paling atas, buka bagian Headers lalu Request Headers,
   dan salin seluruh nilai baris Cookie. Pastikan PHPSESSID, BIGipServerpool_akademik.its.ac.id,
   serta semua cookie TS* ikut tersalin.

4. Uji sesi dengan Dry-Run
   Kembali ke tab Pengisian IPD, klik Tempel Clipboard, lalu klik
   1. Cek Sesi & Daftar IPD (Dry-Run) untuk memastikan periode dan daftar mata kuliah terbaca.
   Catatan: daftar dosen di SIAKAD baru muncul setelah IPD mata kuliah terkait disimpan.

5. Mulai submit IPD
   Pilih skor penilaian (1 sampai 4), cakupan, dan komentar opsional, lalu klik
   2. Mulai Submit IPD dan konfirmasi pada dialog yang muncul.

Keamanan dan privasi
- Cookie hanya disimpan di memori sementara aplikasi selama berjalan dan tidak ditulis ke disk.
- Request hanya dikirim langsung ke https://akademik.its.ac.id.
- Jangan membagikan cookie atau tangkapan layar yang menampilkan cookie ke orang lain.

Penanganan kode error umum
- ERR_WAF_BLOCKED: muat ulang akademik.its.ac.id di browser (F5), salin ulang seluruh
  header Cookie terbaru, lalu naikkan jeda submit ke 1.0 atau 1.5 detik.
- ERR_SESSION: sesi login habis; login ulang ke SIAKAD lalu salin cookie baru.
- ERR_NETWORK_TIMEOUT / ERR_NETWORK_DNS: periksa koneksi internet, VPN, atau firewall.
- ERR_TLS_CERT: pastikan jam sistem Windows akurat dan sertifikat Sectigo tidak terblokir antivirus.

Referensi
Protokol SIAKAD ITS pada aplikasi ini merujuk pada HyggeHalcyon/ITS-IPD-Auto-Submit
(https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit).
"""


@dataclass(frozen=True)
class UiErrorReport:
    """Sanitized structured error report for the error banner and detail dialog."""

    code: str
    title: str
    message: str
    suggestion: str = ""
    technical_detail: str = ""

    def format_for_copy(self) -> str:
        lines = [
            f"Kode Error : {self.code}",
            f"Judul      : {self.title}",
            f"Penyebab   : {self.message}",
        ]
        if self.suggestion:
            lines.append(f"Solusi     : {self.suggestion}")
        if self.technical_detail:
            lines.append(f"Detail     : {self.technical_detail}")
        return "\n".join(lines)


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def get_runtime_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def write_crash_log(app_dir: Path, context: str, exc: BaseException) -> Path | None:
    """Append a cookie-sanitized traceback to error_report.log without raising."""
    try:
        log_path = app_dir / "error_report.log"
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        safe_entry = (
            f"\n[{stamp}] {sanitize_error_text(context)}\n"
            f"{sanitize_error_text(tb_text)}\n"
            + "-" * 60
            + "\n"
        )
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(safe_entry)
        return log_path
    except Exception:
        return None


def describe_cookie_status(raw_cookie: str) -> tuple[bool, str]:
    """Validate cookie format and return a safe status line without exposing token values."""
    if not raw_cookie.strip():
        return False, "Belum ada cookie dimasukkan."
    try:
        pairs = parse_cookie_string(raw_cookie)
    except ValueError as exc:
        return False, str(exc)

    names = {k for k, _ in pairs}
    has_php = "PHPSESSID" in names
    has_ts = any(name.upper().startswith("TS") for name in names)
    if has_php and has_ts:
        return True, f"Format valid: {len(pairs)} cookie terdeteksi (PHPSESSID dan cookie WAF TS* lengkap)."
    if has_php:
        return True, (
            f"Format valid: {len(pairs)} cookie terdeteksi (PHPSESSID ada, cookie TS* belum ditemukan; "
            "pastikan Anda menyalin seluruh header Cookie)."
        )
    return True, f"Format valid: {len(pairs)} cookie terdeteksi (peringatan: PHPSESSID tidak ditemukan)."


def exception_to_ui_report(exc: BaseException) -> UiErrorReport:
    if isinstance(exc, IPDError):
        return UiErrorReport(
            code=exc.code,
            title=exc.title,
            message=exc.message,
            suggestion=exc.suggestion,
            technical_detail=exc.technical_detail,
        )
    return UiErrorReport(
        code="ERR_UNEXPECTED",
        title="Kesalahan Tidak Terduga",
        message=sanitize_error_text(str(exc) or type(exc).__name__),
        suggestion=(
            "Aplikasi tetap aman berjalan. Periksa input Anda, aktifkan Log debug, "
            "lalu coba lagi atau salin detail error ini."
        ),
        technical_detail=sanitize_error_text(f"{type(exc).__name__}: {exc}"),
    )


class QueueLogger(Logger):
    """Thread-safe logger forwarding sanitized lines to a Tkinter queue."""

    def __init__(self, log_queue: queue.Queue[tuple[str, Any]]) -> None:
        super().__init__(use_color=False)
        self._queue = log_queue

    def _emit(self, level: str, prefix: str, msg: str, *args: Any, **kwargs: Any) -> None:
        formatted = sanitize_error_text(self._format(msg, *args, **kwargs))
        self._queue.put((level, f"{prefix} {formatted}"))

    def success(self, msg: str, *args: Any, **kwargs: Any) -> None:
        self._emit("success", "[+]", msg, *args, **kwargs)

    def info(self, msg: str, *args: Any, **kwargs: Any) -> None:
        self._emit("info", "[*]", msg, *args, **kwargs)

    def warn(self, msg: str, *args: Any, **kwargs: Any) -> None:
        self._emit("warn", "[!]", msg, *args, **kwargs)

    def error(self, msg: str, *args: Any, **kwargs: Any) -> None:
        self._emit("error", "[-]", msg, *args, **kwargs)


class IPDAutoSubmitApp:
    """Tkinter desktop window with animated 8-bit hacker banner and crash-proof error handling."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.app_dir = get_runtime_app_dir()
        self.ca_cert_path = resolve_bundled_ca_cert(self.app_dir)

        self.log_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.last_error: UiErrorReport | None = None

        self.cookie_var = tk.StringVar(value="")
        self.mask_cookie_var = tk.BooleanVar(value=True)
        self.rating_var = tk.IntVar(value=4)
        self.scope_var = tk.StringVar(value="all")
        self.comment_var = tk.StringVar(value="")
        self.permanent_var = tk.BooleanVar(value=True)
        self.delay_var = tk.StringVar(value="0.5")
        self.debug_var = tk.BooleanVar(value=False)
        self.anim_enabled_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Siap. Tempel Cookie dari browser lalu jalankan Dry-Run.")
        self.cookie_hint_var = tk.StringVar(value="Belum ada cookie dimasukkan.")
        self.error_banner_var = tk.StringVar(value="")

        self._configure_window()
        self._build_layout()
        self._install_error_boundary()
        self.cookie_var.trace_add("write", self._on_cookie_changed)
        self.root.bind("<Unmap>", self._on_window_unmap)
        self.root.bind("<Map>", self._on_window_map)
        self._poll_queue()

    def _configure_window(self) -> None:
        self.root.title(f"ITS IPD Auto-Submitter v{__version__}")
        self.root.geometry("880x780")
        self.root.minsize(760, 680)
        self.root.configure(background=THEME_BG)

        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(".", background=THEME_BG, foreground=THEME_FG, font=("Segoe UI", 9))
        style.configure("TFrame", background=THEME_BG)
        style.configure("Card.TFrame", background=THEME_SURFACE)
        style.configure("TLabel", background=THEME_BG, foreground=THEME_FG)
        style.configure("Card.TLabel", background=THEME_SURFACE, foreground=THEME_FG)
        style.configure("Muted.TLabel", background=THEME_BG, foreground=THEME_MUTED, font=("Segoe UI", 8))
        style.configure("HintOk.TLabel", background=THEME_SURFACE, foreground="#4ade80", font=("Segoe UI", 8))
        style.configure("HintWarn.TLabel", background=THEME_SURFACE, foreground="#fbbf24", font=("Segoe UI", 8))

        style.configure(
            "Section.TLabelframe",
            background=THEME_SURFACE,
            bordercolor=THEME_BORDER,
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "Section.TLabelframe.Label",
            background=THEME_SURFACE,
            foreground=THEME_CYAN,
            font=("Segoe UI", 9, "bold"),
        )

        style.configure("TNotebook", background=THEME_BG, borderwidth=0, tabmargins=(2, 4, 2, 0))
        style.configure(
            "TNotebook.Tab",
            background="#162038",
            foreground=THEME_MUTED,
            padding=(14, 6),
            font=("Segoe UI", 9, "bold"),
            borderwidth=0,
            focuscolor=THEME_CYAN,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", THEME_SURFACE), ("active", "#1d2a49")],
            foreground=[("selected", THEME_CYAN), ("active", THEME_FG)],
        )

        style.configure(
            "TButton",
            background="#1e293b",
            foreground=THEME_FG,
            bordercolor=THEME_BORDER,
            focusthickness=2,
            focuscolor=THEME_CYAN,
            padding=(10, 5),
        )
        style.map(
            "TButton",
            background=[("active", "#283652"), ("disabled", "#111827")],
            foreground=[("disabled", "#94a3b8")],
        )

        style.configure(
            "Primary.TButton",
            background=THEME_GREEN,
            foreground=THEME_GREEN_INK,
            bordercolor=THEME_GREEN_HOVER,
            focusthickness=2,
            focuscolor="#f8fafc",
            font=("Segoe UI", 9, "bold"),
            padding=(12, 5),
        )
        style.map(
            "Primary.TButton",
            background=[("active", THEME_GREEN_HOVER), ("disabled", "#14352a")],
            foreground=[("active", THEME_GREEN_INK), ("disabled", "#94a3b8")],
        )

        style.configure(
            "Danger.TButton",
            background="#991b1b",
            foreground="#ffffff",
            bordercolor="#f87171",
            focusthickness=2,
            focuscolor="#fecaca",
            padding=(10, 5),
        )
        style.map(
            "Danger.TButton",
            background=[("active", "#b91c1c"), ("disabled", "#1f1722")],
            foreground=[("disabled", "#94a3b8")],
        )

        style.configure(
            "TEntry",
            fieldbackground=THEME_SURFACE_ALT,
            foreground="#f8fafc",
            insertcolor=THEME_CYAN,
            bordercolor=THEME_BORDER,
        )
        style.configure(
            "TSpinbox",
            fieldbackground=THEME_SURFACE_ALT,
            foreground="#f8fafc",
            arrowcolor=THEME_CYAN,
            bordercolor=THEME_BORDER,
        )
        style.configure(
            "Card.TRadiobutton",
            background=THEME_SURFACE,
            foreground=THEME_FG,
            indicatorcolor=THEME_SURFACE_ALT,
            focuscolor=THEME_CYAN,
        )
        style.map(
            "Card.TRadiobutton",
            background=[("active", THEME_SURFACE)],
            indicatorcolor=[("selected", THEME_CYAN)],
        )
        style.configure(
            "Card.TCheckbutton",
            background=THEME_SURFACE,
            foreground=THEME_FG,
            indicatorcolor=THEME_SURFACE_ALT,
            focuscolor=THEME_CYAN,
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", THEME_SURFACE)],
            indicatorcolor=[("selected", THEME_GREEN)],
        )
        style.configure(
            "Cyber.Horizontal.TProgressbar",
            troughcolor=THEME_SURFACE_ALT,
            background=THEME_CYAN,
            bordercolor=THEME_BORDER,
            lightcolor=THEME_GREEN,
            darkcolor=THEME_CYAN,
        )

    def _install_error_boundary(self) -> None:
        def _tk_exception_handler(
            exc_type: type[BaseException],
            exc_value: BaseException,
            exc_tb: Any,
        ) -> None:
            if issubclass(exc_type, KeyboardInterrupt):
                return
            write_crash_log(self.app_dir, "Tkinter UI callback exception", exc_value)
            report = exception_to_ui_report(exc_value)
            self._show_error_banner(report)
            self._append_log("error", f"[-] [{report.code}] {report.title}: {report.message}")
            if report.suggestion:
                self._append_log("warn", f"[!] Saran: {report.suggestion}")

        self.root.report_callback_exception = _tk_exception_handler  # type: ignore[method-assign]

    def _build_layout(self) -> None:
        self.banner = PixelHackerBanner(
            self.root,
            title="ITS IPD Auto-Submitter",
            subtitle="Pengisian otomatis kuesioner IPD Mata Kuliah & Dosen SIAKAD ITS",
            height=112,
            on_error=self._on_animation_error,
        )
        self.banner.pack(fill=tk.X)

        self.top_accent = GradientAccentStrip(self.root, height=4)
        self.top_accent.pack(fill=tk.X)

        outer = ttk.Frame(self.root, padding=(12, 10))
        outer.pack(fill=tk.BOTH, expand=True)

        toolbar = ttk.Frame(outer)
        toolbar.pack(fill=tk.X, pady=(0, 8))

        ttk.Button(
            toolbar,
            text="Buka SIAKAD ITS",
            cursor="hand2",
            command=lambda: self._safe_open_url(SIAKAD_HOME_URL),
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            toolbar,
            text="Panduan Ambil Cookie",
            cursor="hand2",
            command=self._focus_guide_tab,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            toolbar,
            text="Repo Referensi",
            cursor="hand2",
            command=lambda: self._safe_open_url(REFERENCE_REPO_URL),
        ).pack(side=tk.LEFT)

        self.anim_btn = ttk.Button(
            toolbar,
            text="Animasi: ON",
            cursor="hand2",
            command=self._toggle_animation,
        )
        self.anim_btn.pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.main_tab = ttk.Frame(self.notebook, padding=(10, 10))
        self.guide_tab = ttk.Frame(self.notebook, padding=(10, 10))
        self.notebook.add(self.main_tab, text="  Pengisian IPD  ")
        self.notebook.add(self.guide_tab, text="  Panduan Ambil Cookie  ")

        self._build_main_tab(self.main_tab)
        self._build_guide_tab(self.guide_tab)

        self.bottom_accent = GradientAccentStrip(self.root, height=3)
        self.bottom_accent.pack(fill=tk.X)

        footer = ttk.Frame(self.root, padding=(12, 6))
        footer.pack(fill=tk.X)
        cert_status = "Sectigo CA siap" if self.ca_cert_path else "System CA"
        ttk.Label(
            footer,
            text=f"TLS: {cert_status} | v{__version__} | Referensi: HyggeHalcyon/ITS-IPD-Auto-Submit",
            style="Muted.TLabel",
        ).pack(side=tk.LEFT)
        ttk.Label(
            footer,
            text="Cookie hanya disimpan di RAM dan tidak ditulis ke disk",
            style="Muted.TLabel",
        ).pack(side=tk.RIGHT)

    def _build_main_tab(self, parent: ttk.Frame) -> None:
        cookie_frame = ttk.LabelFrame(
            parent,
            text=" 1. Header Cookie sesi SIAKAD ITS ",
            style="Section.TLabelframe",
            padding=(10, 8),
        )
        cookie_frame.pack(fill=tk.X, pady=(0, 8))

        entry_row = ttk.Frame(cookie_frame, style="Card.TFrame")
        entry_row.pack(fill=tk.X)

        self.cookie_entry = ttk.Entry(entry_row, textvariable=self.cookie_var, show="*")
        self.cookie_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        ttk.Button(entry_row, text="Tempel Clipboard", cursor="hand2", command=self._paste_cookie).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(entry_row, text="Bersihkan", cursor="hand2", command=self._clear_cookie).pack(side=tk.LEFT)

        cookie_meta = ttk.Frame(cookie_frame, style="Card.TFrame")
        cookie_meta.pack(fill=tk.X, pady=(6, 0))

        ttk.Checkbutton(
            cookie_meta,
            text="Sembunyikan teks cookie",
            variable=self.mask_cookie_var,
            command=self._toggle_cookie_mask,
            style="Card.TCheckbutton",
            cursor="hand2",
        ).pack(side=tk.LEFT)

        ttk.Button(
            cookie_meta,
            text="Muat settings.py / .env",
            cursor="hand2",
            command=self._load_local_config_file,
        ).pack(side=tk.RIGHT)

        self.cookie_hint_label = ttk.Label(
            cookie_frame,
            textvariable=self.cookie_hint_var,
            style="HintWarn.TLabel",
        )
        self.cookie_hint_label.pack(anchor=tk.W, pady=(4, 0))

        cfg_frame = ttk.LabelFrame(
            parent,
            text=" 2. Pengaturan pengisian ",
            style="Section.TLabelframe",
            padding=(10, 8),
        )
        cfg_frame.pack(fill=tk.X, pady=(0, 8))

        rating_row = ttk.Frame(cfg_frame, style="Card.TFrame")
        rating_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(rating_row, text="Skor IPD:", width=12, style="Card.TLabel").pack(side=tk.LEFT)
        for val, label in RATING_LABELS:
            ttk.Radiobutton(
                rating_row,
                text=label,
                value=val,
                variable=self.rating_var,
                style="Card.TRadiobutton",
                cursor="hand2",
            ).pack(side=tk.LEFT, padx=(0, 10))

        scope_row = ttk.Frame(cfg_frame, style="Card.TFrame")
        scope_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(scope_row, text="Cakupan:", width=12, style="Card.TLabel").pack(side=tk.LEFT)
        for val, label in SCOPE_OPTIONS:
            ttk.Radiobutton(
                scope_row,
                text=label,
                value=val,
                variable=self.scope_var,
                style="Card.TRadiobutton",
                cursor="hand2",
            ).pack(side=tk.LEFT, padx=(0, 12))

        comment_row = ttk.Frame(cfg_frame, style="Card.TFrame")
        comment_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(comment_row, text="Komentar:", width=12, style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Entry(comment_row, textvariable=self.comment_var).pack(side=tk.LEFT, fill=tk.X, expand=True)

        adv_row = ttk.Frame(cfg_frame, style="Card.TFrame")
        adv_row.pack(fill=tk.X)
        ttk.Label(adv_row, text="Opsi:", width=12, style="Card.TLabel").pack(side=tk.LEFT)
        ttk.Checkbutton(
            adv_row,
            text="Kunci permanen (chkPermanent=1)",
            variable=self.permanent_var,
            style="Card.TCheckbutton",
            cursor="hand2",
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Label(adv_row, text="Jeda (detik):", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Spinbox(
            adv_row,
            from_=0.0,
            to=5.0,
            increment=0.1,
            width=6,
            textvariable=self.delay_var,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            adv_row,
            text="Log debug",
            variable=self.debug_var,
            style="Card.TCheckbutton",
            cursor="hand2",
        ).pack(side=tk.LEFT)

        action_bar = ttk.Frame(parent)
        action_bar.pack(fill=tk.X, pady=(0, 8))

        self.dry_run_btn = ttk.Button(
            action_bar,
            text="1. Cek Sesi & Daftar IPD (Dry-Run)",
            cursor="hand2",
            command=lambda: self._start_run(dry_run=True),
        )
        self.dry_run_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.submit_btn = ttk.Button(
            action_bar,
            text="2. Mulai Submit IPD",
            style="Primary.TButton",
            cursor="hand2",
            command=lambda: self._start_run(dry_run=False),
        )
        self.submit_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(
            action_bar,
            text="Hentikan",
            style="Danger.TButton",
            cursor="hand2",
            command=self._request_stop,
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT)

        ttk.Button(action_bar, text="Salin Log", cursor="hand2", command=self._copy_log).pack(side=tk.RIGHT)
        ttk.Button(action_bar, text="Bersihkan Log", cursor="hand2", command=self._clear_log).pack(
            side=tk.RIGHT, padx=(0, 6)
        )

        self.error_banner_frame = tk.Frame(
            parent,
            background="#2c121b",
            highlightbackground="#f87171",
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        self.error_banner_label = tk.Label(
            self.error_banner_frame,
            textvariable=self.error_banner_var,
            background="#2c121b",
            foreground="#fecaca",
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=520,
        )
        self.error_banner_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            self.error_banner_frame,
            text="Detail & Solusi",
            cursor="hand2",
            command=self._open_error_detail_dialog,
        ).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(
            self.error_banner_frame,
            text="Tutup",
            cursor="hand2",
            command=self._hide_error_banner,
        ).pack(side=tk.RIGHT, padx=(6, 0))

        log_frame = ttk.LabelFrame(
            parent,
            text=" 3. Log aktivitas & progress ",
            style="Section.TLabelframe",
            padding=(10, 8),
        )
        log_frame.pack(fill=tk.BOTH, expand=True)

        status_row = ttk.Frame(log_frame, style="Card.TFrame")
        status_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(status_row, textvariable=self.status_var, style="Card.TLabel").pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        self.progress = ttk.Progressbar(
            status_row,
            mode="indeterminate",
            length=190,
            style="Cyber.Horizontal.TProgressbar",
        )
        self.progress.pack(side=tk.RIGHT)

        self.log_text = scrolledtext.ScrolledText(
            log_frame,
            wrap=tk.WORD,
            font=("Consolas", 9),
            state=tk.DISABLED,
            height=13,
            background="#070c17",
            foreground="#cbd5e1",
            insertbackground=THEME_CYAN,
            relief="flat",
            borderwidth=0,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)
        self.log_text.tag_configure("success", foreground="#4ade80")
        self.log_text.tag_configure("info", foreground="#38bdf8")
        self.log_text.tag_configure("warn", foreground="#fbbf24")
        self.log_text.tag_configure("error", foreground="#f87171")

    def _build_guide_tab(self, parent: ttk.Frame) -> None:
        top = ttk.Frame(parent)
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            top,
            text="Buka SIAKAD ITS (home.php)",
            style="Primary.TButton",
            cursor="hand2",
            command=lambda: self._safe_open_url(SIAKAD_HOME_URL),
        ).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            top,
            text="Kembali ke Pengisian IPD",
            cursor="hand2",
            command=lambda: self.notebook.select(self.main_tab),
        ).pack(side=tk.LEFT)

        guide_box = scrolledtext.ScrolledText(
            parent,
            wrap=tk.WORD,
            font=("Segoe UI", 10),
            background=THEME_SURFACE,
            foreground=THEME_FG,
            padx=12,
            pady=10,
            relief="flat",
            borderwidth=0,
        )
        guide_box.insert(tk.END, GUIDE_TEXT.strip())
        guide_box.configure(state=tk.DISABLED)
        guide_box.pack(fill=tk.BOTH, expand=True)

    def _safe_open_url(self, url: str) -> None:
        try:
            webbrowser.open(url)
        except Exception as exc:
            report = UiErrorReport(
                code="ERR_BROWSER_OPEN",
                title="Gagal Membuka Browser",
                message=f"Tidak dapat membuka URL secara otomatis: {url}",
                suggestion=f"Salin dan buka alamat berikut secara manual di browser: {url}",
                technical_detail=str(exc),
            )
            self._show_error_banner(report)

    def _toggle_animation(self) -> None:
        new_state = not self.anim_enabled_var.get()
        self.anim_enabled_var.set(new_state)
        self.banner.set_enabled(new_state)
        self.top_accent.set_enabled(new_state)
        self.bottom_accent.set_enabled(new_state)
        self.anim_btn.configure(text="Animasi: ON" if new_state else "Animasi: OFF")

    def _on_window_unmap(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self.banner.set_paused(True)
            self.top_accent.set_paused(True)
            self.bottom_accent.set_paused(True)

    def _on_window_map(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self.banner.set_paused(False)
            self.top_accent.set_paused(False)
            self.bottom_accent.set_paused(False)

    def _on_animation_error(self, exc: Exception) -> None:
        self.anim_enabled_var.set(False)
        self.anim_btn.configure(text="Animasi: OFF")
        self._append_log("warn", f"[!] Animasi latar dinonaktifkan otomatis karena error grafis: {exc}")

    def _focus_guide_tab(self) -> None:
        self.notebook.select(self.guide_tab)

    def _toggle_cookie_mask(self) -> None:
        self.cookie_entry.configure(show="*" if self.mask_cookie_var.get() else "")

    def _on_cookie_changed(self, *_args: object) -> None:
        ok, text = describe_cookie_status(self.cookie_var.get())
        self.cookie_hint_var.set(text)
        self.cookie_hint_label.configure(style="HintOk.TLabel" if ok else "HintWarn.TLabel")

    def _paste_cookie(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            self._show_error_banner(
                UiErrorReport(
                    code="ERR_CLIPBOARD",
                    title="Clipboard Kosong",
                    message="Tidak ditemukan teks yang dapat ditempel dari clipboard.",
                    suggestion="Buka DevTools (F12, tab Network, home.php, Request Headers), salin nilai Cookie, lalu coba lagi.",
                )
            )
            return
        self.cookie_var.set(text.strip())
        self._hide_error_banner()

    def _clear_cookie(self) -> None:
        self.cookie_var.set("")

    def _load_local_config_file(self) -> None:
        try:
            dotenv_data = load_dotenv_file(self.app_dir / ".env")
            settings_data = load_settings_module(self.app_dir / "settings.py")
        except Exception as exc:
            report = UiErrorReport(
                code="ERR_CONFIG_FILE",
                title="Gagal Membaca settings.py / .env",
                message="File konfigurasi lokal tidak dapat dibaca (periksa sintaks file).",
                suggestion="Perbaiki sintaks settings.py/.env atau tempel cookie langsung melalui tombol Tempel Clipboard.",
                technical_detail=sanitize_error_text(str(exc)),
            )
            self._show_error_banner(report)
            self._append_log("error", f"[-] [{report.code}] {report.message}")
            return

        cookie = dotenv_data.get("ITS_COOKIE") or str(settings_data.get("COOKIE") or "")
        if not cookie:
            messagebox.showinfo(
                "File Konfigurasi Tidak Ditemukan",
                f"Tidak ditemukan .env atau settings.py berisi COOKIE di:\n{self.app_dir}",
            )
            return

        self.cookie_var.set(cookie)
        raw_rating = dotenv_data.get("ITS_DEFAULT_RATING") or settings_data.get("DEFAULT_PENILAIAN")
        if raw_rating is not None:
            try:
                rating_int = int(raw_rating)
                if rating_int in (1, 2, 3, 4):
                    self.rating_var.set(rating_int)
            except ValueError:
                pass
        comment = dotenv_data.get("ITS_COMMENT")
        if comment is None and "KOMENTAR" in settings_data:
            comment = str(settings_data["KOMENTAR"])
        if comment is not None:
            self.comment_var.set(comment)

        self._hide_error_banner()
        self._append_log("info", "[*] Konfigurasi lokal dimuat ke form (nilai cookie disembunyikan).")

    def _show_error_banner(self, report: UiErrorReport) -> None:
        self.last_error = report
        self.error_banner_var.set(f"[{report.code}] {report.title}: {report.message}")
        if not self.error_banner_frame.winfo_ismapped():
            self.error_banner_frame.pack(fill=tk.X, pady=(0, 8), before=self.log_text.master)

    def _hide_error_banner(self) -> None:
        if self.error_banner_frame.winfo_ismapped():
            self.error_banner_frame.pack_forget()

    def _open_error_detail_dialog(self) -> None:
        if self.last_error is None:
            return
        report = self.last_error
        win = tk.Toplevel(self.root)
        win.title(f"Detail Error - {report.code}")
        win.geometry("620x360")
        win.configure(background=THEME_BG)
        win.transient(self.root)
        win.bind("<Escape>", lambda _e: win.destroy())

        frame = ttk.Frame(win, padding=(14, 12))
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"[{report.code}] {report.title}",
            font=("Segoe UI", 11, "bold"),
            foreground=THEME_RED,
        ).pack(anchor=tk.W, pady=(0, 8))

        box = scrolledtext.ScrolledText(
            frame,
            wrap=tk.WORD,
            font=("Consolas", 9),
            background="#070c17",
            foreground="#e2e8f0",
            height=13,
            relief="flat",
        )
        box.insert(tk.END, report.format_for_copy())
        box.configure(state=tk.DISABLED)
        box.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill=tk.X)

        def copy_report() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(report.format_for_copy())
            self.status_var.set("Detail error (tanpa cookie) disalin ke clipboard.")

        ttk.Button(btn_row, text="Salin Laporan Error (Aman)", cursor="hand2", command=copy_report).pack(
            side=tk.LEFT
        )
        close_btn = ttk.Button(btn_row, text="Tutup (Esc)", cursor="hand2", command=win.destroy)
        close_btn.pack(side=tk.RIGHT)
        close_btn.focus_set()

    def _append_log(self, level: str, text: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text + "\n", level)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _copy_log(self) -> None:
        content = self.log_text.get("1.0", tk.END).strip()
        if not content:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(sanitize_error_text(content))
        self.status_var.set("Log aktivitas disalin ke clipboard.")

    def _set_running_state(self, running: bool) -> None:
        state_btn = tk.DISABLED if running else tk.NORMAL
        self.dry_run_btn.configure(state=state_btn)
        self.submit_btn.configure(state=state_btn)
        self.stop_btn.configure(state=tk.NORMAL if running else tk.DISABLED)
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    def _build_config(self, *, dry_run: bool) -> AppConfig:
        raw_delay = self.delay_var.get().strip().replace(",", ".")
        try:
            delay = float(raw_delay)
        except ValueError as exc:
            raise ValueError("Jeda antar submit harus berupa angka valid (contoh: 0.5).") from exc

        cfg = AppConfig(
            cookie=self.cookie_var.get(),
            rating=int(self.rating_var.get()),
            comment=self.comment_var.get(),
            permanent=bool(self.permanent_var.get()),
            delay=delay,
            dry_run=dry_run,
            only=self.scope_var.get(),
            ca_cert_path=self.ca_cert_path,
            debug=bool(self.debug_var.get()),
        )
        cfg.validate()
        return cfg

    def _start_run(self, *, dry_run: bool) -> None:
        if self.worker_thread is not None and self.worker_thread.is_alive():
            return

        try:
            config = self._build_config(dry_run=dry_run)
        except ValueError as exc:
            report = UiErrorReport(
                code="ERR_CONFIG",
                title="Input Tidak Valid",
                message=str(exc),
                suggestion="Periksa header Cookie, skor (1-4), dan jeda detik pada form sebelum memulai.",
            )
            self._show_error_banner(report)
            self._append_log("error", f"[-] [{report.code}] {report.message}")
            return

        if not dry_run:
            scope_label = dict(SCOPE_OPTIONS).get(config.only, config.only)
            perm_text = "Ya (permanen, tidak dapat diubah setelah disimpan)" if config.permanent else "Tidak (mode draft)"
            confirm_msg = (
                "Anda akan mengirim kuesioner IPD ke SIAKAD ITS dengan pengaturan:\n\n"
                f"- Skor penilaian : {config.rating}\n"
                f"- Cakupan        : {scope_label}\n"
                f"- Komentar       : {config.comment or '(kosong)'}\n"
                f"- Kunci permanen : {perm_text}\n\n"
                "Lanjutkan pengiriman?"
            )
            if not messagebox.askyesno("Konfirmasi Submit IPD", confirm_msg):
                return

        self._hide_error_banner()
        self.cancel_event.clear()
        self._set_running_state(True)
        mode_text = "Dry-Run (cek status)" if dry_run else "Submit IPD"
        self.status_var.set(f"Sedang menjalankan {mode_text}...")
        self._append_log("info", f"Memulai {mode_text}...")

        self.worker_thread = threading.Thread(
            target=self._worker_run,
            args=(config,),
            daemon=True,
        )
        self.worker_thread.start()

    def _request_stop(self) -> None:
        if not self.cancel_event.is_set():
            self.cancel_event.set()
            self.status_var.set("Menghentikan proses setelah request saat ini selesai...")
            self.log_queue.put(("warn", "[!] Permintaan hentikan diterima, menunggu request aktif selesai..."))

    def _worker_run(self, config: AppConfig) -> None:
        logger = QueueLogger(self.log_queue)
        try:
            runner = IPDRunner(config, logger=logger, cancel_event=self.cancel_event)
            summary = runner.run()
            self.log_queue.put(("__DONE__", (config, summary)))
        except RunCancelled as exc:
            logger.warn("%s", exc.message)
            self.log_queue.put(("__CANCELLED__", "Proses dihentikan oleh pengguna."))
        except (WafBlockedError, SessionError, IPDError) as exc:
            report = exception_to_ui_report(exc)
            logger.error("[%s] %s: %s", report.code, report.title, report.message)
            if report.suggestion:
                logger.warn("Saran perbaikan: %s", report.suggestion)
            self.log_queue.put(("__ERROR__", report))
        except Exception as exc:
            write_crash_log(self.app_dir, "Worker thread unexpected exception", exc)
            report = exception_to_ui_report(exc)
            logger.error("[%s] %s: %s", report.code, report.title, report.message)
            if report.suggestion:
                logger.warn("Saran perbaikan: %s", report.suggestion)
            self.log_queue.put(("__ERROR__", report))

    @staticmethod
    def _format_done_status(config: AppConfig, summary: RunSummary) -> str:
        if config.dry_run:
            return (
                f"Dry-Run selesai: {summary.courses_total} MK "
                f"({summary.courses_already_filled} sudah terisi, {summary.courses_dry_run} belum terisi)."
            )
        return (
            f"Selesai: MK disubmit={summary.courses_submitted}, "
            f"Dosen disubmit={summary.lecturers_submitted}, "
            f"Gagal={summary.courses_failed + summary.lecturers_failed}."
        )

    def _poll_queue(self) -> None:
        try:
            while True:
                level, payload = self.log_queue.get_nowait()
                if level == "__DONE__":
                    config, summary = payload
                    self._set_running_state(False)
                    self.status_var.set(self._format_done_status(config, summary))
                    if summary.has_failures:
                        first = summary.failures[0]
                        all_lines = "\n".join(
                            f"- [{f.code}] {f.scope} '{f.target}': {f.message}" for f in summary.failures
                        )
                        self._show_error_banner(
                            UiErrorReport(
                                code=first.code,
                                title=f"Selesai dengan {len(summary.failures)} item gagal",
                                message=first.message,
                                suggestion=first.suggestion or "Jalankan ulang; item yang sudah terisi akan dilewati otomatis.",
                                technical_detail=all_lines,
                            )
                        )
                elif level == "__CANCELLED__":
                    self._set_running_state(False)
                    self.status_var.set(str(payload))
                elif level == "__ERROR__":
                    self._set_running_state(False)
                    report: UiErrorReport = payload
                    self.status_var.set(f"[{report.code}] {report.title}")
                    self._show_error_banner(report)
                else:
                    self._append_log(level, str(payload))
        except queue.Empty:
            pass
        except Exception as exc:
            write_crash_log(self.app_dir, "Queue poll exception", exc)
            self._set_running_state(False)
            self._show_error_banner(exception_to_ui_report(exc))
        finally:
            try:
                self.root.after(60, self._poll_queue)
            except tk.TclError:
                pass


def launch_gui() -> int:
    """Start the Tkinter desktop application with global crash guards."""
    app_dir = get_runtime_app_dir()

    def _global_excepthook(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: Any,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            return
        log_path = write_crash_log(app_dir, "Unhandled main exception", exc_value)
        report = exception_to_ui_report(exc_value)
        msg = report.format_for_copy()
        if log_path is not None:
            msg += f"\n\nLog tersimpan di: {log_path}"
        try:
            messagebox.showerror(f"Error - {report.code}", msg)
        except Exception:
            print(msg, file=sys.stderr)

    def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            write_crash_log(app_dir, f"Unhandled thread exception ({args.thread})", args.exc_value)

    sys.excepthook = _global_excepthook
    threading.excepthook = _thread_excepthook

    try:
        _enable_windows_dpi_awareness()
        root = tk.Tk()
        IPDAutoSubmitApp(root)
        root.mainloop()
        return 0
    except Exception as exc:
        _global_excepthook(type(exc), exc, exc.__traceback__)
        return 1
