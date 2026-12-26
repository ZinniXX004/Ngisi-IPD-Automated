"""Unit and local mock-server end-to-end tests for ipd_submitter."""

from __future__ import annotations

import dataclasses
import gzip
import queue
import threading
import time
import tkinter as tk
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlparse

from ipd_submitter.client import SiakadClient, _decode_body, build_ssl_context
from ipd_submitter.config import (
    AppConfig,
    parse_cookie_string,
    resolve_bundled_ca_cert,
    resolve_config,
)
from ipd_submitter.errors import (
    HttpStatusError,
    WafBlockedError,
    sanitize_error_text,
)
from ipd_submitter.gui import (
    IPDAutoSubmitApp,
    QueueLogger,
    describe_cookie_status,
    exception_to_ui_report,
    write_crash_log,
)
from ipd_submitter.logger import Logger
from ipd_submitter.pixel_bg import sample_gradient_hex, sample_neon_hex
from ipd_submitter.parser import (
    is_course_already_filled,
    is_lecturer_already_filled,
    is_session_invalid,
    parse_courses,
    parse_form2,
    parse_period,
    resolve_lecturer_name,
)
from ipd_submitter.runner import (
    ITEM_FILLED,
    ITEM_OPEN,
    ITEM_SENDING,
    ITEM_SENT,
    IPDRunner,
    ItemChoice,
    ItemEvent,
    RunCancelled,
    SessionError,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CERT_PATH = PROJECT_ROOT / "certs" / "SectigoPublicServerAuthenticationCAOVR36.pem"


class TestConfigAndCookies(unittest.TestCase):
    def test_parse_cookie_string_handles_prefix_quotes_trailing_semicolon_and_equals(self) -> None:
        raw = '  Cookie: "PHPSESSID=abc123; BIGip=foo==bar; TS01718722=999; "  '
        pairs = parse_cookie_string(raw)
        self.assertEqual(
            pairs,
            [
                ("PHPSESSID", "abc123"),
                ("BIGip", "foo==bar"),
                ("TS01718722", "999"),
            ],
        )

    def test_parse_cookie_rejects_placeholder(self) -> None:
        with self.assertRaises(ValueError):
            parse_cookie_string("PHPSESSID=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx; TS01=1")

    def test_resolve_config_precedence(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "settings.py").write_text(
                'COOKIE = "PHPSESSID=from_settings"\nDEFAULT_PENILAIAN = 3\nKOMENTAR = "s"\n',
                encoding="utf-8",
            )
            (root / ".env").write_text(
                'ITS_COOKIE="PHPSESSID=from_dotenv"\nITS_DEFAULT_RATING=2\n',
                encoding="utf-8",
            )
            cfg = resolve_config(root, cli_rating=4, cli_comment="Mantap", cli_draft=True)
            self.assertEqual(cfg.cookie, "PHPSESSID=from_dotenv")
            self.assertEqual(cfg.rating, 4)
            self.assertEqual(cfg.comment, "Mantap")
            self.assertFalse(cfg.permanent)


class TestParsers(unittest.TestCase):
    def test_parse_period_gasal_and_genap(self) -> None:
        html_gasal = "<table><tr><td>Periode: Gasal 2026/2027\t\tTanggal: 18 Desember 2026</td></tr></table>"
        self.assertEqual(parse_period(html_gasal)[:2], ("1", "2026"))

        html_genap = "<table><tr><td>Periode: Genap 2025/2026 Tanggal: 10 Mei 2026</td></tr></table>"
        self.assertEqual(parse_period(html_genap)[:2], ("2", "2025"))

        html_extra_words = (
            "<table><tr><td><table><tr><td>"
            "Periode: <b>Semester Gasal</b> Tahun Ajaran 2026/2027\t\tTanggal: 18 Des 2026"
            "</td></tr></table></td></tr></table>"
        )
        self.assertEqual(parse_period(html_extra_words)[:2], ("1", "2026"))

        html_reversed = "<table><tr><td>Periode : 2025/2026 Genap | Tanggal: 10 Mei 2026</td></tr></table>"
        self.assertEqual(parse_period(html_reversed)[:2], ("2", "2025"))

    def test_parse_courses(self) -> None:
        html = """
        <form name="form1">
          <select name="mk_kuesioner" id="mk_kuesioner">
            <option value="">-- Pilih --</option>
            <option value="IF234101-A">IF234101 - Pemrograman &amp; Algoritma (A)</option>
            <option value="IF234202-B">IF234202-Sistem Operasi</option>
          </select>
        </form>
        """
        courses = parse_courses(html)
        self.assertEqual(len(courses), 2)
        self.assertEqual(courses[0].code, "IF234101-A")
        self.assertEqual(courses[0].name, "Pemrograman & Algoritma (A)")
        self.assertEqual(courses[1].name, "Sistem Operasi")

    def test_parse_form2_unescapes_href_and_detects_radio_fields(self) -> None:
        html = """
        <form name="form2" id="form2" action="ipd_kuesionermk.php">
          <h3>Kuesioner</h3>
          <h3>Dr. Budi Santoso</h3>
          <input type="radio" name="MK1" value="4">
          <input type="radio" name="MK2" value="4">
          <input type="radio" name="MK11" value="4">
          <table class="FilterBox">
            <tr><td>19800101 - Prof. Ani</td><td>Sudah diisi</td></tr>
            <tr><td>19850202 - Dr. Budi</td><td><a href="ipd_kuesionerdosen.php?mk=IF101&amp;nip=19850202">Isi Kuesioner</a></td></tr>
          </table>
        </form>
        """
        form = parse_form2(html)
        self.assertEqual(form.mk_fields, ("MK1", "MK2", "MK11"))
        self.assertEqual(form.lecturer_links, ("ipd_kuesionerdosen.php?mk=IF101&nip=19850202",))
        self.assertEqual(form.filled_lecturers, ("Prof. Ani",))
        self.assertEqual(resolve_lecturer_name(form, "fallback"), "Dr. Budi Santoso")

    def test_session_invalid_detectors(self) -> None:
        self.assertIsNotNone(is_session_invalid("Please verify you are a human visitor"))
        self.assertIsNotNone(is_session_invalid("Sign in with Microsoft", "https://login.microsoftonline.com/x"))
        self.assertIsNotNone(
            is_session_invalid(
                "<script>window.location='https://my.its.ac.id/signin'</script>",
                "https://akademik.its.ac.id/home.php",
            )
        )
        self.assertIsNone(is_session_invalid("<td>Periode: Gasal 2026/2027</td>", "https://akademik.its.ac.id/home.php"))
        self.assertTrue(is_course_already_filled("Anda sudah mengisi kuesioner untuk matakuliah ini."))
        self.assertTrue(is_lecturer_already_filled("Anda sudah mengisi kuesioner untuk dosen di matakuliah ini."))


class TestTlsCertBundle(unittest.TestCase):
    def test_sectigo_intermediate_cert_loads_cleanly(self) -> None:
        self.assertTrue(CERT_PATH.is_file(), "Bundled Sectigo PEM certificate must exist")
        ctx = build_ssl_context(CERT_PATH)
        self.assertIsNotNone(ctx)


class _MockSiakadState:
    def __init__(self) -> None:
        self.received_cookies: list[str] = []
        self.submitted_mk: dict[str, dict[str, str]] = {}
        self.submitted_do: dict[str, dict[str, str]] = {}
        self.selected_course: str | None = None
        self.selected_lecturer: str | None = None
        self.already_filled_mk = {"MK_DONE"}
        self.already_filled_do = {"NIP_DONE"}
        self.fail_session = False


def _make_handler(state: _MockSiakadState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_html(self, html: str, *, gzip_body: bool = False, extra_cookie: str | None = None) -> None:
            raw = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            if extra_cookie:
                self.send_header("Set-Cookie", extra_cookie)
            if gzip_body:
                raw = gzip.compress(raw)
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            cookie_hdr = self.headers.get("Cookie", "")
            state.received_cookies.append(cookie_hdr)

            if state.fail_session or "PHPSESSID=valid123" not in cookie_hdr:
                self._send_html("<html><body>Request blocked: human visitor check</body></html>")
                return

            parsed = urlparse(self.path)
            if parsed.path == "/home.php":
                self._send_html(
                    "<html><table><tr><td>Periode: Gasal 2026/2027\t\tTanggal: 18 Des 2026</td></tr></table></html>",
                    gzip_body=True,
                    extra_cookie="TS_ROLLING=updated_token; Path=/",
                )
            elif parsed.path == "/ipd_kuesionermk.php":
                self._send_html(
                    """
                    <html>
                    <select name="mk_kuesioner" id="mk_kuesioner">
                      <option value="MK_OPEN">IF101 - Algoritma</option>
                      <option value="MK_DONE">IF102 - Basis Data</option>
                    </select>
                    </html>
                    """
                )
            elif parsed.path == "/ipd_kuesionerdosen.php":
                qs = parse_qs(parsed.query)
                nip = qs.get("nip", [""])[0]
                state.selected_lecturer = nip
                if nip in state.already_filled_do or nip in state.submitted_do:
                    self._send_html(
                        f"""
                        <form name="form2" id="form2">
                          <h3>IPD Dosen</h3><h3>Dosen {nip}</h3>
                          <p>Anda sudah mengisi kuesioner untuk dosen di matakuliah ini</p>
                        </form>
                        """
                    )
                else:
                    radios = "".join(f'<input type="radio" name="DO{i}" value="4">' for i in range(1, 11))
                    self._send_html(
                        f"""
                        <form name="form2" id="form2" action="ipd_kuesionerdosen.php">
                          <h3>IPD Dosen</h3><h3>Dr. Dosen {nip}</h3>
                          {radios}
                        </form>
                        """
                    )
            else:
                self.send_error(404)

        def do_POST(self) -> None:
            cookie_hdr = self.headers.get("Cookie", "")
            state.received_cookies.append(cookie_hdr)
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            form = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}

            if self.path == "/ipd_kuesionermk.php":
                act = form.get("act")
                if act == "mkchange":
                    code = form["mk_kuesioner"]
                    state.selected_course = code
                    if code == "MK_DONE" or code in state.submitted_mk:
                        self._send_html(
                            f"""
                            <form name="form2" id="form2">
                              <p>Anda sudah mengisi kuesioner untuk matakuliah ini</p>
                              <table class="FilterBox">
                                <tr><td>1001 - Prof. Sudah</td><td>Selesai</td></tr>
                                <tr><td>1002 - Dr. Belum</td><td><a href="ipd_kuesionerdosen.php?mk={code}&amp;nip=NIP_{code}">Isi Kuesioner</a></td></tr>
                              </table>
                            </form>
                            """
                        )
                    else:
                        radios = "".join(f'<input type="radio" name="MK{i}" value="4">' for i in range(1, 11))
                        self._send_html(
                            f"""
                            <form name="form2" id="form2" action="ipd_kuesionermk.php">
                              {radios}
                              <table class="FilterBox">
                                <tr><td>1002 - Dr. Belum</td><td><a href="ipd_kuesionerdosen.php?mk={code}&amp;nip=NIP_{code}">Isi Kuesioner</a></td></tr>
                              </table>
                            </form>
                            """
                        )
                    return
                if act == "inputKuesioner":
                    assert state.selected_course is not None
                    state.submitted_mk[state.selected_course] = form
                    self._send_html("<html><body>Saved MK</body></html>")
                    return
            elif self.path == "/ipd_kuesionerdosen.php":
                if form.get("act") == "inputKuesioner":
                    assert state.selected_lecturer is not None
                    state.submitted_do[state.selected_lecturer] = form
                    self._send_html("<html><body>Saved DO</body></html>")
                    return

            self.send_error(400)

    return Handler


class _MockServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.state = _MockSiakadState()
        self.server = HTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.logger = Logger(use_color=False)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class TestEndToEndMockServer(_MockServerTestCase):
    def test_dry_run_submits_nothing(self) -> None:
        cfg = AppConfig(
            cookie="PHPSESSID=valid123; TS01=abc",
            rating=4,
            base_url=self.base_url,
            delay=0.0,
            dry_run=True,
        )
        summary = IPDRunner(cfg, logger=self.logger).run()
        self.assertEqual(summary.courses_total, 2)
        self.assertEqual(summary.courses_already_filled, 1)
        self.assertEqual(summary.courses_dry_run, 1)
        self.assertEqual(summary.courses_submitted, 0)
        self.assertEqual(summary.lecturers_dry_run, 2)
        self.assertEqual(self.state.submitted_mk, {})
        self.assertEqual(self.state.submitted_do, {})

    def test_full_submission_and_rolling_cookie_propagation(self) -> None:
        cfg = AppConfig(
            cookie="PHPSESSID=valid123; BIGip=pool1",
            rating=4,
            comment="Sangat jelas",
            permanent=True,
            base_url=self.base_url,
            delay=0.0,
            dry_run=False,
        )
        summary = IPDRunner(cfg, logger=self.logger).run()
        self.assertFalse(summary.has_failures)
        self.assertEqual(summary.semester_term, "1")
        self.assertEqual(summary.tahun_ajaran, "2026")
        self.assertEqual(summary.courses_already_filled, 1)
        self.assertEqual(summary.courses_submitted, 1)
        self.assertEqual(summary.lecturers_already_filled, 2)
        self.assertEqual(summary.lecturers_submitted, 2)

        mk_payload = self.state.submitted_mk["MK_OPEN"]
        self.assertEqual(mk_payload["act"], "inputKuesioner")
        self.assertEqual(mk_payload["MK1"], "4")
        self.assertEqual(mk_payload["MK10"], "4")
        self.assertEqual(mk_payload["txtKomentar"], "Sangat jelas")
        self.assertEqual(mk_payload["chkPermanent"], "1")
        self.assertEqual(mk_payload["button"], "SIMPAN")

        do_payload = self.state.submitted_do["NIP_MK_OPEN"]
        self.assertEqual(do_payload["DO1"], "4")
        self.assertEqual(do_payload["DO10"], "4")
        self.assertEqual(do_payload["chkPermanent"], "1")

        self.assertTrue(
            any("TS_ROLLING=updated_token" in hdr for hdr in self.state.received_cookies[1:]),
            "Rolling Set-Cookie must persist in CookieJar across requests",
        )

    def test_invalid_session_raises_session_error(self) -> None:
        self.state.fail_session = True
        cfg = AppConfig(
            cookie="PHPSESSID=expired999",
            base_url=self.base_url,
            delay=0.0,
        )
        with self.assertRaises(SessionError):
            IPDRunner(cfg, logger=self.logger).run()

    def test_cancel_event_stops_run(self) -> None:
        cfg = AppConfig(
            cookie="PHPSESSID=valid123; TS01=abc",
            base_url=self.base_url,
            delay=0.0,
        )
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RunCancelled):
            IPDRunner(cfg, logger=self.logger, cancel_event=cancel).run()


