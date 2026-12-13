"""Logging with rotating files and sensitive-data redaction."""

from __future__ import annotations

import logging
import os
import re
from logging.handlers import RotatingFileHandler

from .configuration import LOG_DIR

SENSITIVE_PATTERNS: list[re.Pattern[str]] = [
    # Bearer tokens must be matched before the key=value patterns below,
    # which would otherwise consume only the header name ("authorization: B")
    # and leave the credential itself in the output.
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(password|passwd|pwd)\s*[=:]\s*(?:\"[^\"]*\"|'[^']*'|\S+)"),
    re.compile(
        r"(?i)(cookie|session|token|access_token|refresh_token|authorization|"
        r"api[_-]?key|secret|license)\s*[=:]\s*(?:\"[^\"]*\"|'[^']*'|[^&\s]+)"
    ),
]

# Sensitive keys matched against dict keys (any nesting depth) and URL
# query parameter names embedded in free text.
SENSITIVE_KEYS = {
    "token", "access_token", "refresh_token", "session", "session_id",
    "auth", "authorization", "password", "passwd", "pwd", "secret",
    "api_key", "apikey", "cookie", "code", "state", "license",
    "license_key", "credential", "credentials",
}

SENSITIVE_QUERY_KEYS = SENSITIVE_KEYS

_URL_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:token|access_token|refresh_token|session|session_id|auth|"
    r"authorization|password|passwd|pwd|secret|api[_-]?key|code|state|license)"
    r"\s*[=:])[^&\s\"']+"
)

REDACTED = "***REDACTED***"


def _is_sensitive_key(key: object) -> bool:
    text = str(key).strip().lower()
    return text in SENSITIVE_KEYS or any(
        part in text for part in ("password", "passwd", "secret", "api_key", "apikey", "access_token", "refresh_token")
    )


def redact_text(text: str) -> str:
    out = str(text)
    out = _URL_QUERY_SECRET.sub(lambda m: m.group(1) + REDACTED, out)
    for pat in SENSITIVE_PATTERNS:
        out = pat.sub(
            lambda m: m.group(0).split("=")[0].split(":")[0].strip() + "=***REDACTED***"
            if ("=" in m.group(0) or ":" in m.group(0))
            else "***REDACTED***",
            out,
        )
    return out


def redact_value(value):  # type: ignore[no-untyped-def]
    """Recursively redact sensitive values in nested structures.

    Dict values under sensitive keys are replaced wholesale; strings are
    passed through :func:`redact_text`; other scalars pass unchanged.
    Keys themselves are redacted as text too (a token can be a key).
    """
    if isinstance(value, dict):
        return {
            redact_text(str(k)): (REDACTED if _is_sensitive_key(k) else redact_value(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return type(value)(redact_value(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return type(value)(redact_value(v) for v in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def sanitize_url(url: str) -> str:
    # strip query params that may be sensitive; keep host/path. Userinfo
    # (user:password@) is dropped too — netloc would otherwise leak it.
    try:
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = host
        if parts.port:
            netloc = f"{host}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except Exception:
        return url


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact_text(str(record.msg))
            if isinstance(record.args, dict):
                record.args = redact_value(record.args)  # type: ignore[assignment]
            elif record.args:
                record.args = tuple(
                    redact_value(a) if isinstance(a, (dict, list, tuple, set)) else (redact_text(str(a)) if isinstance(a, str) else a)
                    for a in record.args
                )
        except Exception:
            pass
        return True


def setup_logging(verbosity: str = "info") -> logging.Logger:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(LOG_DIR, 0o700)
    except OSError:
        pass
    logger = logging.getLogger("amazon_music_desktop")
    logger.setLevel(logging.DEBUG if verbosity == "debug" else logging.INFO)
    if logger.handlers:
        return logger
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        LOG_DIR / "app.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(RedactingFilter())
    logger.addHandler(file_handler)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(RedactingFilter())
    logger.addHandler(console)
    return logger


def get_logger(name: str = "amazon_music_desktop") -> logging.Logger:
    """Return a logger nested under the app logger.

    Handlers are attached to the ``amazon_music_desktop`` logger by
    ``setup_logging``; module loggers must be children of it (or their
    records never reach a handler and are silently dropped).
    """
    if name == "amazon_music_desktop":
        return logging.getLogger(name)
    return logging.getLogger(f"amazon_music_desktop.{name}")
