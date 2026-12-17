"""HTML parsers for SIAKAD ITS IPD pages using Python's standard library."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlparse


PERIOD_PATTERNS: tuple[tuple[re.Pattern[str], int, int], ...] = (
    (
        re.compile(
            r"Periode\s*:?.{0,40}?(Gasal|Ganjil|Genap|Pendek).{0,30}?(\d{4})\s*/\s*\d{4}",
            re.IGNORECASE,
        ),
        1,
        2,
    ),
    (
        re.compile(
            r"Periode\s*:?.{0,40}?(\d{4})\s*/\s*\d{4}.{0,20}?(Gasal|Ganjil|Genap|Pendek)",
            re.IGNORECASE,
        ),
        2,
        1,
    ),
    (
        re.compile(
            r"(Gasal|Ganjil|Genap|Pendek).{0,30}?(\d{4})\s*/\s*\d{4}",
            re.IGNORECASE,
        ),
        1,
        2,
    ),
    (
        re.compile(
            r"(\d{4})\s*/\s*\d{4}.{0,20}?(Gasal|Ganjil|Genap|Pendek)",
            re.IGNORECASE,
        ),
        2,
        1,
    ),
    (
        re.compile(
            r"Periode\s*:?.{0,40}?(Gasal|Ganjil|Genap|Pendek).{0,30}?(\d{4})",
            re.IGNORECASE,
        ),
        1,
        2,
    ),
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
JS_LOGIN_REDIRECT_RE = re.compile(
    r"(?:window\.location|location\.href|http-equiv=['\"]refresh['\"]).{0,160}"
    r"(?:my\.its\.ac\.id|login\.its\.ac\.id|sso\.its\.ac\.id|login\.microsoftonline\.com|index\.php|login\.php)",
    re.IGNORECASE | re.DOTALL,
)
MK_FIELD_RE = re.compile(r"^MK(\d+)$", re.IGNORECASE)
DO_FIELD_RE = re.compile(r"^DO(\d+)$", re.IGNORECASE)

DEFAULT_MK_FIELDS = tuple(f"MK{i}" for i in range(1, 11))
DEFAULT_DO_FIELDS = tuple(f"DO{i}" for i in range(1, 11))


@dataclass(frozen=True)
class Course:
    """Course entry parsed from the mk_kuesioner select dropdown."""

    code: str
    label: str
    name: str


@dataclass(frozen=True)
class Form2Data:
    """Parsed contents of form#form2 on course and lecturer IPD pages."""

    action: str | None = None
    mk_fields: tuple[str, ...] = ()
    do_fields: tuple[str, ...] = ()
    lecturer_links: tuple[str, ...] = ()
    filled_lecturers: tuple[str, ...] = ()
    headings: tuple[str, ...] = ()


def extract_display_name(label: str) -> str:
    """Extract readable course or lecturer name from 'CODE - Name' format."""
    cleaned = " ".join(label.split())
    if " - " in cleaned:
        return cleaned.split(" - ", 1)[1].strip()
    if "-" in cleaned:
        return cleaned.split("-", 1)[1].strip()
    return cleaned


def is_session_invalid(html: str, final_url: str = "") -> str | None:
    """Return a diagnostic message if the HTTP response indicates an invalid/blocked session."""
    lower_html = html.lower()
    parsed = urlparse(final_url) if final_url else None
    host = parsed.netloc.lower() if parsed else ""
    path = parsed.path.lower() if parsed else ""

    if host and any(
        domain in host
        for domain in (
            "login.microsoftonline.com",
            "my.its.ac.id",
            "sso.its.ac.id",
            "login.its.ac.id",
            "portal.its.ac.id",
            "integra.its.ac.id",
        )
    ):
        return f"Dialihkan ke halaman login SSO ({host}). Perbarui cookie dari tab browser yang sudah login."

    if path.endswith("/login.php") or path.endswith("/index.php"):
        return f"Dialihkan ke halaman login SIAKAD ({final_url}). Cookie tidak valid atau sudah kedaluwarsa."

    if "human visitor" in lower_html or "request unsuccessful. incapsula" in lower_html:
        return (
            "Terkena verifikasi bot/WAF ('human visitor'). "
            "Buka ulang akademik.its.ac.id di browser, lalu salin ulang seluruh header Cookie termasuk cookie TS*."
        )

    has_siakad_markers = (
        "periode:" in lower_html
        or "mk_kuesioner" in lower_html
        or "ipd_kuesioner" in lower_html
    )
    if not has_siakad_markers:
        if "microsoft" in lower_html or "myits sso" in lower_html or "sign in to your account" in lower_html:
            return "Halaman mengarah ke login Microsoft/MyITS. Cookie tidak valid atau sudah kedaluwarsa."
        if any(
            phrase in lower_html
            for phrase in ("anda belum login", "silakan login", "session expired", "sesi anda telah habis")
        ):
            return "Sesi SIAKAD telah habis atau belum login. Salin ulang header Cookie dari browser."
        if JS_LOGIN_REDIRECT_RE.search(html):
            return "Halaman memuat redirect ke login MyITS/SIAKAD. Cookie tidak valid atau sudah kedaluwarsa."

    return None


