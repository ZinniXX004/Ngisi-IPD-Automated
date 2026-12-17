"""Configuration loading and cookie parsing for SIAKAD ITS IPD submission."""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


VALID_RATINGS = (1, 2, 3, 4)
VALID_SCOPES = ("all", "mk", "dosen")
PLACEHOLDER_COOKIE_RE = re.compile(r"PHPSESSID=x{8,}", re.IGNORECASE)
BUNDLED_CERT_REL = Path("certs") / "SectigoPublicServerAuthenticationCAOVR36.pem"


def resolve_bundled_ca_cert(base_dir: Path | None = None) -> Path | None:
    """Locate the bundled Sectigo intermediate CA cert in source or PyInstaller bundle."""
    candidates: list[Path] = []
    if base_dir is not None:
        candidates.append(base_dir / BUNDLED_CERT_REL)

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / BUNDLED_CERT_REL)

    candidates.append(Path(__file__).resolve().parents[1] / BUNDLED_CERT_REL)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime configuration for an IPD submission run."""

    cookie: str
    rating: int = 4
    comment: str = ""
    permanent: bool = True
    base_url: str = "https://akademik.its.ac.id"
    timeout: float = 20.0
    delay: float = 0.5
    dry_run: bool = False
    only: str = "all"
    semester_term: str | None = None
    tahun_ajaran: str | None = None
    proxy: str | None = None
    ca_cert_path: Path | None = None
    debug: bool = False

    def validate(self) -> None:
        if self.rating not in VALID_RATINGS:
            raise ValueError(f"rating harus bernilai 1..4, diterima: {self.rating!r}")
        if self.only not in VALID_SCOPES:
            raise ValueError(f"only harus salah satu dari {VALID_SCOPES}, diterima: {self.only!r}")
        if self.timeout <= 0:
            raise ValueError(f"timeout harus > 0, diterima: {self.timeout!r}")
        if self.delay < 0:
            raise ValueError(f"delay harus >= 0, diterima: {self.delay!r}")
        if self.semester_term is not None and self.semester_term not in ("1", "2", "3"):
            raise ValueError(
                f"semester_term harus '1' (Gasal), '2' (Genap), atau '3' (Pendek), "
                f"diterima: {self.semester_term!r}"
            )
        if self.tahun_ajaran is not None and not re.fullmatch(r"\d{4}", self.tahun_ajaran):
            raise ValueError(
                f"tahun_ajaran harus 4 digit tahun (mis. '2026'), diterima: {self.tahun_ajaran!r}"
            )
        parse_cookie_string(self.cookie)


def parse_cookie_string(raw_cookie: str) -> list[tuple[str, str]]:
    """Parse a raw browser Cookie header into validated (name, value) pairs.

    Handles accidental leading 'Cookie:', surrounding quotes, trailing semicolons,
    and cookie values containing '=' characters (e.g. Base64 padding).
    """
    if not raw_cookie or not raw_cookie.strip():
        raise ValueError("Cookie kosong. Isi COOKIE di settings.py, .env, atau --cookie-file.")

    cleaned = raw_cookie.strip()
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned[len("cookie:") :].strip()

    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()

    if PLACEHOLDER_COOKIE_RE.search(cleaned):
        raise ValueError(
            "Cookie masih berisi placeholder contoh (PHPSESSID=xxxx...). "
            "Ganti dengan header Cookie asli dari sesi browser SIAKAD ITS."
        )

    pairs: list[tuple[str, str]] = []
    for segment in cleaned.split(";"):
        part = segment.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(
                f"Segmen cookie tidak valid (tanpa '='): {part[:24]!r}"
            )
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ValueError("Ditemukan nama cookie kosong.")
        pairs.append((key, value))

    if not pairs:
        raise ValueError("Tidak ada pasangan cookie key=value yang valid.")

    return pairs


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Read key=value pairs from a .env file without external dependencies."""
    if not path.is_file():
        return {}

    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def load_settings_module(path: Path) -> dict[str, Any]:
    """Load configuration attributes from a Python settings file if present."""
    if not path.is_file():
        return {}

    spec = importlib.util.spec_from_file_location("its_ipd_user_settings", str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Gagal memuat file settings: {path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    result: dict[str, Any] = {}
    for attr in ("COOKIE", "DEFAULT_PENILAIAN", "KOMENTAR", "PERMANENT", "DELAY_SECONDS", "BASE_URL"):
        if hasattr(module, attr):
            result[attr] = getattr(module, attr)
    return result


def _parse_bool(raw: Any, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off"):
        return False
    return default


def resolve_config(
    base_dir: Path,
    *,
    settings_path: Path | None = None,
    env_path: Path | None = None,
    cookie_file: Path | None = None,
    cli_rating: int | None = None,
    cli_comment: str | None = None,
    cli_draft: bool = False,
    cli_dry_run: bool = False,
    cli_only: str = "all",
    cli_delay: float | None = None,
    cli_timeout: float = 20.0,
    cli_semester_term: str | None = None,
    cli_tahun_ajaran: str | None = None,
    cli_proxy: str | None = None,
    cli_debug: bool = False,
) -> AppConfig:
    """Resolve configuration using precedence: CLI > env vars > .env > settings.py."""
    settings_file = settings_path or (base_dir / "settings.py")
    dotenv_file = env_path or (base_dir / ".env")

    settings_data = load_settings_module(settings_file)
    dotenv_data = load_dotenv_file(dotenv_file)

    def get_env(name: str) -> str | None:
        val = os.environ.get(name)
        if val is not None and val != "":
            return val
        return dotenv_data.get(name)

    cookie: str = ""
    if cookie_file is not None:
        if not cookie_file.is_file():
            raise FileNotFoundError(f"File cookie tidak ditemukan: {cookie_file}")
        cookie = cookie_file.read_text(encoding="utf-8").strip()
    elif get_env("ITS_COOKIE"):
        cookie = get_env("ITS_COOKIE") or ""
    elif settings_data.get("COOKIE"):
        cookie = str(settings_data["COOKIE"])

    raw_rating = (
        cli_rating
        if cli_rating is not None
        else get_env("ITS_DEFAULT_RATING")
        if get_env("ITS_DEFAULT_RATING") is not None
        else settings_data.get("DEFAULT_PENILAIAN", 4)
    )
    try:
        rating = int(raw_rating)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Nilai penilaian tidak valid: {raw_rating!r}") from exc

    if cli_comment is not None:
        comment = cli_comment
    elif get_env("ITS_COMMENT") is not None:
        comment = get_env("ITS_COMMENT") or ""
    else:
        comment = str(settings_data.get("KOMENTAR", ""))

    if cli_draft:
        permanent = False
    elif get_env("ITS_PERMANENT") is not None:
        permanent = _parse_bool(get_env("ITS_PERMANENT"), True)
    else:
        permanent = _parse_bool(settings_data.get("PERMANENT"), True)

    if cli_delay is not None:
        delay = cli_delay
    elif get_env("ITS_DELAY") is not None:
        delay = float(get_env("ITS_DELAY") or 0.5)
    else:
        delay = float(settings_data.get("DELAY_SECONDS", 0.5))

    base_url = (
        get_env("ITS_BASE_URL")
        or str(settings_data.get("BASE_URL") or "https://akademik.its.ac.id")
    ).rstrip("/")

    ca_cert_path = resolve_bundled_ca_cert(base_dir)

    config = AppConfig(
        cookie=cookie,
        rating=rating,
        comment=comment,
        permanent=permanent,
        base_url=base_url,
        timeout=cli_timeout,
        delay=delay,
        dry_run=cli_dry_run,
        only=cli_only,
        semester_term=cli_semester_term,
        tahun_ajaran=cli_tahun_ajaran,
        proxy=cli_proxy or get_env("ITS_PROXY"),
        ca_cert_path=ca_cert_path,
        debug=cli_debug,
    )
    config.validate()
    return config