class TestPerItemChoices(_MockServerTestCase):
    """The mock lists MK_OPEN (open), MK_DONE (filled), and one open lecturer under each course."""

    LECTURER_OPEN = "dosen|MK_OPEN|ipd_kuesionerdosen.php?mk=MK_OPEN&nip=NIP_MK_OPEN"
    LECTURER_DONE = "dosen|MK_DONE|ipd_kuesionerdosen.php?mk=MK_DONE&nip=NIP_MK_DONE"

    def _run(
        self,
        choices: dict[str, ItemChoice] | None,
        *,
        fill_new: bool = False,
        dry_run: bool = False,
    ) -> tuple[list[ItemEvent], IPDRunner]:
        cfg = AppConfig(
            cookie="PHPSESSID=valid123; TS01=abc",
            rating=4,
            comment="bawaan",
            base_url=self.base_url,
            delay=0.0,
            dry_run=dry_run,
        )
        events: list[ItemEvent] = []
        runner = IPDRunner(cfg, logger=self.logger, choices=choices, fill_new=fill_new, on_event=events.append)
        self.summary = runner.run()
        return events, runner

    def test_scan_reports_every_item_with_stable_keys(self) -> None:
        events, _runner = self._run(None, dry_run=True)
        statuses = {event.key: event.status for event in events}
        self.assertEqual(statuses["mk|MK_OPEN"], ITEM_OPEN)
        self.assertEqual(statuses["mk|MK_DONE"], ITEM_FILLED)
        self.assertEqual(statuses[self.LECTURER_OPEN], ITEM_OPEN)
        self.assertEqual(statuses[self.LECTURER_DONE], ITEM_OPEN)
        self.assertEqual(statuses["dosen|MK_DONE|nama:Prof. Sudah"], ITEM_FILLED)

    def test_each_item_gets_its_own_score_and_comment(self) -> None:
        events, _runner = self._run(
            {
                "mk|MK_OPEN": ItemChoice(2, "terlalu cepat"),
                self.LECTURER_OPEN: ItemChoice(3),
                self.LECTURER_DONE: ItemChoice(1, "sering kosong"),
            }
        )
        course = self.state.submitted_mk["MK_OPEN"]
        self.assertEqual((course["MK1"], course["MK10"], course["txtKomentar"]), ("2", "2", "terlalu cepat"))
        lecturer = self.state.submitted_do["NIP_MK_OPEN"]
        self.assertEqual((lecturer["DO1"], lecturer["txtKomentar"]), ("3", ""))
        lecturer = self.state.submitted_do["NIP_MK_DONE"]
        self.assertEqual((lecturer["DO10"], lecturer["txtKomentar"]), ("1", "sering kosong"))
        course_states = [event.status for event in events if event.key == "mk|MK_OPEN"]
        self.assertEqual(course_states, [ITEM_SENDING, ITEM_SENT])

    def test_unchecked_items_are_never_sent(self) -> None:
        self._run(
            {
                "mk|MK_OPEN": ItemChoice(4, send=False),
                self.LECTURER_OPEN: ItemChoice(4, send=False),
                self.LECTURER_DONE: ItemChoice(4),
            },
            fill_new=True,
        )
        self.assertEqual(self.state.submitted_mk, {})
        self.assertEqual(set(self.state.submitted_do), {"NIP_MK_DONE"})

    def test_new_lecturer_waits_for_review_unless_fill_new(self) -> None:
        events, _runner = self._run({"mk|MK_OPEN": ItemChoice(3)})
        self.assertEqual(self.state.submitted_do, {})
        self.assertEqual(self.summary.lecturers_new, 1)
        self.assertEqual([e.status for e in events if e.key == self.LECTURER_OPEN], [ITEM_OPEN])

        self.state.submitted_mk.clear()
        self._run({"mk|MK_OPEN": ItemChoice(3)}, fill_new=True)
        self.assertEqual(self.state.submitted_do["NIP_MK_OPEN"]["DO1"], "4")
        self.assertEqual(self.state.submitted_do["NIP_MK_OPEN"]["txtKomentar"], "bawaan")

    def test_choice_rejects_invalid_rating(self) -> None:
        for rating in (0, 5):
            with self.assertRaises(ValueError):
                ItemChoice(rating)


