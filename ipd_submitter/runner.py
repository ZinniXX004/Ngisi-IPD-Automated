"""Core workflow runner for SIAKAD ITS course (MK) and lecturer (Dosen) IPD forms."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from ipd_submitter.client import HttpResponse, SiakadClient
from ipd_submitter.config import AppConfig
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
    ) -> None:
        self.config = config
        self.logger = logger
        self.cancel_event = cancel_event
        self.client = client or SiakadClient(
            base_url=config.base_url,
            raw_cookie=config.cookie,
            timeout=config.timeout,
            ca_cert_path=config.ca_cert_path,
            proxy=config.proxy,
        )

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

    def _build_submission_payload(self, fields: tuple[str, ...]) -> dict[str, str]:
        payload: dict[str, str] = {"act": "inputKuesioner"}
        rating_str = str(self.config.rating)
        for field_name in fields:
            payload[field_name] = rating_str
        payload["txtKomentar"] = self.config.comment
        if self.config.permanent:
            payload["chkPermanent"] = "1"
        payload["button"] = "SIMPAN"
        return payload

    def submit_course_ipd(self, course: Course, form_data: Form2Data) -> bool:
        """Submit course questionnaire payload to ipd_kuesionermk.php."""
        fields = form_data.mk_fields or DEFAULT_MK_FIELDS
        payload = self._build_submission_payload(fields)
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
    ) -> bool:
        """Submit lecturer questionnaire payload to ipd_kuesionerdosen.php."""
        fields = form_data.do_fields or DEFAULT_DO_FIELDS
        payload = self._build_submission_payload(fields)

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

        if self.config.only in ("all", "mk"):
            for course in courses:
                self._check_cancelled()
                try:
                    res = self.select_course(course, semester_term, tahun_ajaran)
                    if is_course_already_filled(res.text):
                        self.logger.success("IPD mata kuliah %s sudah terisi.", course.name)
                        summary.courses_already_filled += 1
                        continue

                    form_data = parse_form2(res.text)
                    # shortcut: falls back to MK1..MK10 if SIAKAD omits radio names, update if question count changes
                    fields = form_data.mk_fields or DEFAULT_MK_FIELDS
                    if self.config.dry_run:
                        self.logger.info(
                            "[DRY-RUN] Akan mengisi IPD mata kuliah %s (%d pertanyaan, nilai=%d).",
                            course.name,
                            len(fields),
                            self.config.rating,
                        )
                        summary.courses_dry_run += 1
                        continue

                    self.logger.info(
                        "Mengisi IPD mata kuliah %s (%d pertanyaan, nilai=%d)...",
                        course.name,
                        len(fields),
                        self.config.rating,
                    )
                    ok = self.submit_course_ipd(course, form_data)
                    if ok:
                        summary.courses_submitted += 1
                        self.logger.success("IPD mata kuliah %s tersimpan.", course.name)
                    else:
                        summary.courses_failed += 1
                        self._record_item_failure(
                            summary,
                            scope="Mata Kuliah",
                            target=course.name,
                            exc=HttpStatusError("Server tidak mengonfirmasi penyimpanan IPD mata kuliah."),
                        )
                except (RunCancelled, SessionError):
                    raise
                except Exception as exc:
                    summary.courses_failed += 1
                    self._record_item_failure(summary, scope="Mata Kuliah", target=course.name, exc=exc)
                self._sleep_if_needed()

        if self.config.only in ("all", "dosen"):
            for course in courses:
                self._check_cancelled()
                try:
                    res = self.select_course(course, semester_term, tahun_ajaran)
                    form_data = parse_form2(res.text)
                except (RunCancelled, SessionError):
                    raise
                except Exception as exc:
                    summary.lecturers_failed += 1
                    self._record_item_failure(
                        summary,
                        scope="Daftar Dosen",
                        target=course.name,
                        exc=exc,
                    )
                    continue

                for filled_name in form_data.filled_lecturers:
                    self.logger.success(
                        "IPD dosen %s (%s) sudah terisi.",
                        filled_name,
                        course.name,
                    )
                    summary.lecturers_already_filled += 1

                for link in form_data.lecturer_links:
                    self._check_cancelled()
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
                            self.logger.success(
                                "IPD dosen %s (%s) sudah terisi.",
                                lecturer_name,
                                course.name,
                            )
                            summary.lecturers_already_filled += 1
                            continue

                        # shortcut: falls back to DO1..DO10 if SIAKAD omits radio names, update if question count changes
                        fields = lec_form.do_fields or DEFAULT_DO_FIELDS
                        if self.config.dry_run:
                            self.logger.info(
                                "[DRY-RUN] Akan mengisi IPD dosen %s (%s, %d pertanyaan, nilai=%d).",
                                lecturer_name,
                                course.name,
                                len(fields),
                                self.config.rating,
                            )
                            summary.lecturers_dry_run += 1
                            continue

                        self.logger.info(
                            "Mengisi IPD dosen %s (%s, %d pertanyaan, nilai=%d)...",
                            lecturer_name,
                            course.name,
                            len(fields),
                            self.config.rating,
                        )
                        ok = self.submit_lecturer_ipd(lecturer_name, lec_res.url, lec_form)
                        if ok:
                            summary.lecturers_submitted += 1
                            self.logger.success("IPD dosen %s tersimpan.", lecturer_name)
                        else:
                            summary.lecturers_failed += 1
                            self._record_item_failure(
                                summary,
                                scope="Dosen",
                                target=f"{lecturer_name} ({course.name})",
                                exc=HttpStatusError("Server tidak mengonfirmasi penyimpanan IPD dosen."),
                            )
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
                    self._sleep_if_needed()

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
