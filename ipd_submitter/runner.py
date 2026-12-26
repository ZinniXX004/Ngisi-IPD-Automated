"""Core workflow runner for SIAKAD ITS course (MK) and lecturer (Dosen) IPD forms."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ipd_submitter.client import HttpResponse, SiakadClient
from ipd_submitter.config import VALID_RATINGS, AppConfig
from ipd_submitter.errors import (
    FailureRecord,
    HtmlParseError,
    HttpStatusError,
    IPDError,
    RunCancelled,
    SessionError,
    WafBlockedError,
)
from ipd_submitter.logger import Logger, log as default_log
from ipd_submitter.parser import (
    Course,
    DEFAULT_DO_FIELDS,
    DEFAULT_MK_FIELDS,
    Form2Data,
    is_course_already_filled,
    is_lecturer_already_filled,
    is_session_invalid,
    parse_courses,
    parse_form2,
    parse_period,
    resolve_lecturer_name,
    summarize_page_diagnostics,
)


HOME_PATH = "home.php"
COURSE_IPD_PATH = "ipd_kuesionermk.php"
LECTURER_IPD_PATH = "ipd_kuesionerdosen.php"

ITEM_OPEN = "open"
ITEM_FILLED = "filled"
ITEM_SENDING = "sending"
ITEM_SENT = "sent"
ITEM_FAILED = "failed"


def course_key(course: Course) -> str:
    return f"mk|{course.code}"


def lecturer_key(course: Course, link: str) -> str:
    return f"dosen|{course.code}|{link}"


@dataclass(frozen=True)
class ItemChoice:
    """The user's answer for one questionnaire; send=False leaves it untouched on SIAKAD."""

    rating: int
    comment: str = ""
    send: bool = True

    def __post_init__(self) -> None:
        if self.rating not in VALID_RATINGS:
            raise ValueError(f"rating harus bernilai 1..4, diterima: {self.rating!r}")


@dataclass(frozen=True)
class ItemEvent:
    """Status change of one course or lecturer questionnaire, reported while a run is in progress."""

    key: str
    kind: str
    status: str
    name: str
    course: Course
    questions: int = 0
    message: str = ""


@dataclass
class RunSummary:
    """Counters and isolated failure records summarizing an IPD run."""

    semester_term: str = ""
    tahun_ajaran: str = ""
    courses_total: int = 0
    courses_already_filled: int = 0
    courses_submitted: int = 0
    courses_dry_run: int = 0
    courses_failed: int = 0
    lecturers_already_filled: int = 0
    lecturers_submitted: int = 0
    lecturers_dry_run: int = 0
    lecturers_failed: int = 0
    lecturers_new: int = 0
    failures: list[FailureRecord] = field(default_factory=list)

    @property
    def has_failures(self) -> bool:
        return self.courses_failed > 0 or self.lecturers_failed > 0


def _http_status_suggestion(status_code: int) -> str:
    if status_code in (401, 403):
        return (
            "Sesi mungkin ditolak server atau WAF. Buka ulang akademik.its.ac.id di browser, "
            "reload (F5), lalu salin ulang seluruh header Cookie termasuk cookie TS*."
        )
    if status_code == 404:
        return "Endpoint SIAKAD tidak ditemukan (404). Pastikan URL SIAKAD ITS tidak berubah."
    if status_code == 429:
        return "Terlalu banyak request dalam waktu singkat (429). Naikkan jeda antar submit ke 1.5 - 2.0 detik."
    if status_code >= 500:
        return "Server SIAKAD ITS sedang mengalami gangguan sementara (5xx). Tunggu 1-2 menit lalu coba lagi."
    return "Periksa koneksi dan status halaman akademik.its.ac.id di browser Anda."