class TestGuiFlow(_MockServerTestCase):
    """Drive the real window against the mock server; skipped on machines without a display."""

    COOKIE = "PHPSESSID=valid123; TS01718722=abc"

    def setUp(self) -> None:
        super().setUp()
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            super().tearDown()
            self.skipTest(f"Tidak ada display untuk Tkinter: {exc}")
        self.app = IPDAutoSubmitApp(self.root)
        build = self.app._build_config
        self.app._build_config = lambda **kw: dataclasses.replace(  # type: ignore[method-assign]
            build(**kw), base_url=self.base_url, delay=0.0
        )
        self.confirmed: list[int] = []
        self.app._confirm_submit = self._confirm  # type: ignore[method-assign]
        self.answer = True
        self.app.cookie_var.set(self.COOKIE)

    def tearDown(self) -> None:
        self.root.destroy()
        super().tearDown()

    def _confirm(self, rows: list[object], _config: AppConfig) -> bool:
        self.confirmed.append(len(rows))
        return self.answer

    def _wait(self) -> None:
        deadline = time.monotonic() + 10
        while self.app._running and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app._running, "Proses tidak selesai dalam 10 detik")
        self.root.update()

    def test_scan_rate_and_send(self) -> None:
        self.app._start_scan()
        self._wait()
        self.assertEqual(len(self.app.rows), 5)
        self.assertEqual(self.state.submitted_mk, {})

        course = self.app.rows["mk|MK_OPEN"]
        course.picker.focus_force()
        course.picker._choose(2)
        course.comment_var.set("terlalu cepat")
        self.app.rows[TestPerItemChoices.LECTURER_OPEN].send_var.set(False)
        self.app._refresh_list_state()
        self.assertIn("2 IPD", str(self.app.submit_btn.cget("text")))

        self.app._start_submit()
        self._wait()
        self.assertEqual(self.confirmed, [2])
        self.assertEqual(self.state.submitted_mk["MK_OPEN"]["MK1"], "2")
        self.assertEqual(self.state.submitted_mk["MK_OPEN"]["txtKomentar"], "terlalu cepat")
        self.assertEqual(set(self.state.submitted_do), {"NIP_MK_DONE"})
        self.assertEqual(course.status, ITEM_SENT)

    def test_declined_confirmation_and_changed_cookie_send_nothing(self) -> None:
        self.app._start_scan()
        self._wait()
        self.answer = False
        self.app._start_submit()
        self.assertFalse(self.app._running)

        self.answer = True
        self.app.cookie_var.set("PHPSESSID=valid123; TS01718722=lain")
        self.app._start_submit()
        self.assertFalse(self.app._running)
        self.assertEqual(self.confirmed, [3])
        assert self.app.last_error is not None
        self.assertEqual(self.app.last_error.code, "ERR_COOKIE_CHANGED")
        self.assertEqual(self.state.submitted_mk, {})

    def test_recheck_keeps_unsent_answers(self) -> None:
        self.app._start_scan()
        self._wait()
        self.app.rows["mk|MK_OPEN"].rating_var.set(1)
        self.app.rows["mk|MK_OPEN"].comment_var.set("catatan")
        self.app._start_scan()
        self._wait()
        row = self.app.rows["mk|MK_OPEN"]
        self.assertEqual((row.rating_var.get(), row.comment_var.get()), (1, "catatan"))


