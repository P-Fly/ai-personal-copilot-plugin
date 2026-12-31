"""Aggregate Jira facts for one issue without interpreting their meaning."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from errors import DatasetError, TransportError
from models import (
    CollectionSettings,
    FailureRecord,
    IssueCollectionResult,
)
from normalizers import (
    normalize_attachment,
    normalize_comment,
    normalize_history,
    normalize_issue,
    require_object,
    require_string,
)
from paths import require_safe_identifier
from services.attachment_downloader import AttachmentBudget, AttachmentDownloader
from services.jira_client import JiraClient
from time_utils import format_utc, utc_now


class IssueCollector:
    """Collect one aggregate issue bundle and explicit scoped failures."""

    def __init__(
        self,
        client: JiraClient,
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._client = client
        self._clock = clock or (lambda: format_utc(utc_now()))

    def collect(
        self,
        issue_key: str,
        dataset_id: str,
        settings: CollectionSettings,
        candidate_root: Path,
        budget: AttachmentBudget,
    ) -> IssueCollectionResult:
        """Collect current issue, changelog, comments, and attachments."""

        try:
            issue = self._client.get_issue(issue_key)
        except TransportError as error:
            status = "not_found" if error.http_status == 404 else "failed"
            failure = self._failure("issue", "get_issue", error)
            return IssueCollectionResult(issue_key, status, None, (failure,))
        issue_collected_at = self._clock()

        failures: list[FailureRecord] = []
        try:
            actual_key, fields, normalized_issue = self._validate_issue(
                issue,
                expected_key=issue_key,
                collected_at=issue_collected_at,
            )
        except (DatasetError, ValueError) as error:
            failure = self._problem("issue", "normalize_issue", str(error))
            return IssueCollectionResult(issue_key, "failed", None, (failure,))

        histories = self._collect_histories(
            actual_key,
            settings.page_size,
            failures,
        )
        comments = self._collect_endpoint(
            "comment",
            "get_comments",
            lambda: self._client.get_comments(actual_key, settings.page_size),
            lambda record, collected_at: normalize_comment(
                record,
                actual_key,
                collected_at=collected_at,
            ),
            failures,
        )
        attachments = self._collect_attachments(
            actual_key,
            fields,
            settings,
            candidate_root,
            budget,
            failures,
            metadata_collected_at=issue_collected_at,
        )

        collected_at = self._clock()
        bundle_failures = [failure.to_dict() for failure in failures]
        bundle: dict[str, object] = {
            "schema_version": "1.0",
            "dataset_id": dataset_id,
            "issue_key": actual_key,
            "collected_at": collected_at,
            "issue": normalized_issue,
            "histories": histories,
            "comments": comments,
            "attachments": attachments,
            "failures": bundle_failures,
        }
        status = "success" if not failures else "partial"
        return IssueCollectionResult(
            actual_key,
            status,
            bundle,
            tuple(failures),
        )

    @staticmethod
    def _validate_issue(
        issue: dict[str, object],
        *,
        expected_key: str,
        collected_at: str,
    ) -> tuple[str, dict[str, object], dict[str, object]]:
        """Validate only structural fields needed to build the public bundle."""

        actual_key = require_string(issue.get("key"), subject="issue.key")
        require_safe_identifier(actual_key, subject="issue key")
        if actual_key != expected_key:
            raise ValueError("Jira returned an unexpected issue key.")
        fields = require_object(issue.get("fields"), subject="issue.fields")
        required_fields = {
            "summary",
            "status",
            "priority",
            "assignee",
            "reporter",
            "created",
            "updated",
            "attachment",
        }
        missing_fields = sorted(required_fields - set(fields))
        if missing_fields:
            raise ValueError(
                "issue.fields is missing required field(s): "
                + ", ".join(missing_fields)
            )
        return actual_key, fields, normalize_issue(
            issue,
            actual_key,
            collected_at=collected_at,
        )

    def _collect_histories(
        self,
        issue_key: str,
        page_size: int,
        failures: list[FailureRecord],
    ) -> list[dict[str, object]]:
        """Collect histories while preserving the endpoint that supplied them."""

        try:
            collection = self._client.get_histories(issue_key, page_size)
        except TransportError as error:
            failures.append(self._failure("history", "get_histories", error))
            return []
        collected_at = self._clock()
        return self._normalize_endpoint_records(
            collection.records,
            "history",
            lambda record: normalize_history(
                record,
                issue_key,
                source_api=collection.source_api,
                collected_at=collected_at,
            ),
            failures,
        )

    def _collect_endpoint(
        self,
        scope: str,
        operation: str,
        callback: Callable[[], list[dict[str, object]]],
        normalizer: Callable[[object, str], dict[str, object]],
        failures: list[FailureRecord],
    ) -> list[dict[str, object]]:
        """Collect one independently paginated endpoint."""

        try:
            raw_records = callback()
        except TransportError as error:
            failures.append(self._failure(scope, operation, error))
            return []
        collected_at = self._clock()
        return self._normalize_endpoint_records(
            raw_records,
            scope,
            lambda record: normalizer(record, collected_at),
            failures,
        )

    def _normalize_endpoint_records(
        self,
        raw_records: tuple[dict[str, object], ...] | list[dict[str, object]],
        scope: str,
        normalizer: Callable[[object], dict[str, object]],
        failures: list[FailureRecord],
    ) -> list[dict[str, object]]:
        """Normalize endpoint records and retain each malformed item as a failure."""

        records: list[dict[str, object]] = []
        for raw_record in raw_records:
            try:
                records.append(normalizer(raw_record))
            except ValueError as error:
                failures.append(
                    self._problem(
                        scope,
                        f"normalize_{scope}",
                        f"Unable to normalize {scope} record: {error}",
                    )
                )
        return records

    def _collect_attachments(
        self,
        issue_key: str,
        fields: dict[str, object],
        settings: CollectionSettings,
        candidate_root: Path,
        budget: AttachmentBudget,
        failures: list[FailureRecord],
        *,
        metadata_collected_at: str,
    ) -> list[dict[str, object]]:
        """Preserve valid attachment metadata and optional binaries."""

        raw_attachments = fields.get("attachment")
        if not isinstance(raw_attachments, list):
            failures.append(
                self._problem(
                    "attachment_metadata",
                    "normalize_attachments",
                    "issue.fields.attachment was not a list.",
                )
            )
            return []

        downloader = AttachmentDownloader(
            self._client,
            candidate_root,
            max_attachment_bytes=settings.max_attachment_bytes,
            budget=budget,
            clock=self._clock,
        )
        records: list[dict[str, object]] = []
        attachment_ids: set[str] = set()
        for raw_attachment in raw_attachments:
            try:
                metadata = self._validate_attachment(
                    raw_attachment,
                    issue_key=issue_key,
                    collected_at=metadata_collected_at,
                )
                attachment_id = str(metadata["id"])
                if attachment_id in attachment_ids:
                    raise ValueError("duplicate attachment ID.")
                attachment_ids.add(attachment_id)
            except (DatasetError, ValueError) as error:
                failures.append(
                    self._problem(
                        "attachment_metadata",
                        "normalize_attachment",
                        f"Unable to normalize attachment record: {error}",
                    )
                )
                continue
            record, failure = downloader.collect(
                issue_key,
                metadata,
                download=settings.download_attachments,
                metadata_collected_at=metadata_collected_at,
            )
            records.append(record)
            if failure is not None:
                failures.append(
                    self._problem(
                        failure.scope,
                        "download_attachment",
                        failure.message,
                    )
                )
        return records

    @staticmethod
    def _validate_attachment(
        value: object,
        *,
        issue_key: str,
        collected_at: str,
    ) -> dict[str, object]:
        """Validate attachment metadata required by the public schema."""

        metadata = require_object(value, subject="attachment")
        normalized = normalize_attachment(
            metadata,
            source_api=f"/rest/api/2/issue/{issue_key}",
            collected_at=collected_at,
        )
        attachment_id = str(normalized["attachment_id"])
        require_safe_identifier(attachment_id, subject="attachment ID")
        return metadata

    def _failure(
        self,
        scope: str,
        operation: str,
        error: TransportError,
    ) -> FailureRecord:
        return FailureRecord(
            scope=scope,
            operation=operation,
            message=str(error),
            occurred_at=self._clock(),
            http_status=error.http_status,
            exception_type=type(error).__name__,
        )

    def _problem(self, scope: str, operation: str, message: str) -> FailureRecord:
        return FailureRecord(
            scope=scope,
            operation=operation,
            message=message,
            occurred_at=self._clock(),
        )