class IPDRunner:
    """Orchestrates session check, course IPD submission, and lecturer IPD submission."""

    def __init__(
        self,
        config: AppConfig,
        client: SiakadClient | None = None,
        logger: Logger = default_log,
        cancel_event: threading.Event | None = None,
        choices: Mapping[str, ItemChoice] | None = None,
        fill_new: bool = True,
        on_event: Callable[[ItemEvent], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Without choices every open item gets config.rating and config.comment (CLI behaviour).

        With choices only the listed items are sent. fill_new decides whether a lecturer missing from
        choices is filled with the config values or only reported through on_event.
        """
        self.config = config
        self.logger = logger
        self.cancel_event = cancel_event
        self.choices = choices
        self.fill_new = fill_new
        self.on_event = on_event
        self.on_progress = on_progress
        self.client = client or SiakadClient(
            base_url=config.base_url,
            raw_cookie=config.cookie,
            timeout=config.timeout,
            ca_cert_path=config.ca_cert_path,
            proxy=config.proxy,
        )

    def _emit(
        self,
        key: str,
        kind: str,
        status: str,
        name: str,
        course: Course,
        *,
        questions: int = 0,
        message: str = "",
    ) -> None:
        if self.on_event is not None:
            self.on_event(ItemEvent(key, kind, status, name, course, questions, message))

    def _report_progress(self, done: int, total: int) -> None:
        if self.on_progress is not None:
            self.on_progress(done, total)

    def _default_answer(self) -> ItemChoice:
        return ItemChoice(rating=self.config.rating, comment=self.config.comment)

    def _answer_for(self, key: str, *, default_if_unknown: bool) -> ItemChoice | None:
        """Return the answer to send for an item, or None when it must not be sent."""
        if self.choices is None:
            return self._default_answer()
        choice = self.choices.get(key)
        if choice is None:
            return self._default_answer() if default_if_unknown else None
        return choice if choice.send else None

    def _has_chosen_lecturer(self, course: Course) -> bool:
        prefix = lecturer_key(course, "")
        return any(key.startswith(prefix) and choice.send for key, choice in (self.choices or {}).items())

    def _check_cancelled(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise RunCancelled("Proses dihentikan oleh pengguna.")

    def _assert_valid_response(self, res: HttpResponse, context: str) -> None:
        if self.config.debug:
            self.logger.info(
                "[DEBUG] %s -> HTTP %d | %s",
                context,
                res.status_code,
                summarize_page_diagnostics(res.text, res.url),
            )
        if res.status_code != 200:
            raise HttpStatusError(
                f"Server mengembalikan HTTP {res.status_code} saat {context}.",
                suggestion=_http_status_suggestion(res.status_code),
                technical_detail=f"HTTP {res.status_code} @ {res.url}",
            )
        reason = is_session_invalid(res.text, res.url)
        if reason:
            if "human visitor" in reason.lower() or "waf" in reason.lower():
                raise WafBlockedError(
                    reason,
                    suggestion=(
                        "Buka akademik.its.ac.id/home.php di browser, muat ulang (F5), "
                        "salin ulang seluruh header Cookie (termasuk semua TS*), dan naikkan jeda menjadi 1.0 - 1.5 detik."
                    ),
                    technical_detail=summarize_page_diagnostics(res.text, res.url),
                )
            raise SessionError(
                reason,
                suggestion=(
                    "Login ulang ke https://akademik.its.ac.id/home.php di browser Anda, "
                    "buka F12 -> Network -> home.php, lalu salin seluruh header Cookie terbaru."
                ),
                technical_detail=summarize_page_diagnostics(res.text, res.url),
            )

    def verify_session(self) -> tuple[str, str]:
        """Validate session cookie on home.php and resolve (semester_term, tahun_ajaran)."""
        res = self.client.get(HOME_PATH, retry_transient=True)
        self._assert_valid_response(res, "memeriksa sesi di home.php")

        if self.config.semester_term and self.config.tahun_ajaran:
            self.logger.success("Sesi SIAKAD ITS valid.")
            self.logger.info(
                "Menggunakan periode override: semesterTerm=%s, thnAjaran=%s",
                self.config.semester_term,
                self.config.tahun_ajaran,
            )
            return self.config.semester_term, self.config.tahun_ajaran

        try:
            semester_term, tahun_ajaran, raw_label = parse_period(res.text)
        except ValueError as exc:
            diag = summarize_page_diagnostics(res.text, res.url)
            self.logger.warn("Diagnostik home.php: %s", diag)
            raise HtmlParseError(
                str(exc),
                suggestion=(
                    "Pastikan halaman home.php terbuka penuh di browser Anda. "
                    "Jika tampilan SIAKAD berubah, gunakan opsi override --semester-term dan --tahun-ajaran."
                ),
                technical_detail=diag,
            ) from exc

        self.logger.success("Sesi SIAKAD ITS valid.")
        semester_term = self.config.semester_term or semester_term
        tahun_ajaran = self.config.tahun_ajaran or tahun_ajaran
        self.logger.info(
            "Periode terdeteksi: %s (semesterTerm=%s, thnAjaran=%s)",
            raw_label,
            semester_term,
            tahun_ajaran,
        )
        return semester_term, tahun_ajaran

    def fetch_courses(self) -> list[Course]:
        """Fetch course dropdown options from ipd_kuesionermk.php."""
        res = self.client.get(
            COURSE_IPD_PATH,
            referer=self.client.resolve_url(HOME_PATH),
            retry_transient=True,
        )
        self._assert_valid_response(res, "mengambil daftar mata kuliah")
        try:
            courses = parse_courses(res.text)
        except ValueError as exc:
            diag = summarize_page_diagnostics(res.text, res.url)
            self.logger.warn("Diagnostik ipd_kuesionermk.php: %s", diag)
            raise HtmlParseError(
                str(exc),
                suggestion=(
                    "Pastikan masa pengisian IPD sedang aktif untuk akun Anda di menu Kuesioner SIAKAD ITS."
                ),
                technical_detail=diag,
            ) from exc

        if not courses:
            self.logger.warn("Tidak ada mata kuliah ditemukan pada dropdown IPD.")
        for course in courses:
            self.logger.success("%s: %s", course.code, course.label)
        return courses

    def select_course(
        self,
        course: Course,
        semester_term: str,
        tahun_ajaran: str,
    ) -> HttpResponse:
        """Select a course via POST act=mkchange on ipd_kuesionermk.php."""
        payload = {
            "semesterTerm": semester_term,
            "thnAjaran": tahun_ajaran,
            "act": "mkchange",
            "key": "",
            "scroll": "",
            "page": "1",
            "sort": "1",
            "filter": "",
            "mk_kuesioner": course.code,
        }
        res = self.client.post(
            COURSE_IPD_PATH,
            data=payload,
            referer=self.client.resolve_url(COURSE_IPD_PATH),
            retry_transient=True,
        )
        self._assert_valid_response(res, f"memilih mata kuliah {course.code}")
        return res

    def _build_submission_payload(self, fields: tuple[str, ...], answer: ItemChoice) -> dict[str, str]:
        payload: dict[str, str] = {"act": "inputKuesioner"}
        rating_str = str(answer.rating)
        for field_name in fields:
            payload[field_name] = rating_str
        payload["txtKomentar"] = answer.comment
        if self.config.permanent:
            payload["chkPermanent"] = "1"
        payload["button"] = "SIMPAN"
        return payload

    def submit_course_ipd(
        self,
        course: Course,
        form_data: Form2Data,
        answer: ItemChoice | None = None,
    ) -> bool:
        """Submit course questionnaire payload to ipd_kuesionermk.php."""
        fields = form_data.mk_fields or DEFAULT_MK_FIELDS
        payload = self._build_submission_payload(fields, answer or self._default_answer())
        res = self.client.post(
            COURSE_IPD_PATH,
            data=payload,
            referer=self.client.resolve_url(COURSE_IPD_PATH),
            retry_transient=False,
        )
        self._assert_valid_response(res, f"mengirim IPD mata kuliah {course.name}")
        return res.status_code == 200

    def submit_lecturer_ipd(
        self,
        lecturer_name: str,
        lecturer_url: str,
        form_data: Form2Data,
        answer: ItemChoice | None = None,
    ) -> bool:
        """Submit lecturer questionnaire payload to ipd_kuesionerdosen.php."""
        fields = form_data.do_fields or DEFAULT_DO_FIELDS
        payload = self._build_submission_payload(fields, answer or self._default_answer())

        target = LECTURER_IPD_PATH
        if form_data.action and "ipd_kuesionerdosen" in form_data.action.lower():
            target = form_data.action

        res = self.client.post(
            target,
            data=payload,
            referer=lecturer_url,
            retry_transient=False,
        )
        self._assert_valid_response(res, f"mengirim IPD dosen {lecturer_name}")
        return res.status_code == 200

    def _sleep_if_needed(self) -> None:
        if self.config.delay > 0 and not self.config.dry_run:
            if self.cancel_event is not None:
                if self.cancel_event.wait(self.config.delay):
                    raise RunCancelled("Proses dihentikan oleh pengguna.")
            else:
                time.sleep(self.config.delay)

    def _record_item_failure(
        self,
        summary: RunSummary,
        *,
        scope: str,
        target: str,
        exc: Exception,
    ) -> None:
        if isinstance(exc, IPDError):
            rec = FailureRecord(
                scope=scope,
                target=target,
                code=exc.code,
                message=exc.message,
                suggestion=exc.suggestion,
            )
            self.logger.error("[%s] Gagal pada %s '%s': %s", exc.code, scope, target, exc.message)
            if exc.suggestion:
                self.logger.warn("Saran: %s", exc.suggestion)
        else:
            rec = FailureRecord(
                scope=scope,
                target=target,
                code="ERR_UNEXPECTED",
                message=str(exc),
                suggestion="Coba jalankan ulang dengan mode log debug aktif untuk melihat detail halaman.",
            )
            self.logger.error("[ERR_UNEXPECTED] Gagal pada %s '%s': %s", scope, target, exc)
        summary.failures.append(rec)

    def _run_course(
        self,
        course: Course,
        semester_term: str,
        tahun_ajaran: str,
        summary: RunSummary,
    ) -> None:
        """Check or submit the questionnaire of a single course."""
        key = course_key(course)
        answer = self._answer_for(key, default_if_unknown=False)
        if answer is None:
            return
        try:
            res = self.select_course(course, semester_term, tahun_ajaran)
            if is_course_already_filled(res.text):
                self.logger.success("IPD mata kuliah %s sudah terisi.", course.name)
                summary.courses_already_filled += 1
                self._emit(key, "mk", ITEM_FILLED, course.name, course)
                return

            form_data = parse_form2(res.text)
            # shortcut: falls back to MK1..MK10 if SIAKAD omits radio names, update if question count changes
            fields = form_data.mk_fields or DEFAULT_MK_FIELDS
            if self.config.dry_run:
                self.logger.info(
                    "[DRY-RUN] Akan mengisi IPD mata kuliah %s (%d pertanyaan, nilai=%d).",
                    course.name,
                    len(fields),
                    answer.rating,
                )
                summary.courses_dry_run += 1
                self._emit(key, "mk", ITEM_OPEN, course.name, course, questions=len(fields))
                return

            self.logger.info(
                "Mengisi IPD mata kuliah %s (%d pertanyaan, nilai=%d)...",
                course.name,
                len(fields),
                answer.rating,
            )
            self._emit(key, "mk", ITEM_SENDING, course.name, course, questions=len(fields))
            if not self.submit_course_ipd(course, form_data, answer):
                raise HttpStatusError("Server tidak mengonfirmasi penyimpanan IPD mata kuliah.")
            summary.courses_submitted += 1
            self.logger.success("IPD mata kuliah %s tersimpan.", course.name)
            self._emit(key, "mk", ITEM_SENT, course.name, course, questions=len(fields))
        except (RunCancelled, SessionError):
            raise
        except Exception as exc:
            summary.courses_failed += 1
            self._record_item_failure(summary, scope="Mata Kuliah", target=course.name, exc=exc)
            self._emit(key, "mk", ITEM_FAILED, course.name, course, message=summary.failures[-1].message)
        self._sleep_if_needed()

    def _run_course_lecturers(
        self,
        course: Course,
        semester_term: str,
        tahun_ajaran: str,
        summary: RunSummary,
    ) -> None:
        """Check or submit the questionnaires of every lecturer listed under one course."""
        try:
            res = self.select_course(course, semester_term, tahun_ajaran)
            form_data = parse_form2(res.text)
        except (RunCancelled, SessionError):
            raise
        except Exception as exc:
            summary.lecturers_failed += 1
            self._record_item_failure(summary, scope="Daftar Dosen", target=course.name, exc=exc)
            return

        for filled_name in form_data.filled_lecturers:
            self.logger.success("IPD dosen %s (%s) sudah terisi.", filled_name, course.name)
            summary.lecturers_already_filled += 1
            self._emit(lecturer_key(course, f"nama:{filled_name}"), "dosen", ITEM_FILLED, filled_name, course)

        for link in form_data.lecturer_links:
            self._check_cancelled()
            self._run_lecturer(course, link, summary)

    def _run_lecturer(self, course: Course, link: str, summary: RunSummary) -> None:
        key = lecturer_key(course, link)
        answer = self._answer_for(key, default_if_unknown=self.fill_new)
        if answer is None and self.choices is not None and key in self.choices:
            return

        lecturer_name = link
        try:
            lecturer_url = self.client.resolve_url(link)
            lec_res = self.client.get(
                lecturer_url,
                referer=self.client.resolve_url(COURSE_IPD_PATH),
                retry_transient=True,
            )
            self._assert_valid_response(lec_res, f"membuka IPD dosen ({link})")
            lec_form = parse_form2(lec_res.text)
            lecturer_name = resolve_lecturer_name(lec_form, fallback=link)

            if is_lecturer_already_filled(lec_res.text):
                self.logger.success("IPD dosen %s (%s) sudah terisi.", lecturer_name, course.name)
                summary.lecturers_already_filled += 1
                self._emit(key, "dosen", ITEM_FILLED, lecturer_name, course)
                return

            # shortcut: falls back to DO1..DO10 if SIAKAD omits radio names, update if question count changes
            fields = lec_form.do_fields or DEFAULT_DO_FIELDS
            if answer is None:
                self.logger.info(
                    "IPD dosen %s (%s) baru muncul dan belum dinilai, tidak dikirim.",
                    lecturer_name,
                    course.name,
                )
                summary.lecturers_new += 1
                self._emit(key, "dosen", ITEM_OPEN, lecturer_name, course, questions=len(fields))
                return
            if self.config.dry_run:
                self.logger.info(
                    "[DRY-RUN] Akan mengisi IPD dosen %s (%s, %d pertanyaan, nilai=%d).",
                    lecturer_name,
                    course.name,
                    len(fields),
                    answer.rating,
                )
                summary.lecturers_dry_run += 1
                self._emit(key, "dosen", ITEM_OPEN, lecturer_name, course, questions=len(fields))
                return

            self.logger.info(
                "Mengisi IPD dosen %s (%s, %d pertanyaan, nilai=%d)...",
                lecturer_name,
                course.name,
                len(fields),
                answer.rating,
            )
            self._emit(key, "dosen", ITEM_SENDING, lecturer_name, course, questions=len(fields))
            if not self.submit_lecturer_ipd(lecturer_name, lec_res.url, lec_form, answer):
                raise HttpStatusError("Server tidak mengonfirmasi penyimpanan IPD dosen.")
            summary.lecturers_submitted += 1
            self.logger.success("IPD dosen %s tersimpan.", lecturer_name)
            self._emit(key, "dosen", ITEM_SENT, lecturer_name, course, questions=len(fields))
        except (RunCancelled, SessionError):
            raise
        except Exception as exc:
            summary.lecturers_failed += 1
            self._record_item_failure(
                summary,
                scope="Dosen",
                target=f"{lecturer_name} ({course.name})",
                exc=exc,
            )
            self._emit(key, "dosen", ITEM_FAILED, lecturer_name, course, message=summary.failures[-1].message)
        self._sleep_if_needed()

    def run(self) -> RunSummary:
        """Execute full IPD auto-submission workflow with per-item fault isolation."""
        summary = RunSummary()
        self._check_cancelled()

        if self.config.dry_run:
            self.logger.warn("Mode DRY-RUN aktif: tidak ada form yang akan disubmit.")
        elif not self.config.permanent:
            self.logger.warn("Mode DRAFT aktif: chkPermanent tidak dikirim.")

        semester_term, tahun_ajaran = self.verify_session()
        summary.semester_term = semester_term
        summary.tahun_ajaran = tahun_ajaran
        self._check_cancelled()

        courses = self.fetch_courses()
        summary.courses_total = len(courses)

        course_targets: list[Course] = []
        if self.config.only in ("all", "mk"):
            course_targets = [
                c for c in courses if self._answer_for(course_key(c), default_if_unknown=False) is not None
            ]
        lecturer_targets: list[Course] = []
        if self.config.only in ("all", "dosen"):
            # SIAKAD lists lecturers only after the course questionnaire is saved, so courses sent now are revisited.
            lecturer_targets = [
                c
                for c in courses
                if self.choices is None or c in course_targets or self._has_chosen_lecturer(c)
            ]
        total_steps = len(course_targets) + len(lecturer_targets)

        for step, course in enumerate(course_targets):
            self._check_cancelled()
            self._report_progress(step, total_steps)
            self._run_course(course, semester_term, tahun_ajaran, summary)

        for step, course in enumerate(lecturer_targets, start=len(course_targets)):
            self._check_cancelled()
            self._report_progress(step, total_steps)
            self._run_course_lecturers(course, semester_term, tahun_ajaran, summary)

        self._report_progress(total_steps, total_steps)
        self._print_summary(summary)
        return summary

    def _print_summary(self, summary: RunSummary) -> None:
        self.logger.info("--- Ringkasan ---")
        if self.config.only in ("all", "mk"):
            self.logger.info(
                "Mata kuliah: total=%d | sudah_terisi=%d | disubmit=%d | dry_run=%d | gagal=%d",
                summary.courses_total,
                summary.courses_already_filled,
                summary.courses_submitted,
                summary.courses_dry_run,
                summary.courses_failed,
            )
        if self.config.only in ("all", "dosen"):
            self.logger.info(
                "Dosen: sudah_terisi=%d | disubmit=%d | dry_run=%d | gagal=%d",
                summary.lecturers_already_filled,
                summary.lecturers_submitted,
                summary.lecturers_dry_run,
                summary.lecturers_failed,
            )
            if (
                self.config.dry_run
                and summary.courses_dry_run > 0
                and summary.lecturers_dry_run == 0
                and summary.lecturers_already_filled == 0
            ):
                self.logger.info(
                    "Catatan: daftar IPD dosen di SIAKAD ITS umumnya baru muncul setelah IPD mata kuliah terkait disimpan."
                )
        if summary.failures:
            self.logger.warn("Daftar item gagal (%d):", len(summary.failures))
            for item in summary.failures:
                self.logger.error("  - [%s] %s (%s): %s", item.code, item.target, item.scope, item.message)