class TestGuiHelpersAndBundledResources(unittest.TestCase):
    def test_describe_cookie_status_never_leaks_secret(self) -> None:
        secret = "SUPER_SECRET_TOKEN_987654"
        ok, msg = describe_cookie_status(f"PHPSESSID={secret}; TS01718722=abc")
        self.assertTrue(ok)
        self.assertNotIn(secret, msg)
        self.assertIn("PHPSESSID", msg)

    def test_queue_logger_emits_formatted_entries(self) -> None:
        q: queue.Queue[tuple[str, str]] = queue.Queue()
        ql = QueueLogger(q)
        ql.success("Berhasil %d", 5)
        level, text = q.get_nowait()
        self.assertEqual(level, "success")
        self.assertEqual(text, "[+] Berhasil 5")

    def test_resolve_bundled_ca_cert_finds_project_cert(self) -> None:
        resolved = resolve_bundled_ca_cert(PROJECT_ROOT)
        self.assertEqual(resolved, CERT_PATH)

    def test_sanitize_error_text_redacts_cookies(self) -> None:
        raw = "Failed with PHPSESSID=secret123; TS01718722=tok999; BIGipServerpool=abc"
        cleaned = sanitize_error_text(raw)
        self.assertNotIn("secret123", cleaned)
        self.assertNotIn("tok999", cleaned)
        self.assertIn("<REDACTED>", cleaned)

    def test_decode_body_falls_back_gracefully_on_corrupt_gzip(self) -> None:
        plain = b"<html>WAF plain text error</html>"
        decoded = _decode_body(plain, "gzip", "text/html; charset=utf-8")
        self.assertIn("WAF plain text error", decoded)

    def test_exception_to_ui_report_and_crash_log_sanitization(self) -> None:
        err = WafBlockedError("Blocked human visitor", suggestion="Refresh browser")
        report = exception_to_ui_report(err)
        self.assertEqual(report.code, "ERR_WAF_BLOCKED")
        self.assertEqual(report.suggestion, "Refresh browser")

        with TemporaryDirectory() as tmp:
            boom = RuntimeError("Crash with PHPSESSID=mysecretvalue")
            log_path = write_crash_log(Path(tmp), "unit test", boom)
            self.assertIsNotNone(log_path)
            assert log_path is not None
            content = log_path.read_text(encoding="utf-8")
            self.assertNotIn("mysecretvalue", content)
            self.assertIn("<REDACTED>", content)

    def test_gradient_samplers_return_valid_hex_colors(self) -> None:
        for phase in (0.0, 0.25, 0.5, 0.75, 1.37):
            for pos in (0.0, 0.5, 1.0):
                bg_hex = sample_gradient_hex(phase, pos)
                neon_hex = sample_neon_hex(phase, pos)
                self.assertRegex(bg_hex, r"^#[0-9a-f]{6}$")
                self.assertRegex(neon_hex, r"^#[0-9a-f]{6}$")

    def test_waf_error_classified_as_waf_blocked(self) -> None:
        err = HttpStatusError("HTTP 503", suggestion="Retry")
        self.assertEqual(err.code, "ERR_HTTP_STATUS")


if __name__ == "__main__":
    unittest.main()