def summarize_page_diagnostics(html: str, final_url: str = "") -> str:
    """Build a safe, cookie-free diagnostic summary of an HTML response."""
    title_match = TITLE_RE.search(html)
    title = " ".join(title_match.group(1).split()) if title_match else "(tanpa title)"

    vis_parser = _VisibleTextParser()
    vis_parser.feed(html)
    visible = " ".join(vis_parser.text.split())

    periode_snippet = ""
    idx = visible.lower().find("periode")
    if idx != -1:
        start = max(0, idx - 20)
        periode_snippet = visible[start : idx + 140]

    preview = periode_snippet or visible[:240] or "(body kosong)"
    return f"url={final_url or '-'} | title={title!r} | snippet={preview!r}"


def is_course_already_filled(html: str) -> bool:
    return "anda sudah mengisi kuesioner untuk matakuliah ini" in html.lower()


def is_lecturer_already_filled(html: str) -> bool:
    return "anda sudah mengisi kuesioner untuk dosen di matakuliah ini" in html.lower()


class _VisibleTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in ("script", "style", "noscript"):
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("script", "style", "noscript") and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    @property
    def text(self) -> str:
        return " ".join(self._parts)


class _TdTextParser(HTMLParser):
    """Stack-based <td> extractor that handles nested tables and inline formatting tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._stack: list[list[str]] = []
        self.cells: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in ("script", "style"):
            self._skip_depth += 1
            return
        if tag_l == "td":
            self._stack.append([])

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in ("script", "style") and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag_l == "td" and self._stack:
            cell_text = " ".join("".join(self._stack.pop()).split())
            if cell_text:
                self.cells.append(cell_text)
                if self._stack:
                    self._stack[-1].append(f" {cell_text} ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._stack:
            self._stack[-1].append(data)


def parse_period(html: str) -> tuple[str, str, str]:
    """Extract (semester_term, tahun_ajaran, raw_label) from SIAKAD home.php.

    Returns:
        semester_term: '1' (Gasal/Ganjil), '2' (Genap), or '3' (Pendek)
        tahun_ajaran: 4-digit start year string, e.g. '2026'
        raw_label: human-readable matched period text, e.g. 'Periode: Gasal 2026/2027'
    """
    td_parser = _TdTextParser()
    td_parser.feed(html)

    vis_parser = _VisibleTextParser()
    vis_parser.feed(html)
    visible_text = " ".join(vis_parser.text.split())

    candidates: list[str] = [
        cell for cell in td_parser.cells if "periode" in cell.lower() and "tanggal" in cell.lower()
    ]
    candidates.extend(cell for cell in td_parser.cells if "periode" in cell.lower())
    candidates.append(visible_text)

    term_map = {"gasal": "1", "ganjil": "1", "genap": "2", "pendek": "3"}
    for text in candidates:
        normalized = " ".join(text.split())
        for pattern, term_group, year_group in PERIOD_PATTERNS:
            match = pattern.search(normalized)
            if match:
                term_word = match.group(term_group)
                year_start = match.group(year_group)
                semester_term = term_map[term_word.lower()]
                return semester_term, year_start, match.group(0)

    raise ValueError(
        "Gagal mendeteksi Periode/Tahun Ajaran dari halaman home.php. "
        "Gunakan --semester-term dan --tahun-ajaran jika tampilan SIAKAD berubah."
    )


class _CourseSelectParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_target_select = False
        self._in_option = False
        self._current_value: str | None = None
        self._current_text: list[str] = []
        self.found_select = False
        self.courses: list[Course] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "select":
            if attr_map.get("name") == "mk_kuesioner" or attr_map.get("id") == "mk_kuesioner":
                self._in_target_select = True
                self.found_select = True
        elif tag_l == "option" and self._in_target_select:
            self._in_option = True
            self._current_value = attr_map.get("value", "").strip()
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "option" and self._in_option:
            label = " ".join("".join(self._current_text).split())
            if self._current_value:
                self.courses.append(
                    Course(
                        code=self._current_value,
                        label=label,
                        name=extract_display_name(label),
                    )
                )
            self._in_option = False
            self._current_value = None
            self._current_text = []
        elif tag_l == "select" and self._in_target_select:
            self._in_target_select = False

    def handle_data(self, data: str) -> None:
        if self._in_option:
            self._current_text.append(data)


def parse_courses(html: str) -> list[Course]:
    """Parse course entries from select#mk_kuesioner on ipd_kuesionermk.php."""
    parser = _CourseSelectParser()
    parser.feed(html)
    if not parser.found_select:
        raise ValueError(
            "Elemen <select name='mk_kuesioner'> tidak ditemukan di halaman ipd_kuesionermk.php."
        )
    return parser.courses


