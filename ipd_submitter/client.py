"""Stdlib HTTP session client with custom CA, F5 BIG-IP cookies, and resilient error handling."""

from __future__ import annotations

import gzip
import http.cookiejar
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from pathlib import Path

from ipd_submitter.config import parse_cookie_string
from ipd_submitter.errors import NetworkError, TlsCertificateError


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
TRANSIENT_HTTP_CODES = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class HttpResponse:
    """Decoded HTTP response returned by SiakadClient."""

    status_code: int
    url: str
    text: str
    headers: dict[str, str]


def build_ssl_context(extra_ca_cert: Path | None = None) -> ssl.SSLContext:
    """Create a verified SSLContext that trusts system CAs plus the bundled Sectigo intermediate."""
    try:
        ctx = ssl.create_default_context()
        env_bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("SSL_CERT_FILE")
        if env_bundle and Path(env_bundle).is_file():
            ctx.load_verify_locations(cafile=env_bundle)
        if extra_ca_cert is not None and extra_ca_cert.is_file():
            ctx.load_verify_locations(cafile=str(extra_ca_cert))
        return ctx
    except (ssl.SSLError, OSError) as exc:
        raise TlsCertificateError(
            "Gagal memuat sertifikat CA untuk koneksi HTTPS.",
            suggestion=(
                "Pastikan file certs/SectigoPublicServerAuthenticationCAOVR36.pem tidak rusak "
                "dan tidak terblokir antivirus."
            ),
            technical_detail=str(exc),
        ) from exc


