"""Domain exceptions for expected jira-base failures."""

from __future__ import annotations


MAX_PUBLIC_ERROR_CHARS = 4096
REDACTION_MARKERS = ("[REDACTED]", "[FILTERED]", "***", "???")


def _single_line_message(value: object) -> str:
    """Return complete single-line text without applying the public limit."""

    complete_message = getattr(value, "_complete_message", None)
    message = (
        complete_message
        if isinstance(complete_message, str)
        else str(value)
    ).replace("\r", "\n")
    normalized = " ".join(
        part.strip()
        for part in message.split("\n")
        if part.strip()
    )
    if normalized:
        return normalized
    return type(value).__name__


def normalize_error_message(value: object) -> str:
    """Return one stable bounded single-line error message."""

    return _single_line_message(value)[:MAX_PUBLIC_ERROR_CHARS]


def complete_error_message(value: object) -> str:
    """Return the complete normalized source for later sensitive-value filtering."""

    return _single_line_message(value)


def redact_sensitive_message(value: object, sensitive_value: str) -> str:
    """Return one normalized message without the configured sensitive value."""

    normalized = _single_line_message(value)
    if not sensitive_value:
        return normalized[:MAX_PUBLIC_ERROR_CHARS]
    marker = next(
        candidate
        for candidate in REDACTION_MARKERS
        if sensitive_value not in candidate
    )
    redacted = normalized.replace(sensitive_value, marker)
    if (
        redacted == normalized
        and len(normalized) == MAX_PUBLIC_ERROR_CHARS
        and len(sensitive_value) > MAX_PUBLIC_ERROR_CHARS
    ):
        for start in range(len(normalized)):
            fragment = normalized[start:]
            if len(fragment) >= 16 and sensitive_value.startswith(fragment):
                redacted = normalized[:start] + marker
                break
    return redacted[:MAX_PUBLIC_ERROR_CHARS]


class JiraBaseOpsError(Exception):
    """Base class for expected command failures."""

    def __init__(self, message: object) -> None:
        self._complete_message = _single_line_message(message)
        self.warnings: list[str] = []
        super().__init__(self._complete_message[:MAX_PUBLIC_ERROR_CHARS])


class ConfigurationError(JiraBaseOpsError):
    """Raised when local configuration is absent or invalid."""


class DatasetError(JiraBaseOpsError):
    """Raised when a dataset cannot be read, validated, or committed."""


class SchemaError(DatasetError):
    """Raised when bundled schemas or dataset documents are invalid."""


class TransportError(JiraBaseOpsError):
    """Raised when one Jira request cannot complete."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retryable = retryable