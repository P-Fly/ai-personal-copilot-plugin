"""Initialize and validate the standalone Jira configuration."""

from __future__ import annotations

import math
import os
import stat
from pathlib import Path
from urllib.parse import urlsplit

from context import DEFAULT_OUTPUT_ROOT, RuntimeContext
from errors import ConfigurationError
from models import RuntimeConfig
from paths import resolve_local_path
from services.strict_json import strict_json_loads


_REQUIRED = frozenset({"base_url", "pat"})
_DEFAULTS = {
    "output_root": DEFAULT_OUTPUT_ROOT.as_posix(),
    "request_timeout_seconds": 60,
    "default_search_limit": 50,
    "max_retries": 3,
    "retry_backoff_seconds": 1,
    "max_attachment_bytes": 100 * 1024**2,
    "max_total_attachment_bytes": 1024**3,
}
_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


def initialize_config(context: RuntimeContext) -> None:
    """Write the bundled example without replacing any existing config."""

    path = _local_path(context.config_path, context.skill_root, "Configuration path")
    template = context.skill_root / "templates" / "config.template.json"
    try:
        template = resolve_local_path(template, base=context.skill_root)
        content = template.read_text(encoding="utf-8")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as config_file:
            config_file.write(content)
    except FileExistsError as error:
        raise ConfigurationError("Configuration already exists; it was not overwritten.") from error
    except (OSError, UnicodeError, ValueError) as error:
        raise ConfigurationError("Unable to initialize the configuration file.") from error


def load_runtime_config(context: RuntimeContext) -> RuntimeConfig:
    """Read and validate a private config without contacting Jira."""

    path = _local_path(context.config_path, context.skill_root, "Configuration path")
    try:
        status = path.stat()
        if not stat.S_ISREG(status.st_mode):
            raise ConfigurationError("Configuration must be a regular file.")
        if os.name == "posix" and (status.st_uid != os.getuid() or status.st_mode & 0o077):
            raise ConfigurationError("Configuration must be owned and accessible only by the current user.")
        data: object = strict_json_loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigurationError("Configuration file is missing. Run config init first.") from error
    except (OSError, ValueError, RecursionError) as error:
        raise ConfigurationError("Unable to read configuration as strict UTF-8 JSON.") from error

    if not isinstance(data, dict):
        raise ConfigurationError("Configuration must be a JSON object.")
    if data.keys() - (_REQUIRED | _DEFAULTS.keys()):
        raise ConfigurationError("Configuration contains an unknown field.")
    values: dict[str, object] = {**_DEFAULTS, **data}
    base_url = _validate_url(_text(values, "base_url"))
    pat = _text(values, "pat")
    if not pat.isascii() or any(not 33 <= ord(character) <= 126 for character in pat):
        raise ConfigurationError("pat must be a printable token with no whitespace.")
    output_root = _local_path(Path(_text(values, "output_root")), context.skill_root, "output_root")
    try:
        if output_root.exists() and not output_root.is_dir():
            raise ConfigurationError("output_root must be a directory.")
    except OSError as error:
        raise ConfigurationError("Unable to inspect output_root.") from error

    return RuntimeConfig(
        base_url=base_url,
        pat=pat,
        request_timeout_seconds=_number(values, "request_timeout_seconds", positive=True),
        output_root=output_root,
        default_search_limit=_integer(values, "default_search_limit", minimum=1),
        max_retries=_integer(values, "max_retries", minimum=0),
        retry_backoff_seconds=_number(values, "retry_backoff_seconds", positive=False),
        max_attachment_bytes=_integer(values, "max_attachment_bytes", minimum=1),
        max_total_attachment_bytes=_integer(values, "max_total_attachment_bytes", minimum=1),
    )


def _local_path(value: Path, root: Path, subject: str) -> Path:
    try:
        return resolve_local_path(value, base=root, confined=not value.is_absolute())
    except (OSError, ValueError) as error:
        raise ConfigurationError(f"{subject} must be a usable path without links or parent traversal.") from error


def _text(values: dict[str, object], key: str) -> str:
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{key} must be a non-empty string.")
    return value


def _integer(values: dict[str, object], key: str, *, minimum: int) -> int:
    value = values[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ConfigurationError(f"{key} must be an integer of at least {minimum}.")
    return value


def _number(values: dict[str, object], key: str, *, positive: bool) -> float:
    value = values[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{key} must be a finite number.")
    try:
        parsed = float(value)
    except OverflowError as error:
        raise ConfigurationError(f"{key} must be a finite number.") from error
    if not math.isfinite(parsed) or parsed < 0 or (positive and parsed == 0):
        constraint = "positive" if positive else "non-negative"
        raise ConfigurationError(f"{key} must be a finite {constraint} number.")
    return parsed


def _validate_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ConfigurationError("base_url must be an absolute Jira URL with a valid port.") from error
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "?" in value
        or "#" in value
        or "\\" in value
        or not value.isascii()
        or any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in value)
        or (port is not None and port < 1)
    ):
        raise ConfigurationError(
            "base_url must be an absolute ASCII Jira URL without credentials, query, or fragment."
        )
    if parsed.scheme != "https" and parsed.hostname.lower() not in _LOOPBACK:
        raise ConfigurationError("base_url must use HTTPS except on loopback.")
    return value.rstrip("/")
