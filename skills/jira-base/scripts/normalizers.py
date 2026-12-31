"""Stable normalization with complete Jira source records."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone

from time_utils import format_source_utc


def require_object(value: object, *, subject: str) -> dict[str, object]:
    """Return a shallow object copy or reject malformed Jira data."""

    if not isinstance(value, Mapping):
        raise ValueError(f"{subject} must be an object.")
    return {str(key): item for key, item in value.items()}


def require_string(value: object, *, subject: str) -> str:
    """Return a non-empty string or reject malformed Jira data."""

    if not isinstance(value, str) or not value:
        raise ValueError(f"{subject} must be a non-empty string.")
    return value


def require_nonnegative_integer(value: object, *, subject: str) -> int:
    """Return a non-negative integer or reject malformed Jira data."""

    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{subject} must be a non-negative integer.")
    return value


def require_member(
    raw: Mapping[str, object],
    key: str,
    *,
    subject: str,
) -> object:
    """Return one present source member without inventing a null value."""

    if key not in raw:
        raise ValueError(f"{subject} is missing.")
    return raw[key]


def nullable_string(value: object, *, subject: str) -> str | None:
    """Preserve a string or a genuine null and reject malformed facts."""

    if value is None or isinstance(value, str):
        return value
    raise ValueError(f"{subject} must be a string or null.")


def require_nullable_string_member(
    raw: Mapping[str, object],
    key: str,
    *,
    subject: str,
) -> str | None:
    """Return one present nullable string member without inventing null."""

    return nullable_string(
        require_member(raw, key, subject=subject),
        subject=subject,
    )


def optional_nullable_string_member(
    raw: Mapping[str, object],
    key: str,
    *,
    subject: str,
) -> str | None:
    """Normalize one platform-specific nullable string member."""

    if key not in raw:
        return None
    return nullable_string(raw[key], subject=subject)


def normalize_timestamp(value: object, *, subject: str) -> str:
    """Normalize one Jira timestamp to RFC 3339 UTC."""

    if not isinstance(value, str) or not value:
        raise ValueError(f"{subject} must be a timestamp string.")
    normalized = value.replace("Z", "+00:00")
    normalized = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", normalized)
    fraction_match = re.fullmatch(
        r"(.+[T ]\d{2}:\d{2}:\d{2})\.([0-9]+)([+-]\d{2}:\d{2})",
        normalized,
    )
    if fraction_match is None and re.search(r"[T ]\d{2}:\d{2}:\d{2}\.", normalized):
        raise ValueError(f"{subject} is not a valid timestamp.")
    fractional_seconds = ""
    if fraction_match is not None:
        normalized = fraction_match.group(1) + fraction_match.group(3)
        fractional_seconds = fraction_match.group(2).rstrip("0")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as error:
        raise ValueError(f"{subject} is not a valid timestamp.") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{subject} must include a timezone.")
    timestamp = format_source_utc(parsed.astimezone(timezone.utc))
    if fractional_seconds:
        return f"{timestamp[:-1]}.{fractional_seconds}Z"
    return timestamp


def normalize_nullable_timestamp(value: object, *, subject: str) -> str | None:
    """Normalize a nullable Jira timestamp."""

    if value is None:
        return None
    return normalize_timestamp(value, subject=subject)


def normalize_named_entity(value: object, *, subject: str) -> dict[str, object] | None:
    """Normalize a nullable Jira object carrying id and name."""

    if value is None:
        return None
    raw = require_object(value, subject=subject)
    return {
        "id": require_nullable_string_member(raw, "id", subject=f"{subject}.id"),
        "name": require_nullable_string_member(
            raw,
            "name",
            subject=f"{subject}.name",
        ),
    }


def normalize_person(value: object, *, subject: str) -> dict[str, object] | None:
    """Normalize a nullable Jira user without interpreting identity."""

    if value is None:
        return None
    raw = require_object(value, subject=subject)
    return {
        "account_id": optional_nullable_string_member(
            raw,
            "accountId",
            subject=f"{subject}.accountId",
        ),
        "name": optional_nullable_string_member(
            raw,
            "name",
            subject=f"{subject}.name",
        ),
        "display_name": require_nullable_string_member(
            raw,
            "displayName",
            subject=f"{subject}.displayName",
        ),
    }


def normalize_issue(
    raw_issue: dict[str, object],
    issue_key: str,
    *,
    collected_at: str,
) -> dict[str, object]:
    """Normalize one Jira issue while preserving its complete source object."""

    issue_id = require_string(
        require_member(raw_issue, "id", subject="issue.id"),
        subject="issue.id",
    )
    fields = require_object(
        require_member(raw_issue, "fields", subject="issue.fields"),
        subject="issue.fields",
    )
    return {
        "issue_id": issue_id,
        "summary": nullable_string(
            require_member(fields, "summary", subject="issue.summary"),
            subject="issue.summary",
        ),
        "status": normalize_named_entity(
            require_member(fields, "status", subject="issue.status"),
            subject="issue.status",
        ),
        "priority": normalize_named_entity(
            require_member(fields, "priority", subject="issue.priority"),
            subject="issue.priority",
        ),
        "assignee": normalize_person(
            require_member(fields, "assignee", subject="issue.assignee"),
            subject="issue.assignee",
        ),
        "reporter": normalize_person(
            require_member(fields, "reporter", subject="issue.reporter"),
            subject="issue.reporter",
        ),
        "created_at": normalize_nullable_timestamp(
            require_member(fields, "created", subject="issue.created"),
            subject="issue.created",
        ),
        "updated_at": normalize_nullable_timestamp(
            require_member(fields, "updated", subject="issue.updated"),
            subject="issue.updated",
        ),
        "fields": fields,
        "source": {
            "api": f"/rest/api/2/issue/{issue_key}",
            "collected_at": collected_at,
            "raw": raw_issue,
        },
    }


def normalize_history(
    raw_history: object,
    issue_key: str,
    *,
    source_api: str,
    collected_at: str,
) -> dict[str, object]:
    """Normalize one Jira changelog history and its change items."""

    raw = require_object(raw_history, subject="history")
    history_id = require_string(
        require_member(raw, "id", subject="history.id"),
        subject="history.id",
    )
    raw_items = require_member(raw, "items", subject="history.items")
    if not isinstance(raw_items, list):
        raise ValueError("history.items must be a list.")
    return {
        "history_id": history_id,
        "occurred_at": normalize_timestamp(
            require_member(raw, "created", subject="history.created"),
            subject="history.created",
        ),
        "author": normalize_person(
            require_member(raw, "author", subject="history.author"),
            subject="history.author",
        ),
        "items": [normalize_change_item(item) for item in raw_items],
        "source": {
            "api": source_api,
            "collected_at": collected_at,
            "raw": raw,
        },
    }


def normalize_change_item(value: object) -> dict[str, object]:
    """Normalize one Jira changelog item."""

    raw = require_object(value, subject="history item")
    field = require_string(
        require_member(raw, "field", subject="history item.field"),
        subject="history item.field",
    )
    return {
        "field": field,
        "field_id": optional_nullable_string_member(
            raw,
            "fieldId",
            subject="history item.fieldId",
        ),
        "from": _normalize_change_value(
            require_member(raw, "from", subject="history item.from"),
            require_member(raw, "fromString", subject="history item.fromString"),
        ),
        "to": _normalize_change_value(
            require_member(raw, "to", subject="history item.to"),
            require_member(raw, "toString", subject="history item.toString"),
        ),
    }


def _normalize_change_value(identifier: object, name: object) -> dict[str, object] | None:
    if identifier is None and name is None:
        return None
    return {
        "id": nullable_string(identifier, subject="history item value ID"),
        "name": nullable_string(name, subject="history item value name"),
    }


def normalize_comment(
    raw_comment: object,
    issue_key: str,
    *,
    collected_at: str,
) -> dict[str, object]:
    """Normalize one Jira comment and preserve its body unchanged."""

    raw = require_object(raw_comment, subject="comment")
    comment_id = require_string(
        require_member(raw, "id", subject="comment.id"),
        subject="comment.id",
    )
    return {
        "comment_id": comment_id,
        "created_at": normalize_nullable_timestamp(
            require_member(raw, "created", subject="comment.created"),
            subject="comment.created",
        ),
        "updated_at": normalize_nullable_timestamp(
            require_member(raw, "updated", subject="comment.updated"),
            subject="comment.updated",
        ),
        "author": normalize_person(
            require_member(raw, "author", subject="comment.author"),
            subject="comment.author",
        ),
        "body": require_member(raw, "body", subject="comment.body"),
        "source": {
            "api": f"/rest/api/2/issue/{issue_key}/comment",
            "collected_at": collected_at,
            "raw": raw,
        },
    }


def normalize_attachment(
    raw_attachment: object,
    *,
    source_api: str,
    collected_at: str,
) -> dict[str, object]:
    """Normalize Jira attachment metadata without requiring a binary download."""

    raw = require_object(raw_attachment, subject="attachment")
    attachment_id = require_string(
        require_member(raw, "id", subject="attachment.id"),
        subject="attachment.id",
    )
    raw_size = require_member(raw, "size", subject="attachment.size")
    size = (
        require_nonnegative_integer(raw_size, subject="attachment.size")
        if raw_size is not None
        else None
    )
    return {
        "attachment_id": attachment_id,
        "filename": nullable_string(
            require_member(raw, "filename", subject="attachment.filename"),
            subject="attachment.filename",
        ),
        "mime_type": nullable_string(
            require_member(raw, "mimeType", subject="attachment.mimeType"),
            subject="attachment.mimeType",
        ),
        "size_bytes": size,
        "created_at": normalize_nullable_timestamp(
            require_member(raw, "created", subject="attachment.created"),
            subject="attachment.created",
        ),
        "author": normalize_person(
            require_member(raw, "author", subject="attachment.author"),
            subject="attachment.author",
        ),
        "download": {
            "status": "not_requested",
            "path": None,
            "sha256": None,
            "collected_at": collected_at,
        },
        "source": {
            "api": source_api,
            "collected_at": collected_at,
            "raw": raw,
        },
    }