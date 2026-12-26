"""Tkinter desktop GUI with an interactive questionnaire list, 8-bit theme, and crash-proof error handling."""

from __future__ import annotations

import dataclasses
import datetime
import queue
import sys
import threading
import tkinter as tk
import traceback
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from tkinter import messagebox, ttk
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
from ipd_submitter.runner import (
    ITEM_FAILED,
    ITEM_FILLED,
    ITEM_OPEN,
    ITEM_SENDING,
    ITEM_SENT,
    IPDRunner,
    ItemChoice,
    ItemEvent,
    RunSummary,
)
from ipd_submitter.widgets import (
    ITEM_NEW,
    RATING_COLORS,
    THEME_AMBER,
    THEME_BG,
    THEME_BORDER,
    THEME_CYAN,
    THEME_FG,
    THEME_GREEN,
    THEME_INK,
    THEME_LINE,
    THEME_MUTED,
    THEME_RED,
    THEME_ROW,
    THEME_SURFACE,
    THEME_SURFACE_ALT,
    ItemHeader,
    ItemRow,
    ScorePicker,
    ScrollArea,
    make_pixel_check_images,
)


SIAKAD_HOME_URL = "https://akademik.its.ac.id/home.php"
REFERENCE_REPO_URL = "https://github.com/HyggeHalcyon/ITS-IPD-Auto-Submit"

SEMESTER_NAMES: dict[str, str] = {"1": "Gasal", "2": "Genap", "3": "Pendek"}

SCOPE_OPTIONS: tuple[tuple[str, str], ...] = (("all", "Semua"), ("mk", "Mata kuliah"), ("dosen", "Dosen"))

EMPTY_LIST_TEXT = """Daftar mata kuliah dan dosen akan muncul di sini.

1.  Salin header Cookie dari browser. Caranya ada di tab Panduan Ambil Cookie.
2.  Klik Tempel, lalu Cek Sesi & Daftar IPD. Langkah ini tidak mengirim apa pun.
3.  Centang IPD, atur nilai dan komentarnya satu per satu, lalu klik Kirim."""

