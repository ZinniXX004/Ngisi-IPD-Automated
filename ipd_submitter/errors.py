"""Structured exception hierarchy and secret-safe error formatting for ipd_submitter."""

from __future__ import annotations

import re
from dataclasses import dataclass


_COOKIE_SECRET_RE = re.compile(
    r"(?i)\b(PHPSESSID|BIGipServer[A-Za-z0-9_.-]*|TS[0-9a-fA-F]{6,}|Cookie)\s*[:=]\s*[^\s;\"']+"
)


def sanitize_error_text(text: str) -> str:
    """Redact potential session cookies or tokens from diagnostic strings."""
    return _COOKIE_SECRET_RE.sub(lambda m: f"{m.group(1)}=<REDACTED>", text)


class IPDError(Exception):
    """Base structured exception carrying user-facing explanation and recovery advice."""

    code: str = "ERR_GENERAL"
    title: str = "Terjadi Kesalahan"

    def __init__(
        self,
        message: str,
        *,
        suggestion: str = "",
        technical_detail: str = "",
        code: str | None = None,
        title: str | None = None,
    ) -> None:
        self.message = sanitize_error_text(message)
        self.suggestion = sanitize_error_text(suggestion)
        self.technical_detail = sanitize_error_text(technical_detail)
        if code is not None:
            self.code = code
        if title is not None:
            self.title = title
        super().__init__(self.message)

    def format_multiline(self) -> str:
        lines = [f"[{self.code}] {self.title}: {self.message}"]
        if self.suggestion:
            lines.append(f"Saran perbaikan: {self.suggestion}")
        if self.technical_detail:
            lines.append(f"Detail teknis: {self.technical_detail}")
        return "\n".join(lines)


class SessionError(IPDError):
    code = "ERR_SESSION"
    title = "Sesi SIAKAD Tidak Valid"


class WafBlockedError(SessionError):
    code = "ERR_WAF_BLOCKED"
    title = "Terblokir WAF / Verifikasi Bot"


class NetworkError(IPDError):
    code = "ERR_NETWORK"
    title = "Gangguan Koneksi Jaringan"


class TlsCertificateError(NetworkError):
    code = "ERR_TLS_CERT"
    title = "Verifikasi Sertifikat HTTPS Gagal"


class HttpStatusError(NetworkError):
    code = "ERR_HTTP_STATUS"
    title = "Server Mengembalikan Status HTTP Error"


class HtmlParseError(IPDError):
    code = "ERR_HTML_PARSE"
    title = "Gagal Membaca Struktur Halaman SIAKAD"


class RunCancelled(IPDError):
    code = "ERR_CANCELLED"
    title = "Proses Dihentikan"


@dataclass(frozen=True)
class FailureRecord:
    """Captures an isolated per-course or per-lecturer error without aborting the run."""

    scope: str
    target: str
    code: str
    message: str
    suggestion: str = ""