class _Form2Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._form_depth = 0
        self._in_form2 = False
        self._table_depth = 0
        self._in_filter_table = False
        self._in_tr = False
        self._in_td = False
        self._in_h3 = False

        self._row_text: list[str] = []
        self._row_cells: list[str] = []
        self._cell_text: list[str] = []
        self._h3_text: list[str] = []

        self.found_form2 = False
        self.action: str | None = None
        self.mk_fields: set[str] = set()
        self.do_fields: set[str] = set()
        self.global_mk_fields: set[str] = set()
        self.global_do_fields: set[str] = set()
        self.lecturer_links: list[str] = []
        self.global_lecturer_links: list[str] = []
        self.filled_lecturers: list[str] = []
        self.headings: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "form":
            if attr_map.get("name") == "form2" or attr_map.get("id") == "form2":
                self._in_form2 = True
                self._form_depth = 1
                self.found_form2 = True
                self.action = attr_map.get("action") or None
                return
            if self._in_form2:
                self._form_depth += 1

        if tag_l == "input":
            input_type = attr_map.get("type", "").lower()
            name = attr_map.get("name", "").strip()
            if input_type == "radio" and name:
                if MK_FIELD_RE.match(name):
                    self.global_mk_fields.add(name)
                    if self._in_form2:
                        self.mk_fields.add(name)
                elif DO_FIELD_RE.match(name):
                    self.global_do_fields.add(name)
                    if self._in_form2:
                        self.do_fields.add(name)

        if tag_l == "a":
            href = attr_map.get("href", "").strip()
            if href and "ipd_kuesionerdosen" in href.lower() and not href.lower().startswith("javascript:"):
                self.global_lecturer_links.append(href)

        if not self._in_form2:
            return

        if tag_l == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.lower().startswith("javascript:"):
                self.lecturer_links.append(href)
        elif tag_l == "h3":
            self._in_h3 = True
            self._h3_text = []
        elif tag_l == "table":
            classes = attr_map.get("class", "").split()
            if not self._in_filter_table and any(c.lower() == "filterbox" for c in classes):
                self._in_filter_table = True
                self._table_depth = 1
            elif self._in_filter_table:
                self._table_depth += 1
        elif tag_l == "tr" and self._in_filter_table:
            self._in_tr = True
            self._row_text = []
            self._row_cells = []
        elif tag_l == "td" and self._in_tr:
            self._in_td = True
            self._cell_text = []

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if not self._in_form2:
            return

        if tag_l == "h3" and self._in_h3:
            heading = " ".join("".join(self._h3_text).split())
            if heading:
                self.headings.append(heading)
            self._in_h3 = False
            self._h3_text = []
        elif tag_l == "td" and self._in_td:
            self._row_cells.append(" ".join("".join(self._cell_text).split()))
            self._in_td = False
            self._cell_text = []
        elif tag_l == "tr" and self._in_tr:
            full_row = " ".join("".join(self._row_text).split())
            if full_row and "isi kuesioner" not in full_row.lower() and self._row_cells:
                first_cell = self._row_cells[0]
                if first_cell and "-" in first_cell:
                    self.filled_lecturers.append(extract_display_name(first_cell))
            self._in_tr = False
            self._row_text = []
            self._row_cells = []
        elif tag_l == "table" and self._in_filter_table:
            self._table_depth -= 1
            if self._table_depth <= 0:
                self._in_filter_table = False
                self._table_depth = 0
        elif tag_l == "form":
            self._form_depth -= 1
            if self._form_depth <= 0:
                self._in_form2 = False
                self._form_depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_h3:
            self._h3_text.append(data)
        if self._in_tr:
            self._row_text.append(data)
        if self._in_td:
            self._cell_text.append(data)


def _sort_numbered_fields(fields: set[str], pattern: re.Pattern[str]) -> tuple[str, ...]:
    def sort_key(name: str) -> int:
        match = pattern.match(name)
        return int(match.group(1)) if match else 0

    return tuple(sorted(fields, key=sort_key))


def parse_form2(html: str) -> Form2Data:
    """Parse form#form2 structure including radio fields, lecturer links, and headings."""
    parser = _Form2Parser()
    parser.feed(html)

    mk_source = parser.mk_fields or parser.global_mk_fields
    do_source = parser.do_fields or parser.global_do_fields

    # Deduplicate lecturer links while preserving document order
    raw_links = parser.lecturer_links or parser.global_lecturer_links
    dedup_links = tuple(dict.fromkeys(raw_links))

    return Form2Data(
        action=parser.action,
        mk_fields=_sort_numbered_fields(mk_source, MK_FIELD_RE),
        do_fields=_sort_numbered_fields(do_source, DO_FIELD_RE),
        lecturer_links=dedup_links,
        filled_lecturers=tuple(parser.filled_lecturers),
        headings=tuple(parser.headings),
    )


def resolve_lecturer_name(form_data: Form2Data, fallback: str) -> str:
    """Extract lecturer name from form2 <h3> headings (index 1 in SIAKAD layout)."""
    if len(form_data.headings) >= 2:
        return form_data.headings[1]
    if len(form_data.headings) == 1:
        return form_data.headings[0]
    return fallback