GUIDE_TEXT = """Panduan mengambil header Cookie SIAKAD ITS

1. Login ke SIAKAD ITS
   Buka https://akademik.its.ac.id/home.php lewat tombol di atas,
   lalu masuk menggunakan akun MyITS SSO Anda sampai halaman utama tampil.

2. Buka Developer Tools di browser
   Tekan F12 (atau Ctrl + Shift + I), buka tab Network, lalu tekan F5 untuk memuat ulang.

3. Salin header Cookie secara lengkap
   Klik request home.php di daftar paling atas, buka bagian Headers lalu Request Headers,
   dan salin seluruh nilai baris Cookie. Pastikan PHPSESSID, BIGipServerpool_akademik.its.ac.id,
   serta semua cookie TS* ikut tersalin.

4. Baca daftar IPD
   Kembali ke tab Pengisian IPD, klik Tempel, lalu klik 1. Cek Sesi & Daftar IPD.
   Langkah ini hanya membaca status dan tidak mengirim apa pun.

5. Beri nilai dan komentar
   Klik kotak 1 sampai 4 di tiap baris, atau tekan angka 1 sampai 4 saat kotaknya aktif.
   Untuk mengisi sekaligus, atur nilai di baris atas lalu klik Terapkan ke yang dicentang.

6. Kirim
   Klik 2. Kirim, periksa ringkasannya, lalu konfirmasi. Dosen dari mata kuliah yang baru dikirim
   akan muncul dengan status Baru muncul: beri nilai, lalu klik Kirim sekali lagi.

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
        lines = [f"Kode Error : {self.code}", f"Judul      : {self.title}", f"Penyebab   : {self.message}"]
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
        safe_entry = f"\n[{stamp}] {sanitize_error_text(context)}\n{sanitize_error_text(tb_text)}\n" + "-" * 60 + "\n"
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
    """Tkinter desktop window with a per-item questionnaire list and crash-proof error handling."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.app_dir = get_runtime_app_dir()
        self.ca_cert_path = resolve_bundled_ca_cert(self.app_dir)
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)

        self.log_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.cancel_event = threading.Event()
        self.last_error: UiErrorReport | None = None

        self.rows: dict[str, ItemRow] = {}
        self._course_order: dict[str, int] = {}
        self._kept_choices: dict[str, ItemChoice] = {}
        self._scanned_cookie = ""
        self._running = False
        self._scanning = False
        self._reflow_pending = False
        self._poll_id = ""

        self.cookie_var = tk.StringVar(value="")
        self.mask_cookie_var = tk.BooleanVar(value=True)
        self.rating_var = tk.IntVar(value=4)
        self.scope_var = tk.StringVar(value="all")
        self.comment_var = tk.StringVar(value="")
        self.permanent_var = tk.BooleanVar(value=True)
        self.fill_new_var = tk.BooleanVar(value=False)
        self.delay_var = tk.StringVar(value="0.5")
        self.debug_var = tk.BooleanVar(value=False)
        self.select_all_var = tk.BooleanVar(value=False)
        self.anim_enabled_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Siap. Tempel cookie dari browser, lalu klik Cek Sesi & Daftar IPD.")
        self.cookie_hint_var = tk.StringVar(value="Belum ada cookie dimasukkan.")
        self.session_var = tk.StringVar(value="")
        self.counts_var = tk.StringVar(value="")
        self.list_hint_var = tk.StringVar(value="")
        self.error_banner_var = tk.StringVar(value="")

        self._configure_window()
        self._build_layout()
        self._install_error_boundary()
        self.cookie_var.trace_add("write", self._on_cookie_changed)
        self.root.bind("<Unmap>", self._on_window_unmap)
        self.root.bind("<Map>", self._on_window_map)
        self.root.bind("<F5>", lambda _e: self._start_scan())
        self.root.bind("<Control-Return>", lambda _e: self._start_submit())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Destroy>", self._on_destroy)
        self._refresh_list_state()
        self._poll_queue()

    def _px(self, value: float) -> int:
        """Convert a size designed for 100% display scale to real pixels."""
        return round(value * self.scale)

    def _configure_window(self) -> None:
        px = self._px
        self.root.title(f"ITS IPD Auto-Submitter v{__version__}")
        room_w, room_h = (self.root.winfo_screenwidth() - 40, self.root.winfo_screenheight() - 90)
        self.root.geometry(f"{min(px(900), room_w)}x{min(px(780), room_h)}")
        self.root.minsize(min(px(760), room_w), min(px(680), room_h))
        self.root.configure(background=THEME_BG)

        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        flat = {"bordercolor": THEME_LINE, "lightcolor": THEME_LINE, "darkcolor": THEME_LINE}
        style.configure(".", background=THEME_BG, foreground=THEME_FG, font=("Segoe UI", 9), **flat)
        style.configure("TFrame", background=THEME_BG)
        style.configure("Card.TFrame", background=THEME_SURFACE)
        style.configure("TLabel", background=THEME_BG, foreground=THEME_FG)
        style.configure("Card.TLabel", background=THEME_SURFACE, foreground=THEME_FG)
        style.configure(
            "CardTitle.TLabel", background=THEME_SURFACE, foreground=THEME_CYAN, font=("Segoe UI", 10, "bold")
        )
        style.configure("CardMuted.TLabel", background=THEME_SURFACE, foreground=THEME_MUTED, font=("Segoe UI", 8))
        style.configure("Muted.TLabel", background=THEME_BG, foreground=THEME_MUTED, font=("Segoe UI", 8))
        style.configure("HintOk.TLabel", background=THEME_SURFACE, foreground=THEME_GREEN, font=("Segoe UI", 8))
        style.configure("HintWarn.TLabel", background=THEME_SURFACE, foreground=THEME_AMBER, font=("Segoe UI", 8))
        style.configure("Warn.TLabel", background=THEME_BG, foreground=THEME_AMBER)

        style.configure("TNotebook", background=THEME_BG, borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure(
            "TNotebook.Tab",
            background=THEME_BG,
            foreground=THEME_MUTED,
            padding=(px(14), px(6)),
            font=("Segoe UI", 9, "bold"),
            borderwidth=1,
            focuscolor=THEME_CYAN,
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", THEME_SURFACE), ("active", THEME_ROW)],
            foreground=[("selected", THEME_CYAN), ("active", THEME_FG)],
            lightcolor=[("selected", THEME_CYAN)],
            padding=[("selected", (px(14), px(6)))],
            expand=[("selected", (0, 0, 0, 0))],
        )

        button_looks = (
            ("TButton", "#1e293b", THEME_FG, THEME_BORDER, "#2c3b5a", "normal"),
            ("Primary.TButton", THEME_GREEN, THEME_INK, THEME_GREEN, "#6ee7b7", "bold"),
            ("Danger.TButton", "#991b1b", "#ffffff", THEME_RED, "#b91c1c", "bold"),
        )
        for name, back, fore, border, hover, weight in button_looks:
            style.configure(
                name,
                background=back,
                foreground=fore,
                bordercolor=border,
                lightcolor=back,
                darkcolor=back,
                focusthickness=px(1),
                focuscolor=back,
                font=("Segoe UI", 9, weight),
                padding=(px(10), px(4)),
            )
            style.map(
                name,
                background=[("disabled", THEME_SURFACE_ALT), ("active", hover)],
                foreground=[("disabled", THEME_BORDER)],
                bordercolor=[("disabled", THEME_LINE), ("focus", "#f8fafc")],
                lightcolor=[("disabled", THEME_SURFACE_ALT), ("focus", "#f8fafc"), ("active", hover)],
                darkcolor=[("disabled", THEME_SURFACE_ALT), ("focus", "#f8fafc"), ("active", hover)],
            )
        style.configure(
            "Link.TButton",
            background=THEME_BG,
            foreground=THEME_MUTED,
            bordercolor=THEME_BG,
            lightcolor=THEME_BG,
            darkcolor=THEME_BG,
            font=("Segoe UI", 8),
            padding=(px(6), px(1)),
        )
        style.map(
            "Link.TButton",
            background=[("active", THEME_SURFACE)],
            foreground=[("active", THEME_CYAN)],
            bordercolor=[("focus", THEME_CYAN)],
        )

        for name in ("TEntry", "TSpinbox"):
            style.configure(
                name,
                fieldbackground=THEME_SURFACE_ALT,
                foreground="#f8fafc",
                insertcolor=THEME_CYAN,
                arrowcolor=THEME_CYAN,
                background=THEME_SURFACE,
                padding=(px(6), px(3)),
                arrowsize=px(10),
            )
            style.map(
                name,
                bordercolor=[("focus", THEME_CYAN)],
                lightcolor=[("focus", THEME_CYAN)],
                darkcolor=[("focus", THEME_CYAN)],
                fieldbackground=[("disabled", THEME_ROW)],
                foreground=[("disabled", THEME_MUTED)],
            )

        # Image references must outlive the style, otherwise Tk draws empty indicators.
        self._check_images = make_pixel_check_images(self.root, self.scale)
        images = self._check_images
        style.element_create(
            "Pixel.indicator",
            "image",
            images["off"],
            ("disabled", "selected", images["on_disabled"]),
            ("disabled", images["off_disabled"]),
            ("focus", "selected", images["on_focus"]),
            ("focus", images["off_focus"]),
            ("selected", images["on"]),
        )
        for name, back in (("Card.TCheckbutton", THEME_SURFACE), ("Row.TCheckbutton", THEME_ROW)):
            style.layout(
                name,
                [
                    (
                        "Checkbutton.padding",
                        {
                            "sticky": "nswe",
                            "children": [
                                ("Pixel.indicator", {"side": "left", "sticky": ""}),
                                ("Checkbutton.label", {"side": "left", "sticky": "nswe"}),
                            ],
                        },
                    )
                ],
            )
            style.configure(name, background=back, foreground=THEME_FG, padding=0)
            style.map(name, background=[("active", back)], foreground=[("disabled", THEME_BORDER)])

        style.layout("Seg.TRadiobutton", style.layout("Toolbutton"))
        style.configure(
            "Seg.TRadiobutton",
            background=THEME_SURFACE_ALT,
            foreground=THEME_MUTED,
            padding=(px(10), px(3)),
            relief="flat",
        )
        style.map(
            "Seg.TRadiobutton",
            background=[("selected", THEME_CYAN), ("active", THEME_ROW)],
            foreground=[("selected", THEME_INK), ("active", THEME_FG)],
            bordercolor=[("focus", "#f8fafc"), ("selected", THEME_CYAN)],
            lightcolor=[("focus", "#f8fafc"), ("selected", THEME_CYAN)],
            darkcolor=[("focus", "#f8fafc"), ("selected", THEME_CYAN)],
        )
        style.configure(
            "Vertical.TScrollbar",
            background=THEME_LINE,
            troughcolor=THEME_SURFACE_ALT,
            arrowcolor=THEME_MUTED,
            arrowsize=px(12),
            gripcount=0,
        )
        style.map("Vertical.TScrollbar", background=[("disabled", THEME_SURFACE_ALT), ("active", THEME_BORDER)])
        style.configure(
            "Cyber.Horizontal.TProgressbar",
            troughcolor=THEME_SURFACE_ALT,
            background=THEME_CYAN,
            lightcolor=THEME_CYAN,
            darkcolor=THEME_CYAN,
            thickness=px(8),
        )

    def _install_error_boundary(self) -> None:
        def _tk_exception_handler(exc_type: type[BaseException], exc_value: BaseException, exc_tb: Any) -> None:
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
        px = self._px
        self.banner = PixelHackerBanner(
            self.root,
            title="ITS IPD Auto-Submitter",
            subtitle="Isi kuesioner IPD mata kuliah dan dosen SIAKAD ITS",
            height=px(84),
            scale=self.scale,
            on_error=self._on_animation_error,
        )
        self.banner.pack(fill=tk.X)
        self.top_accent = GradientAccentStrip(self.root, height=px(4))
        self.top_accent.pack(fill=tk.X)

        footer = ttk.Frame(self.root, padding=(px(12), px(4)))
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        cert_status = "Sectigo CA siap" if self.ca_cert_path else "System CA"
        ttk.Label(footer, text=f"Cookie hanya disimpan di RAM | TLS: {cert_status}", style="Muted.TLabel").pack(
            side=tk.LEFT
        )
        self.anim_btn = ttk.Button(
            footer, text="Animasi: ON", style="Link.TButton", cursor="hand2", command=self._toggle_animation
        )
        self.anim_btn.pack(side=tk.RIGHT)
        ttk.Button(
            footer,
            text="Repo referensi: HyggeHalcyon",
            style="Link.TButton",
            cursor="hand2",
            command=lambda: self._safe_open_url(REFERENCE_REPO_URL),
        ).pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=px(12), pady=(px(10), 0))
        self.main_tab = ttk.Frame(self.notebook, padding=px(8))
        self.log_tab = ttk.Frame(self.notebook, padding=px(8))
        self.guide_tab = ttk.Frame(self.notebook, padding=px(8))
        self.notebook.add(self.main_tab, text="Pengisian IPD")
        self.notebook.add(self.guide_tab, text="Panduan Ambil Cookie")
        self.notebook.add(self.log_tab, text="Log Aktivitas")

        self._build_main_tab(self.main_tab)
        self._build_log_tab(self.log_tab)
        self._build_guide_tab(self.guide_tab)

    def _card(self, parent: tk.Misc) -> tuple[tk.Frame, ttk.Frame]:
        """Return a bordered card and the padded frame inside it."""
        px = self._px
        border = tk.Frame(parent, background=THEME_SURFACE, highlightbackground=THEME_LINE, highlightthickness=px(1))
        inner = ttk.Frame(border, style="Card.TFrame", padding=(px(10), px(8)))
        inner.pack(fill=tk.BOTH, expand=True)
        return border, inner

    def _dark_text(self, parent: tk.Misc, **options: Any) -> tk.Text:
        """Create a read-only text area with a scrollbar that matches the theme on every platform."""
        frame = ttk.Frame(parent, style="Card.TFrame")
        text = tk.Text(
            frame,
            wrap=tk.WORD,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            insertbackground=THEME_CYAN,
            state=tk.DISABLED,
            **options,
        )
        bar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=bar.set)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        frame.pack(fill=tk.BOTH, expand=True)
        return text

    def _build_main_tab(self, parent: ttk.Frame) -> None:
        px = self._px
        cookie_card, cookie_inner = self._card(parent)
        cookie_card.pack(fill=tk.X, pady=(0, px(8)))
        self._build_cookie_form(cookie_inner)

        # Bottom controls are packed before the list so they stay visible when the window is short.
        action_bar = ttk.Frame(parent)
        action_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(8), 0))
        self.submit_btn = ttk.Button(
            action_bar, text="2. Kirim IPD", style="Primary.TButton", cursor="hand2", command=self._start_submit
        )
        self.submit_btn.pack(side=tk.RIGHT)
        self.stop_btn = ttk.Button(
            action_bar, text="Hentikan", style="Danger.TButton", cursor="hand2", command=self._request_stop
        )
        status_label = ttk.Label(action_bar, textvariable=self.status_var, justify=tk.LEFT)
        status_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, px(10)))
        status_label.bind("<Configure>", lambda e: status_label.configure(wraplength=e.width))

        self.progress = ttk.Progressbar(parent, mode="determinate", style="Cyber.Horizontal.TProgressbar")
        self.progress.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(8), 0))

        self.list_card, list_inner = self._card(parent)
        self.list_card.pack(fill=tk.BOTH, expand=True)
        self._build_item_list(list_inner)
        self._build_error_banner(parent)

    def _build_cookie_form(self, parent: ttk.Frame) -> None:
        px = self._px
        self.cookie_form = ttk.Frame(parent, style="Card.TFrame")
        self.cookie_form.pack(fill=tk.X)

        head = ttk.Frame(self.cookie_form, style="Card.TFrame")
        head.pack(fill=tk.X, pady=(0, px(6)))
        ttk.Label(head, text="Cookie sesi SIAKAD ITS", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Muat settings.py / .env", cursor="hand2", command=self._load_local_config_file).pack(
            side=tk.RIGHT
        )
        ttk.Button(
            head, text="Buka SIAKAD ITS", cursor="hand2", command=lambda: self._safe_open_url(SIAKAD_HOME_URL)
        ).pack(side=tk.RIGHT, padx=(0, px(6)))

        entry_row = ttk.Frame(self.cookie_form, style="Card.TFrame")
        entry_row.pack(fill=tk.X)
        self.scan_btn = ttk.Button(
            entry_row,
            text="1. Cek Sesi & Daftar IPD",
            style="Primary.TButton",
            cursor="hand2",
            command=self._start_scan,
        )
        self.scan_btn.pack(side=tk.RIGHT, padx=(px(6), 0))
        ttk.Button(entry_row, text="Hapus", cursor="hand2", command=self._clear_cookie).pack(
            side=tk.RIGHT, padx=(px(6), 0)
        )
        ttk.Button(entry_row, text="Tempel", cursor="hand2", command=self._paste_cookie).pack(
            side=tk.RIGHT, padx=(px(6), 0)
        )
        self.cookie_entry = ttk.Entry(entry_row, textvariable=self.cookie_var, show="*", font=("Segoe UI", 9))
        self.cookie_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.cookie_entry.bind("<Return>", lambda _e: self._start_scan())

        meta = ttk.Frame(self.cookie_form, style="Card.TFrame")
        meta.pack(fill=tk.X, pady=(px(6), 0))
        ttk.Checkbutton(
            meta,
            text=" Sembunyikan teks",
            variable=self.mask_cookie_var,
            command=self._toggle_cookie_mask,
            style="Card.TCheckbutton",
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(px(10), 0))
        self.cookie_hint_label = ttk.Label(meta, textvariable=self.cookie_hint_var, style="HintWarn.TLabel")
        self.cookie_hint_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.cookie_hint_label.bind("<Configure>", lambda e: self.cookie_hint_label.configure(wraplength=e.width))

        self.session_bar = ttk.Frame(parent, style="Card.TFrame")
        ttk.Label(self.session_bar, textvariable=self.session_var, style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.rescan_btn = ttk.Button(
            self.session_bar, text="Cek ulang (F5)", cursor="hand2", command=self._start_scan
        )
        self.rescan_btn.pack(side=tk.RIGHT)
        self.change_cookie_btn = ttk.Button(
            self.session_bar, text="Ganti cookie", cursor="hand2", command=self._expand_cookie_form
        )
        self.change_cookie_btn.pack(side=tk.RIGHT, padx=(0, px(6)))

    def _expand_cookie_form(self) -> None:
        self.session_bar.pack_forget()
        self.cookie_form.pack(fill=tk.X)

    def _collapse_cookie_form(self) -> None:
        self.cookie_form.pack_forget()
        self.session_bar.pack(fill=tk.X)

    def _build_item_list(self, parent: ttk.Frame) -> None:
        px = self._px
        head = ttk.Frame(parent, style="Card.TFrame")
        head.pack(fill=tk.X)
        ttk.Label(head, text="Daftar IPD", style="CardTitle.TLabel").pack(side=tk.LEFT, padx=(0, px(12)))
        for value, label in SCOPE_OPTIONS:
            ttk.Radiobutton(
                head,
                text=label,
                value=value,
                variable=self.scope_var,
                style="Seg.TRadiobutton",
                cursor="hand2",
                command=self._on_scope_changed,
            ).pack(side=tk.LEFT)
        ttk.Label(head, textvariable=self.counts_var, style="CardMuted.TLabel").pack(side=tk.RIGHT)

        bulk = ttk.Frame(parent, style="Card.TFrame")
        bulk.pack(fill=tk.X, pady=(px(8), px(6)))
        self.select_all_check = ttk.Checkbutton(
            bulk,
            text=" Pilih semua",
            variable=self.select_all_var,
            command=self._toggle_select_all,
            style="Card.TCheckbutton",
            cursor="hand2",
        )
        self.select_all_check.pack(side=tk.LEFT, padx=(px(8), px(14)))
        self.bulk_picker = ScorePicker(bulk, variable=self.rating_var, scale=self.scale, background=THEME_SURFACE)
        self.bulk_picker.pack(side=tk.LEFT, padx=(0, px(10)))
        self.apply_btn = ttk.Button(
            bulk, text="Terapkan ke yang dicentang", cursor="hand2", command=self._apply_bulk_answer
        )
        self.apply_btn.pack(side=tk.RIGHT, padx=(px(8), 0))
        ttk.Label(bulk, text="Komentar:", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, px(6)))
        self.bulk_comment_entry = ttk.Entry(bulk, textvariable=self.comment_var, width=8, font=("Segoe UI", 9))
        self.bulk_comment_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)

        options = ttk.Frame(parent, style="Card.TFrame")
        options.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(8), 0))
        for text, variable in (
            (" Kunci permanen", self.permanent_var),
            (" Dosen baru langsung diisi", self.fill_new_var),
            (" Log debug", self.debug_var),
        ):
            ttk.Checkbutton(options, text=text, variable=variable, style="Card.TCheckbutton", cursor="hand2").pack(
                side=tk.LEFT, padx=(0, px(16))
            )
        ttk.Label(options, text="Jeda (detik):", style="Card.TLabel").pack(side=tk.LEFT, padx=(0, px(4)))
        ttk.Spinbox(
            options, from_=0.0, to=5.0, increment=0.1, width=5, textvariable=self.delay_var, font=("Segoe UI", 9)
        ).pack(side=tk.LEFT)

        self.list_hint_label = ttk.Label(parent, textvariable=self.list_hint_var, style="CardMuted.TLabel")
        self.list_hint_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(6), 0))
        self.list_hint_label.bind("<Configure>", lambda e: self.list_hint_label.configure(wraplength=e.width))

        self.scroll = ScrollArea(parent)
        self.item_header = ItemHeader(parent, scale=self.scale, scrollbar_width=self.scroll.bar_width)
        self.scroll.pack(fill=tk.BOTH, expand=True)
        self.empty_label = tk.Label(
            self.scroll.body,
            text=EMPTY_LIST_TEXT,
            background=THEME_SURFACE,
            foreground=THEME_MUTED,
            font=("Segoe UI", 10),
            justify=tk.LEFT,
            pady=px(18),
        )
        self.empty_label.pack(anchor=tk.CENTER)

    def _build_error_banner(self, parent: ttk.Frame) -> None:
        px = self._px
        self.error_banner_frame = tk.Frame(
            parent,
            background="#2c121b",
            highlightbackground=THEME_RED,
            highlightthickness=px(1),
            padx=px(10),
            pady=px(6),
        )
        ttk.Button(self.error_banner_frame, text="Tutup", cursor="hand2", command=self._hide_error_banner).pack(
            side=tk.RIGHT, padx=(px(6), 0)
        )
        ttk.Button(
            self.error_banner_frame, text="Detail & Solusi", cursor="hand2", command=self._open_error_detail_dialog
        ).pack(side=tk.RIGHT, padx=(px(6), 0))
        self.error_banner_label = tk.Label(
            self.error_banner_frame,
            textvariable=self.error_banner_var,
            background="#2c121b",
            foreground="#fecaca",
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.error_banner_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.error_banner_label.bind(
            "<Configure>", lambda e: self.error_banner_label.configure(wraplength=e.width - px(8))
        )

    def _build_log_tab(self, parent: ttk.Frame) -> None:
        px = self._px
        card, inner = self._card(parent)
        card.pack(fill=tk.BOTH, expand=True)
        head = ttk.Frame(inner, style="Card.TFrame")
        head.pack(fill=tk.X, pady=(0, px(6)))
        ttk.Label(head, text="Log aktivitas", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Bersihkan Log", cursor="hand2", command=self._clear_log).pack(side=tk.RIGHT)
        ttk.Button(head, text="Salin Log", cursor="hand2", command=self._copy_log).pack(
            side=tk.RIGHT, padx=(0, px(6))
        )
        self.log_text = self._dark_text(
            inner, font=("Consolas", 9), background="#070c17", foreground="#cbd5e1", padx=px(8), pady=px(6)
        )
        self.log_text.tag_configure("success", foreground=THEME_GREEN)
        self.log_text.tag_configure("info", foreground=THEME_CYAN)
        self.log_text.tag_configure("warn", foreground=THEME_AMBER)
        self.log_text.tag_configure("error", foreground=THEME_RED)

    def _build_guide_tab(self, parent: ttk.Frame) -> None:
        px = self._px
        card, inner = self._card(parent)
        card.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(inner, style="Card.TFrame")
        top.pack(fill=tk.X, pady=(0, px(8)))
        ttk.Button(
            top,
            text="Buka SIAKAD ITS (home.php)",
            style="Primary.TButton",
            cursor="hand2",
            command=lambda: self._safe_open_url(SIAKAD_HOME_URL),
        ).pack(side=tk.LEFT, padx=(0, px(8)))
        ttk.Button(
            top, text="Kembali ke Pengisian IPD", cursor="hand2", command=lambda: self.notebook.select(self.main_tab)
        ).pack(side=tk.LEFT)

        guide_box = self._dark_text(
            inner, font=("Segoe UI", 10), background=THEME_SURFACE, foreground=THEME_FG, padx=px(4), pady=px(4)
        )
        guide_box.tag_configure("heading", foreground=THEME_CYAN, font=("Segoe UI", 10, "bold"))
        guide_box.configure(state=tk.NORMAL)
        for block in GUIDE_TEXT.strip().split("\n\n"):
            title, _sep, body = block.partition("\n")
            guide_box.insert(tk.END, title + "\n", "heading")
            guide_box.insert(tk.END, body + "\n\n" if body else "\n")
        guide_box.configure(state=tk.DISABLED)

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
        self.anim_btn.configure(text="Animasi: ON" if new_state else "Animasi: OFF")

    def _on_window_unmap(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self.banner.set_paused(True)
            self.top_accent.set_paused(True)

    def _on_window_map(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self.banner.set_paused(False)
            self.top_accent.set_paused(False)

    def _on_animation_error(self, exc: Exception) -> None:
        self.anim_enabled_var.set(False)
        self.anim_btn.configure(text="Animasi: OFF")
        self._append_log("warn", f"[!] Animasi latar dinonaktifkan otomatis karena error grafis: {exc}")

    def _on_close(self) -> None:
        if self._running and not messagebox.askyesno(
            "Proses masih berjalan",
            "Aplikasi masih menghubungi SIAKAD ITS. IPD yang sedang dikirim bisa jadi sudah tersimpan.\n\n"
            "Tetap tutup aplikasi?",
            default=messagebox.NO,
        ):
            return
        self.root.destroy()

    def _on_destroy(self, event: tk.Event[tk.Misc]) -> None:
        if event.widget is self.root:
            self.cancel_event.set()
            self.root.after_cancel(self._poll_id)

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
                suggestion="Perbaiki sintaks settings.py/.env atau tempel cookie langsung melalui tombol Tempel.",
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
        if not self.error_banner_frame.winfo_manager():
            self.error_banner_frame.pack(fill=tk.X, pady=(0, self._px(8)), before=self.list_card)

    def _hide_error_banner(self) -> None:
        self.error_banner_frame.pack_forget()

    def _open_dialog(self, title: str, width: int, height: int) -> tuple[tk.Toplevel, ttk.Frame]:
        """Create a modal dialog centred over the main window."""
        px = self._px
        win = tk.Toplevel(self.root)
        win.title(title)
        width = min(px(width), self.root.winfo_screenwidth() - 40)
        height = min(px(height), self.root.winfo_screenheight() - 90)
        x = max(0, self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2)
        y = max(0, self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.configure(background=THEME_BG)
        win.transient(self.root)
        win.bind("<Escape>", lambda _e: win.destroy())
        frame = ttk.Frame(win, padding=(px(14), px(12)))
        frame.pack(fill=tk.BOTH, expand=True)
        return win, frame

    def _open_error_detail_dialog(self) -> None:
        if self.last_error is None:
            return
        report = self.last_error
        px = self._px
        win, frame = self._open_dialog(f"Detail Error - {report.code}", 620, 360)

        ttk.Label(
            frame, text=f"[{report.code}] {report.title}", font=("Segoe UI", 11, "bold"), foreground=THEME_RED
        ).pack(anchor=tk.W, pady=(0, px(8)))

        btn_row = ttk.Frame(frame)
        btn_row.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(10), 0))
        box = self._dark_text(
            frame, font=("Consolas", 9), background="#070c17", foreground=THEME_FG, height=5, padx=px(8), pady=px(6)
        )
        box.configure(state=tk.NORMAL)
        box.insert(tk.END, report.format_for_copy())
        box.configure(state=tk.DISABLED)

        def copy_report() -> None:
            self.root.clipboard_clear()
            self.root.clipboard_append(report.format_for_copy())
            self.status_var.set("Detail error (tanpa cookie) disalin ke clipboard.")

        ttk.Button(btn_row, text="Salin Laporan Error (Aman)", cursor="hand2", command=copy_report).pack(side=tk.LEFT)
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

    def _in_scope(self, row: ItemRow) -> bool:
        return self.scope_var.get() in ("all", row.kind)

    def _sorted_rows(self) -> list[ItemRow]:
        """Rows in SIAKAD course order, each course followed by its lecturers."""
        return sorted(self.rows.values(), key=lambda r: (self._course_order[r.course.code], r.kind != "mk"))

    def _rows_to_send(self) -> list[ItemRow]:
        return [row for row in self._sorted_rows() if self._in_scope(row) and row.choice().send]

    def _add_row(self, event: ItemEvent) -> ItemRow:
        self._course_order.setdefault(event.course.code, len(self._course_order))
        default = ItemChoice(rating=self.rating_var.get(), comment=self.comment_var.get())
        row = ItemRow(
            self.scroll.body,
            event,
            choice=self._kept_choices.get(event.key, default),
            scale=self.scale,
            on_change=self._refresh_list_state,
            on_focus=self.scroll.see,
        )
        row.set_locked(self._running)
        self.rows[event.key] = row
        self._schedule_reflow()
        return row

    def _clear_rows(self) -> None:
        """Drop the list but remember unsent answers so a re-check does not lose them."""
        for key, row in self.rows.items():
            if row.is_pending:
                self._kept_choices[key] = row.choice()
            else:
                self._kept_choices.pop(key, None)
            row.destroy()
        self.rows.clear()
        self._course_order.clear()

    def _schedule_reflow(self) -> None:
        if not self._reflow_pending:
            self._reflow_pending = True
            self.root.after_idle(self._reflow_rows)

    def _reflow_rows(self) -> None:
        self._reflow_pending = False
        self.empty_label.pack_forget()
        for row in self.rows.values():
            row.pack_forget()
        visible = [row for row in self._sorted_rows() if self._in_scope(row)]
        for row in visible:
            row.pack(fill=tk.X, pady=(0, self._px(2)))
        if visible:
            self.item_header.pack(fill=tk.X, pady=(0, self._px(4)), before=self.scroll)
        else:
            self.item_header.pack_forget()
            if self._scanning:
                text = "Membaca daftar dari SIAKAD ITS..."
            elif self.rows:
                text = "Tidak ada IPD di pilihan ini."
            else:
                text = EMPTY_LIST_TEXT
            self.empty_label.configure(text=text)
            self.empty_label.pack(anchor=tk.CENTER)
        self._refresh_list_state()

    def _refresh_list_state(self) -> None:
        """Sync counters, hints, and button states with the rows on screen."""
        rows = list(self.rows.values())
        visible_editable = [row for row in rows if self._in_scope(row) and row.is_pending]
        count = len(self._rows_to_send())

        self.select_all_var.set(bool(visible_editable) and all(r.send_var.get() for r in visible_editable))
        self.select_all_check.state(["disabled" if self._running or not visible_editable else "!disabled"])
        self.apply_btn.state(["disabled" if self._running or not count else "!disabled"])
        self.submit_btn.configure(text=f"2. Kirim {count} IPD" if count else "2. Kirim IPD")
        self.submit_btn.state(["disabled" if self._running or not count else "!disabled"])

        if rows:
            courses = sum(row.kind == "mk" for row in rows)
            pending = sum(row.is_pending for row in rows)
            self.counts_var.set(f"{courses} mata kuliah | {len(rows) - courses} dosen | {pending} belum diisi")
        else:
            self.counts_var.set("")

        with_lecturers = {row.course.code for row in rows if row.kind == "dosen"}
        no_lecturers = [row for row in rows if row.kind == "mk" and row.course.code not in with_lecturers]
        if any(row.is_pending for row in no_lecturers):
            hint = "Dosen dari mata kuliah yang belum diisi biasanya baru muncul setelah IPD mata kuliahnya terkirim."
        elif not self._running and any(row.status == ITEM_SENT for row in no_lecturers):
            hint = "Klik Cek ulang untuk memuat dosen dari mata kuliah yang baru terkirim."
        else:
            hint = ""
        self.list_hint_var.set(hint)

    def _on_scope_changed(self) -> None:
        self._reflow_rows()
        self.scroll.scroll_to_top()

    def _toggle_select_all(self) -> None:
        wanted = self.select_all_var.get()
        for row in self.rows.values():
            if self._in_scope(row) and row.is_editable:
                row.send_var.set(wanted)
        self._refresh_list_state()

    def _apply_bulk_answer(self) -> None:
        rows = self._rows_to_send()
        for row in rows:
            row.rating_var.set(self.rating_var.get())
            row.comment_var.set(self.comment_var.get())
        self.status_var.set(
            f"Nilai {self.rating_var.get()} dan komentar diterapkan ke {len(rows)} IPD yang dicentang."
        )

    def _set_running_state(self, running: bool) -> None:
        self._running = running
        state = "disabled" if running else "!disabled"
        for button in (self.scan_btn, self.rescan_btn, self.change_cookie_btn):
            button.state([state])
        for row in self.rows.values():
            row.set_locked(running)
        if running:
            self.stop_btn.state(["!disabled"])
            self.stop_btn.pack(side=tk.RIGHT, padx=(0, self._px(8)))
            self.progress.configure(value=0, maximum=1)
        else:
            self._scanning = False
            self.stop_btn.pack_forget()
            for row in self.rows.values():
                if row.status == ITEM_SENDING:
                    row.set_status(
                        ITEM_FAILED, "Terputus saat mengirim. Klik Cek ulang untuk melihat status di SIAKAD."
                    )
        self._refresh_list_state()

    def _build_config(self, *, dry_run: bool) -> AppConfig:
        if not self.cookie_var.get().strip():
            raise ValueError("Cookie masih kosong. Salin dari browser, lalu klik Tempel.")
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
            only="all" if dry_run else self.scope_var.get(),
            ca_cert_path=self.ca_cert_path,
            debug=bool(self.debug_var.get()),
        )
        cfg.validate()
        return cfg

    def _validated_config(self, *, dry_run: bool) -> AppConfig | None:
        try:
            return self._build_config(dry_run=dry_run)
        except ValueError as exc:
            report = UiErrorReport(
                code="ERR_CONFIG",
                title="Input Tidak Valid",
                message=str(exc),
                suggestion="Periksa header Cookie, skor (1-4), dan jeda detik pada form sebelum memulai.",
            )
            self._show_error_banner(report)
            self._append_log("error", f"[-] [{report.code}] {report.message}")
            return None

    def _start_scan(self) -> None:
        """Read the session and every questionnaire status without submitting anything."""
        if self._running:
            return
        config = self._validated_config(dry_run=True)
        if config is None:
            self._expand_cookie_form()
            return
        self._clear_rows()
        self._scanned_cookie = config.cookie
        self._scanning = True
        self._reflow_rows()
        self._launch_worker(config, None, "Mengecek sesi dan daftar IPD...")

    def _start_submit(self) -> None:
        """Submit the checked items after the user confirms the exact answers."""
        if self._running or not self._rows_to_send():
            return
        config = self._validated_config(dry_run=False)
        if config is None:
            return
        if config.cookie != self._scanned_cookie:
            self._show_error_banner(
                UiErrorReport(
                    code="ERR_COOKIE_CHANGED",
                    title="Cookie Berubah",
                    message="Daftar ini dibaca dengan cookie lain. Klik Cek Sesi & Daftar IPD dulu.",
                    suggestion="Nilai dan komentar yang belum dikirim tetap tersimpan setelah daftar dibaca ulang.",
                )
            )
            return
        rows = self._rows_to_send()
        if not self._confirm_submit(rows, config):
            return
        sending = {row.key for row in rows}
        choices = {key: dataclasses.replace(row.choice(), send=key in sending) for key, row in self.rows.items()}
        self._launch_worker(config, choices, f"Mengirim {len(rows)} IPD ke SIAKAD ITS...")

    def _confirm_submit(self, rows: list[ItemRow], config: AppConfig) -> bool:
        """Show every answer that is about to be sent and return True only on an explicit click."""
        px = self._px
        win, frame = self._open_dialog("Konfirmasi Kirim IPD", 640, 460)
        confirmed = False

        def confirm() -> None:
            nonlocal confirmed
            confirmed = True
            win.destroy()

        ttk.Label(frame, text=f"Kirim {len(rows)} IPD ini ke SIAKAD ITS?", font=("Segoe UI", 12, "bold")).pack(
            anchor=tk.W, pady=(0, px(8))
        )

        buttons = ttk.Frame(frame)
        buttons.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(10), 0))
        ttk.Button(
            buttons, text=f"Kirim {len(rows)} IPD", style="Primary.TButton", cursor="hand2", command=confirm
        ).pack(side=tk.RIGHT)
        cancel_btn = ttk.Button(buttons, text="Batal (Esc)", cursor="hand2", command=win.destroy)
        cancel_btn.pack(side=tk.RIGHT, padx=(0, px(8)))

        notes = [
            "Kunci permanen aktif: jawaban tidak bisa diubah lagi setelah terkirim."
            if config.permanent
            else "Mode draft: jawaban dikirim tanpa kunci permanen."
        ]
        if self.fill_new_var.get() and config.only == "all":
            notes.append(f"Dosen yang baru muncul langsung diisi nilai {config.rating} tanpa Anda tinjau dulu.")
        note_label = ttk.Label(frame, text="\n".join(notes), style="Warn.TLabel", justify=tk.LEFT)
        note_label.pack(side=tk.BOTTOM, fill=tk.X, pady=(px(10), 0))
        note_label.bind("<Configure>", lambda e: note_label.configure(wraplength=e.width))

        box = self._dark_text(
            frame,
            font=("Segoe UI", 9),
            background=THEME_SURFACE,
            foreground=THEME_FG,
            height=5,
            padx=px(10),
            pady=px(8),
        )
        for value, color in RATING_COLORS.items():
            box.tag_configure(f"score{value}", foreground=color, font=("Consolas", 9, "bold"))
        box.tag_configure("name", lmargin2=px(28))
        box.tag_configure("muted", foreground=THEME_MUTED, lmargin1=px(28), lmargin2=px(28))
        box.configure(state=tk.NORMAL)
        for row in rows:
            choice = row.choice()
            detail = "Mata kuliah" if row.kind == "mk" else f"Dosen | {row.course.name}"
            box.insert(tk.END, f"[{choice.rating}] ", f"score{choice.rating}")
            box.insert(tk.END, f"{row.name}\n", "name")
            box.insert(tk.END, f"{detail}\n", "muted")
            if choice.comment:
                box.insert(tk.END, f"Komentar: {choice.comment}\n", "muted")
        box.configure(state=tk.DISABLED)

        cancel_btn.focus_set()
        win.wait_visibility()
        win.grab_set()
        self.root.wait_window(win)
        return confirmed

    def _launch_worker(self, config: AppConfig, choices: dict[str, ItemChoice] | None, status: str) -> None:
        self._hide_error_banner()
        self.cancel_event.clear()
        self._set_running_state(True)
        self.status_var.set(status)
        self._append_log("info", f"[*] {status}")
        self.worker_thread = threading.Thread(
            target=self._worker_run, args=(config, choices, bool(self.fill_new_var.get())), daemon=True
        )
        self.worker_thread.start()

    def _request_stop(self) -> None:
        if not self.cancel_event.is_set():
            self.cancel_event.set()
            self.stop_btn.state(["disabled"])
            self.status_var.set("Menghentikan proses setelah request saat ini selesai...")
            self.log_queue.put(("warn", "[!] Permintaan hentikan diterima, menunggu request aktif selesai..."))

    def _worker_run(self, config: AppConfig, choices: dict[str, ItemChoice] | None, fill_new: bool) -> None:
        logger = QueueLogger(self.log_queue)
        try:
            runner = IPDRunner(
                config,
                logger=logger,
                cancel_event=self.cancel_event,
                choices=choices,
                fill_new=fill_new,
                on_event=lambda event: self.log_queue.put(("__ITEM__", event)),
                on_progress=lambda done, total: self.log_queue.put(("__PROGRESS__", (done, total))),
            )
            summary = runner.run()
            self.log_queue.put(("__DONE__", (config, summary)))
        except RunCancelled as exc:
            logger.warn("%s", exc.message)
            self.log_queue.put(
                (
                    "__CANCELLED__",
                    "Proses dihentikan. IPD yang sudah terkirim tetap tersimpan. Klik Cek ulang untuk status terbaru.",
                )
            )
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
            pending = summary.courses_dry_run + summary.lecturers_dry_run
            if not summary.courses_total:
                return "Sesi valid, tetapi SIAKAD tidak menampilkan mata kuliah untuk diisi."
            if not pending:
                return "Semua IPD yang terbaca sudah terisi."
            return f"{pending} IPD belum diisi. Atur nilai dan komentarnya, lalu klik Kirim."
        sent = summary.courses_submitted + summary.lecturers_submitted
        failed = summary.courses_failed + summary.lecturers_failed
        text = f"{sent} IPD terkirim, {failed} gagal."
        if summary.lecturers_new:
            return f"{text} {summary.lecturers_new} dosen baru muncul: beri nilai, lalu klik Kirim lagi."
        return f"{text} Klik Cek ulang untuk memastikan statusnya di SIAKAD."

    def _handle_item_event(self, event: ItemEvent) -> None:
        row = self.rows.get(event.key)
        if row is None:
            if not self._scanning and event.status == ITEM_FILLED:
                return  # Already listed under its questionnaire link, or nothing the user can act on.
            row = self._add_row(event)
        else:
            row.apply_event(event)
        if not self._scanning:
            if event.status == ITEM_OPEN:
                row.set_status(ITEM_NEW)
            elif event.status == ITEM_SENDING:
                self.scroll.see(row)
        self._refresh_list_state()

    def _handle_done(self, config: AppConfig, summary: RunSummary) -> None:
        self._set_running_state(False)
        self.status_var.set(self._format_done_status(config, summary))
        if config.dry_run:
            term = SEMESTER_NAMES.get(summary.semester_term, summary.semester_term)
            year = int(summary.tahun_ajaran)
            self.session_var.set(f"Sesi aktif: {term} {year}/{year + 1}")
            self._collapse_cookie_form()
            self._schedule_reflow()
        if summary.has_failures:
            first = summary.failures[0]
            all_lines = "\n".join(f"- [{f.code}] {f.scope} '{f.target}': {f.message}" for f in summary.failures)
            self._show_error_banner(
                UiErrorReport(
                    code=first.code,
                    title=f"Selesai dengan {len(summary.failures)} item gagal",
                    message=first.message,
                    suggestion=first.suggestion or "Jalankan ulang; item yang sudah terisi akan dilewati otomatis.",
                    technical_detail=all_lines,
                )
            )

    def _poll_queue(self) -> None:
        try:
            while True:
                level, payload = self.log_queue.get_nowait()
                if level == "__ITEM__":
                    self._handle_item_event(payload)
                elif level == "__PROGRESS__":
                    done, total = payload
                    self.progress.configure(maximum=max(1, total), value=done)
                elif level == "__DONE__":
                    self._handle_done(*payload)
                elif level == "__CANCELLED__":
                    self._set_running_state(False)
                    self._schedule_reflow()
                    self.status_var.set(str(payload))
                elif level == "__ERROR__":
                    report: UiErrorReport = payload
                    self._set_running_state(False)
                    self._schedule_reflow()
                    self.status_var.set(report.title)
                    self._show_error_banner(report)
                    if report.code in ("ERR_SESSION", "ERR_WAF_BLOCKED"):
                        self._expand_cookie_form()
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
                self._poll_id = self.root.after(60, self._poll_queue)
            except tk.TclError:
                pass


def launch_gui() -> int:
    """Start the Tkinter desktop application with global crash guards."""
    app_dir = get_runtime_app_dir()

    def _global_excepthook(exc_type: type[BaseException], exc_value: BaseException, exc_tb: Any) -> None:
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
