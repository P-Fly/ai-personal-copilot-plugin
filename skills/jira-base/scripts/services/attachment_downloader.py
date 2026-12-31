"""Bounded streaming and metadata records for Jira attachments."""

from __future__ import annotations

import hashlib
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Mapping

from errors import DatasetError, TransportError
from normalizers import normalize_attachment
from paths import attachment_relative_path, resolve_within
from services.jira_client import JiraClient


CHUNK_SIZE = 64 * 1024


@dataclass
class AttachmentBudget:
    """Track the bytes committed to one candidate dataset."""

    maximum: int
    used: int = 0

    @property
    def remaining(self) -> int:
        """Return the remaining total attachment allowance."""

        return max(self.maximum - self.used, 0)


@dataclass(frozen=True)
class AttachmentFailure:
    """Describe one attachment failure and its public scope."""

    scope: str
    message: str


class AttachmentDownloader:
    """Create public metadata records and optionally download binaries."""

    def __init__(
        self,
        client: JiraClient,
        candidate_root: Path,
        *,
        max_attachment_bytes: int,
        budget: AttachmentBudget,
        clock: Callable[[], str],
    ) -> None:
        self._client = client
        self._candidate_root = candidate_root
        self._max_attachment_bytes = max_attachment_bytes
        self._budget = budget
        self._clock = clock

    def collect(
        self,
        issue_key: str,
        metadata: dict[str, object],
        *,
        download: bool,
        metadata_collected_at: str,
    ) -> tuple[dict[str, object], AttachmentFailure | None]:
        """Return one schema-compatible attachment record and failure text."""

        record = normalize_attachment(
            metadata,
            source_api=f"/rest/api/2/issue/{issue_key}",
            collected_at=metadata_collected_at,
        )
        attachment_id = str(record["attachment_id"])
        if not download:
            return record, None
        size = record["size_bytes"]
        content_url = metadata.get("content")
        if not isinstance(size, int):
            return self._failed_record(record, "Attachment metadata has no usable size.")
        if not isinstance(content_url, str) or not content_url:
            return self._failed_record(record, "Attachment metadata has no content URL.")
        if size > self._max_attachment_bytes:
            return self._failed_record(
                record,
                "Attachment exceeds the per-file size limit.",
            )
        if size > self._budget.remaining:
            return self._failed_record(
                record,
                "Attachment exceeds the remaining total size limit.",
            )

        relative_path = attachment_relative_path(issue_key, attachment_id)
        final_path = resolve_within(self._candidate_root, relative_path)
        temporary_path = final_path.with_name(f".{final_path.name}.{uuid.uuid4().hex}.part")
        try:
            final_path.parent.mkdir(parents=True, exist_ok=True)
            byte_count, digest = self._client.consume_attachment(
                content_url,
                lambda stream, headers: self._write_stream(
                    stream,
                    headers,
                    temporary_path,
                    declared_size=size,
                ),
            )
            if byte_count != size:
                raise TransportError(
                    "Attachment content length differs from its metadata.",
                    retryable=False,
                )
            os.replace(temporary_path, final_path)
            self._budget.used += byte_count
        except (OSError, TransportError) as error:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as cleanup_error:
                raise DatasetError(
                    "Unable to remove partial attachment."
                ) from cleanup_error
            scope = "local_write" if isinstance(error, OSError) else "attachment_download"
            message = (
                "Unable to write attachment data."
                if isinstance(error, OSError)
                else str(error)
            )
            return self._failed_record(
                record,
                AttachmentFailure(scope, message),
            )

        record["download"] = {
            "status": "downloaded",
            "path": relative_path.as_posix(),
            "sha256": digest,
            "collected_at": self._clock(),
        }
        return record, None

    def _write_stream(
        self,
        stream: BinaryIO,
        headers: Mapping[str, str],
        path: Path,
        *,
        declared_size: int,
    ) -> tuple[int, str]:
        """Write one bounded stream and return its byte count and SHA-256."""

        content_length = self._content_length(headers)
        maximum = min(self._max_attachment_bytes, self._budget.remaining)
        if content_length is not None and content_length > maximum:
            raise TransportError(
                "Attachment response exceeds the configured size limits.",
                retryable=False,
            )
        if content_length is not None and content_length != declared_size:
            raise TransportError(
                "Attachment response length differs from its metadata.",
                retryable=False,
            )

        digest = hashlib.sha256()
        byte_count = 0
        path.unlink(missing_ok=True)
        with path.open("xb") as destination:
            while True:
                chunk = stream.read(CHUNK_SIZE)
                if not chunk:
                    break
                byte_count += len(chunk)
                if byte_count > maximum:
                    raise TransportError(
                        "Attachment stream exceeds limit.",
                        retryable=False,
                    )
                destination.write(chunk)
                digest.update(chunk)
        return byte_count, digest.hexdigest()

    @staticmethod
    def _content_length(headers: Mapping[str, str]) -> int | None:
        for key, value in headers.items():
            if key.lower() != "content-length":
                continue
            try:
                length = int(value)
            except ValueError as error:
                raise TransportError(
                    "Attachment response has an invalid Content-Length.",
                    retryable=False,
                ) from error
            if length < 0:
                raise TransportError(
                    "Attachment response has a negative Content-Length.",
                    retryable=False,
                )
            return length
        return None

    def _failed_record(
        self,
        record: dict[str, object],
        failure: str | AttachmentFailure,
    ) -> tuple[dict[str, object], AttachmentFailure]:
        record["download"] = {
            "status": "failed",
            "path": None,
            "sha256": None,
            "collected_at": self._clock(),
        }
        if isinstance(failure, AttachmentFailure):
            return record, failure
        return record, AttachmentFailure("attachment_download", failure)