"""Typed internal records shared across jira-base."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from errors import (
    complete_error_message,
    normalize_error_message,
    redact_sensitive_message,
)


@dataclass(frozen=True)
class RuntimeConfig:
    """Contain validated Jira connection and collection configuration."""

    base_url: str
    pat: str = field(repr=False)
    request_timeout_seconds: float
    output_root: Path
    default_search_limit: int
    max_retries: int
    retry_backoff_seconds: float
    max_attachment_bytes: int
    max_total_attachment_bytes: int


@dataclass(frozen=True)
class CollectionSettings:
    """Describe collection behavior persisted in a dataset manifest."""

    download_attachments: bool
    page_size: int
    max_attachment_bytes: int
    max_total_attachment_bytes: int

    def to_dict(self) -> dict[str, object]:
        """Return the public manifest representation."""

        return {
            "download_attachments": self.download_attachments,
            "page_size": self.page_size,
            "max_attachment_bytes": self.max_attachment_bytes,
            "max_total_attachment_bytes": self.max_total_attachment_bytes,
        }


@dataclass(frozen=True)
class FailureRecord:
    """Represent one public scoped failure record."""

    scope: str
    operation: str
    message: str
    occurred_at: str
    http_status: int | None = None
    exception_type: str | None = None
    _complete_message: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Normalize the public message to one stable line."""

        complete_message = complete_error_message(self.message)
        object.__setattr__(self, "_complete_message", complete_message)
        object.__setattr__(self, "message", normalize_error_message(complete_message))

    @property
    def complete_message(self) -> str:
        """Return the complete private source for final sensitive-value filtering."""

        return self._complete_message

    def to_dict(self) -> dict[str, object]:
        """Return the schema-compatible public representation."""

        payload: dict[str, object] = {
            "scope": self.scope,
            "operation": self.operation,
            "message": self.message,
            "occurred_at": self.occurred_at,
        }
        if self.http_status is not None:
            payload["http_status"] = self.http_status
        if self.exception_type is not None:
            payload["exception_type"] = self.exception_type
        return payload


@dataclass(frozen=True)
class SelectionSnapshot:
    """Contain the unique Jira issues observed for one complete JQL."""

    issues: tuple[dict[str, object], ...]
    reported_total: int | None
    failures: tuple[FailureRecord, ...]

    @property
    def consistent(self) -> bool:
        """Return whether the selected issue set reconciled completely."""

        return not self.failures


@dataclass(frozen=True)
class HistoryCollection:
    """Contain changelog records and their actual Jira source endpoint."""

    records: tuple[dict[str, object], ...]
    source_api: str


@dataclass(frozen=True)
class IssueCollectionResult:
    """Contain one issue collection outcome and optional usable bundle."""

    issue_key: str
    status: str
    bundle: dict[str, object] | None
    failures: tuple[FailureRecord, ...]


Clock = Callable[[], str]


def warning_details(pat: str, *warnings: str | None) -> tuple[tuple[str, str], ...]:
    """Render cleanup warnings separately from the primary command result."""

    return tuple(
        ("Warning", redact_sensitive_message(warning, pat))
        for warning in warnings
        if warning is not None
    )


@dataclass(frozen=True)
class CommandResult:
    """Represent one command outcome and its process exit behavior."""

    status: str
    message: str
    exit_code: int
    path: Path | None = None
    details: tuple[tuple[str, object], ...] = ()

    @classmethod
    def success(
        cls,
        message: str,
        *,
        path: Path | None = None,
        details: tuple[tuple[str, object], ...] = (),
    ) -> "CommandResult":
        """Build a successful result."""

        return cls("success", message, 0, path, details)

    @classmethod
    def incomplete(
        cls,
        message: str,
        *,
        path: Path,
        details: tuple[tuple[str, object], ...] = (),
    ) -> "CommandResult":
        """Build a committed but incomplete result."""

        return cls("incomplete", message, 1, path, details)

    @classmethod
    def failure(
        cls,
        message: str,
        *,
        details: tuple[tuple[str, object], ...] = (),
    ) -> "CommandResult":
        """Build a failed result without a committed dataset."""

        return cls("failed", normalize_error_message(message), 1, details=details)