#!/usr/bin/env python3
"""CLI entry point for SIAKAD ITS IPD Auto-Submitter."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ipd_submitter.config import VALID_RATINGS, VALID_SCOPES, resolve_config
from ipd_submitter.errors import IPDError, RunCancelled, SessionError
from ipd_submitter.logger import log
from ipd_submitter.runner import IPDRunner


BASE_DIR = Path(__file__).resolve().parent


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto_fill.py",
        description="Auto-submit kuesioner IPD (Mata Kuliah & Dosen) di SIAKAD ITS.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Cek sesi dan status semua IPD tanpa mengirim form apa pun.",
    )
    parser.add_argument(
        "--rating",
        type=int,
        choices=VALID_RATINGS,
        default=None,
        help="Skor penilaian IPD (1-4). Override DEFAULT_PENILAIAN.",
    )
    parser.add_argument(
        "--comment",
        type=str,
        default=None,
        help="Komentar opsional untuk field txtKomentar.",
    )
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Simpan tanpa mengirim chkPermanent=1.",
    )
    parser.add_argument(
        "--only",
        choices=VALID_SCOPES,
        default="all",
        help="Batasi pengisian: all (default), mk (mata kuliah saja), atau dosen (dosen saja).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Jeda detik antar pengiriman POST (default: 0.5).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        help="Timeout HTTP per request dalam detik (default: 20).",
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=None,
        help="Path kustom ke settings.py (default: ./settings.py).",
    )
    parser.add_argument(
        "--cookie-file",
        type=Path,
        default=None,
        help="Baca header Cookie mentah dari file teks terpisah.",
    )
    parser.add_argument(
        "--semester-term",
        choices=("1", "2", "3"),
        default=None,
        help="Override semesterTerm (1=Gasal, 2=Genap, 3=Pendek).",
    )
    parser.add_argument(
        "--tahun-ajaran",
        type=str,
        default=None,
        help="Override thnAjaran 4 digit (mis. 2026).",
    )
    parser.add_argument(
        "--proxy",
        type=str,
        default=None,
        help="Proxy HTTP/HTTPS opsional (mis. http://127.0.0.1:8080).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Tampilkan diagnostik respons HTML (URL, title, cuplikan teks tanpa cookie).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        config = resolve_config(
            BASE_DIR,
            settings_path=args.settings,
            cookie_file=args.cookie_file,
            cli_rating=args.rating,
            cli_comment=args.comment,
            cli_draft=args.draft,
            cli_dry_run=args.dry_run,
            cli_only=args.only,
            cli_delay=args.delay,
            cli_timeout=args.timeout,
            cli_semester_term=args.semester_term,
            cli_tahun_ajaran=args.tahun_ajaran,
            cli_proxy=args.proxy,
            cli_debug=args.debug,
        )
    except Exception as exc:
        log.error("Konfigurasi tidak valid: %s", exc)
        return 2

    runner = IPDRunner(config)
    try:
        summary = runner.run()
    except RunCancelled as exc:
        log.warn("%s", exc.message)
        return 130
    except SessionError as exc:
        for line in exc.format_multiline().splitlines():
            log.error("%s", line)
        return 1
    except IPDError as exc:
        for line in exc.format_multiline().splitlines():
            log.error("%s", line)
        return 1
    except KeyboardInterrupt:
        log.warn("Dihentikan oleh pengguna.")
        return 130
    except Exception as exc:
        log.error("[ERR_UNEXPECTED] Kesalahan tidak terduga: %s", exc)
        return 1

    return 1 if summary.has_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