def _decode_body(raw_bytes: bytes, content_encoding: str, content_type: str) -> str:
    encoding = content_encoding.lower().strip()
    data = raw_bytes
    if "gzip" in encoding and raw_bytes:
        try:
            data = gzip.decompress(raw_bytes)
        except (gzip.BadGzipFile, OSError, EOFError):
            data = raw_bytes
    elif "deflate" in encoding and raw_bytes:
        try:
            data = zlib.decompress(raw_bytes)
        except zlib.error:
            try:
                data = zlib.decompress(raw_bytes, -zlib.MAX_WBITS)
            except zlib.error:
                data = raw_bytes

    charset = "utf-8"
    if "charset=" in content_type.lower():
        charset = content_type.lower().split("charset=", 1)[1].split(";", 1)[0].strip()

    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _classify_network_error(exc: BaseException, url: str) -> NetworkError:
    """Convert low-level urllib/socket/SSL exceptions into actionable domain errors."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc

    if isinstance(reason, ssl.SSLCertVerificationError):
        return TlsCertificateError(
            f"Sertifikat HTTPS untuk {url} gagal diverifikasi.",
            suggestion=(
                "Pastikan jam & tanggal sistem Windows akurat, sertifikat "
                "SectigoPublicServerAuthenticationCAOVR36.pem tersedia, dan tidak ada proxy/antivirus "
                "yang menyisipkan sertifikat SSL tidak dikenal."
            ),
            technical_detail=str(reason),
        )

    if isinstance(reason, ssl.SSLError):
        return TlsCertificateError(
            f"Handshake TLS/SSL gagal saat menghubungi {url}.",
            suggestion="Periksa koneksi internet, VPN, atau firewall kampus/antivirus lalu coba lagi.",
            technical_detail=str(reason),
        )

    if isinstance(reason, (TimeoutError, socket.timeout)):
        return NetworkError(
            f"Koneksi ke {url} melewati batas waktu (timeout).",
            code="ERR_NETWORK_TIMEOUT",
            title="Koneksi Timeout",
            suggestion="Server SIAKAD ITS mungkin sedang padat atau internet lambat. Coba ulangi beberapa saat lagi.",
            technical_detail=str(reason),
        )

    if isinstance(reason, socket.gaierror):
        return NetworkError(
            f"Alamat server tidak dapat diresolusi (DNS error) untuk {url}.",
            code="ERR_NETWORK_DNS",
            title="Gagal Resolusi DNS",
            suggestion="Periksa koneksi internet / Wi-Fi / DNS Anda dan pastikan akademik.its.ac.id bisa dibuka di browser.",
            technical_detail=str(reason),
        )

    if isinstance(reason, ConnectionRefusedError):
        return NetworkError(
            f"Koneksi ditolak oleh server atau proxy saat mengakses {url}.",
            code="ERR_CONNECTION_REFUSED",
            title="Koneksi Ditolak",
            suggestion="Jika memakai proxy/VPN, periksa pengaturan proxy Anda atau matikan proxy sementara.",
            technical_detail=str(reason),
        )

    if isinstance(reason, (ConnectionResetError, BrokenPipeError)):
        return NetworkError(
            f"Koneksi terputus mendadak oleh server saat mengakses {url}.",
            code="ERR_CONNECTION_RESET",
            title="Koneksi Terputus",
            suggestion="Naikkan jeda antar request (mis. 1.0 - 1.5 detik) dan coba jalankan kembali.",
            technical_detail=str(reason),
        )

    return NetworkError(
        f"Gagal menghubungi {url}.",
        suggestion="Periksa koneksi internet, status SIAKAD ITS di browser, atau konfigurasi proxy/VPN Anda.",
        technical_detail=str(reason),
    )


class SiakadClient:
    """Stateful HTTP client for https://akademik.its.ac.id using Python stdlib only."""

    def __init__(
        self,
        *,
        base_url: str,
        raw_cookie: str,
        timeout: float = 20.0,
        ca_cert_path: Path | None = None,
        proxy: str | None = None,
        max_retries: int = 2,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.cookie_jar = http.cookiejar.CookieJar()
        self._load_initial_cookies(raw_cookie)

        parsed_base = urllib.parse.urlparse(self.base_url)
        is_loopback = parsed_base.hostname in ("127.0.0.1", "localhost", "::1")

        ssl_ctx = build_ssl_context(ca_cert_path)
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(self.cookie_jar),
            urllib.request.HTTPSHandler(context=ssl_ctx),
        ]
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        elif is_loopback:
            handlers.append(urllib.request.ProxyHandler({}))

        self._opener = urllib.request.build_opener(*handlers)
        self._base_headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
        }

    def _load_initial_cookies(self, raw_cookie: str) -> None:
        parsed = urllib.parse.urlparse(self.base_url)
        host = parsed.hostname or "akademik.its.ac.id"
        is_https = parsed.scheme == "https"

        for name, value in parse_cookie_string(raw_cookie):
            cookie = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=host,
                domain_specified=False,
                domain_initial_dot=False,
                path="/",
                path_specified=True,
                secure=is_https,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
            self.cookie_jar.set_cookie(cookie)

    def resolve_url(self, path_or_url: str) -> str:
        return urllib.parse.urljoin(f"{self.base_url}/", path_or_url)

    def _request_once(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None = None,
        referer: str | None = None,
    ) -> HttpResponse:
        headers = dict(self._base_headers)
        if referer:
            headers["Referer"] = referer

        encoded_body: bytes | None = None
        if data is not None:
            encoded_body = urllib.parse.urlencode(data).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.base_url

        req = urllib.request.Request(url, data=encoded_body, headers=headers, method=method)

        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                text = _decode_body(
                    raw,
                    resp_headers.get("content-encoding", ""),
                    resp_headers.get("content-type", ""),
                )
                return HttpResponse(
                    status_code=resp.status,
                    url=resp.geturl(),
                    text=text,
                    headers=resp_headers,
                )
        except urllib.error.HTTPError as err:
            try:
                raw = err.read() if err.fp is not None else b""
                resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
                text = _decode_body(
                    raw,
                    resp_headers.get("content-encoding", ""),
                    resp_headers.get("content-type", ""),
                )
                return HttpResponse(
                    status_code=err.code,
                    url=err.geturl() or url,
                    text=text,
                    headers=resp_headers,
                )
            finally:
                err.close()
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, OSError) as exc:
            raise _classify_network_error(exc, url) from exc

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        data: dict[str, str] | None = None,
        referer: str | None = None,
        retry_transient: bool = False,
    ) -> HttpResponse:
        url = self.resolve_url(path_or_url)
        attempts = (self.max_retries + 1) if retry_transient else 1
        last_error: NetworkError | None = None

        for attempt in range(1, attempts + 1):
            try:
                res = self._request_once(method, url, data=data, referer=referer)
                if retry_transient and res.status_code in TRANSIENT_HTTP_CODES and attempt < attempts:
                    time.sleep(0.8 * attempt)
                    continue
                return res
            except TlsCertificateError:
                raise
            except NetworkError as exc:
                last_error = exc
                is_retryable = exc.code in ("ERR_NETWORK_TIMEOUT", "ERR_CONNECTION_RESET")
                if retry_transient and is_retryable and attempt < attempts:
                    time.sleep(0.8 * attempt)
                    continue
                raise

        assert last_error is not None
        raise last_error

    def get(
        self,
        path_or_url: str,
        *,
        referer: str | None = None,
        retry_transient: bool = True,
    ) -> HttpResponse:
        return self._request("GET", path_or_url, referer=referer, retry_transient=retry_transient)

    def post(
        self,
        path_or_url: str,
        *,
        data: dict[str, str],
        referer: str | None = None,
        retry_transient: bool = False,
    ) -> HttpResponse:
        return self._request(
            "POST",
            path_or_url,
            data=data,
            referer=referer,
            retry_transient=retry_transient,
        )
