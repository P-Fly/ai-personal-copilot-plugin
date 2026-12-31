"""Jira REST endpoints and complete pagination for jira-base."""

from __future__ import annotations

import urllib.parse
from collections.abc import Callable

from errors import TransportError
from models import FailureRecord, HistoryCollection, SelectionSnapshot
from services.http_transport import HttpTransport
from time_utils import format_utc, utc_now


SEARCH_PATH = "/rest/api/2/search"


class JiraClient:
    """Expose application-neutral Jira read operations."""

    def __init__(
        self,
        transport: HttpTransport,
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self._transport = transport
        self._clock = clock or (lambda: format_utc(utc_now()))

    def search_all(self, jql: str, page_size: int) -> SelectionSnapshot:
        """Run complete JQL and reconcile every unique issue key."""

        unique_issues: dict[str, dict[str, object]] = {}
        failures: list[FailureRecord] = []
        reported_total: int | None = None
        start_at = 0

        while True:
            page_metadata_valid = True
            try:
                payload = self._transport.request_json(
                    "POST",
                    SEARCH_PATH,
                    body={
                        "jql": jql,
                        "startAt": start_at,
                        "maxResults": page_size,
                        "fields": ["id"],
                    },
                )
            except TransportError as error:
                failures.append(self._selection_failure("search_page", error))
                break

            raw_total = payload.get("total")
            if (
                not isinstance(raw_total, int)
                or isinstance(raw_total, bool)
                or raw_total < 0
            ):
                failures.append(
                    self._selection_problem(
                        "search_page",
                        "Jira search response did not provide a valid total.",
                    )
                )
                page_metadata_valid = False
            elif reported_total is None:
                reported_total = raw_total
            elif raw_total != reported_total:
                failures.append(
                    self._selection_problem(
                        "search_page",
                        "Jira search total changed between pages.",
                    )
                )

            raw_issues = payload.get("issues")
            if not isinstance(raw_issues, list):
                failures.append(
                    self._selection_problem(
                        "search_page",
                        "Jira search response field 'issues' was not a list.",
                    )
                )
                break

            response_start_at = payload.get("startAt")
            if "startAt" in payload and (
                not isinstance(response_start_at, int)
                or isinstance(response_start_at, bool)
                or response_start_at != start_at
            ):
                failures.append(
                    self._selection_problem(
                        "search_page",
                        "Jira search pagination did not match the requested offset.",
                    )
                )
                page_metadata_valid = False

            for raw_issue in raw_issues:
                if not isinstance(raw_issue, dict):
                    failures.append(
                        self._selection_problem(
                            "search_page",
                            "Jira search returned a non-object issue entry.",
                        )
                    )
                    continue
                issue_key = raw_issue.get("key")
                if not isinstance(issue_key, str) or not issue_key:
                    failures.append(
                        self._selection_problem(
                            "search_page",
                            "Jira search returned an issue without a usable key.",
                        )
                    )
                    continue
                if issue_key in unique_issues:
                    failures.append(
                        self._selection_problem(
                            "search_page",
                            "Jira search returned a duplicate issue key.",
                        )
                    )
                    continue
                unique_issues[issue_key] = raw_issue

            page_count = len(raw_issues)
            start_at += page_count
            if not page_metadata_valid:
                break
            if page_count == 0:
                break
            if reported_total is not None and start_at >= reported_total:
                break

        if reported_total is None:
            if not any("valid total" in failure.message for failure in failures):
                failures.append(
                    self._selection_problem(
                        "search_reconcile",
                        "Jira never supplied a usable search total.",
                    )
                )
        elif reported_total != len(unique_issues):
            failures.append(
                self._selection_problem(
                    "search_reconcile",
                    "Jira reported issue total did not match the fetched unique "
                    "issue count.",
                )
            )

        return SelectionSnapshot(
            issues=tuple(unique_issues.values()),
            reported_total=reported_total,
            failures=tuple(failures),
        )

    def get_issue(self, issue_key: str) -> dict[str, object]:
        """Retrieve one complete current issue object."""

        encoded_key = urllib.parse.quote(issue_key, safe="")
        return self._transport.request_json(
            "GET",
            f"/rest/api/2/issue/{encoded_key}",
            query={"fields": "*all", "expand": "names"},
        )

    def get_histories(self, issue_key: str, page_size: int) -> HistoryCollection:
        """Retrieve every readable changelog entry for one issue."""

        encoded_key = urllib.parse.quote(issue_key, safe="")
        changelog_path = f"/rest/api/2/issue/{encoded_key}/changelog"
        try:
            first_page = self._transport.request_json(
                "GET",
                changelog_path,
                query={"startAt": 0, "maxResults": page_size},
            )
        except TransportError as error:
            if error.http_status != 404:
                raise
            return self._get_expanded_histories(encoded_key)
        records = self._get_all_pages(
            changelog_path,
            item_field="values",
            page_size=page_size,
            first_page=first_page,
        )
        return HistoryCollection(tuple(records), changelog_path)

    def get_comments(self, issue_key: str, page_size: int) -> list[dict[str, object]]:
        """Retrieve every readable comment for one issue."""

        encoded_key = urllib.parse.quote(issue_key, safe="")
        return self._get_all_pages(
            f"/rest/api/2/issue/{encoded_key}/comment",
            item_field="comments",
            page_size=page_size,
        )

    def consume_attachment(self, url: str, consumer: Callable[..., object]) -> object:
        """Stream one trusted Jira attachment through the transport."""

        return self._transport.consume_stream(url, consumer)

    def _get_expanded_histories(self, encoded_key: str) -> HistoryCollection:
        """Read embedded Jira Server changelog data after endpoint absence."""

        source_api = (
            f"/rest/api/2/issue/{encoded_key}?fields=id&expand=changelog"
        )
        payload = self._transport.request_json(
            "GET",
            f"/rest/api/2/issue/{encoded_key}",
            query={"fields": "id", "expand": "changelog"},
        )
        changelog = payload.get("changelog")
        if not isinstance(changelog, dict):
            raise TransportError(
                "Jira issue response did not provide an expanded changelog.",
                retryable=False,
            )
        histories = changelog.get("histories")
        total = changelog.get("total")
        start_at = changelog.get("startAt")
        if not isinstance(histories, list) or any(
            not isinstance(history, dict) for history in histories
        ):
            raise TransportError(
                "Jira expanded changelog did not contain an object list.",
                retryable=False,
            )
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or total < 0
            or not isinstance(start_at, int)
            or isinstance(start_at, bool)
            or start_at != 0
        ):
            raise TransportError(
                "Jira expanded changelog did not provide valid paging metadata.",
                retryable=False,
            )
        if len(histories) != total:
            raise TransportError(
                "Jira expanded changelog count did not match its reported total.",
                retryable=False,
            )
        self._register_record_ids(
            histories,
            set(),
            subject="expanded changelog",
        )
        return HistoryCollection(tuple(histories), source_api)

    def _get_all_pages(
        self,
        path: str,
        *,
        item_field: str,
        page_size: int,
        first_page: dict[str, object] | None = None,
    ) -> list[dict[str, object]]:
        """Retrieve all objects from one standard Jira paginated endpoint."""

        records: list[dict[str, object]] = []
        record_ids: set[str] = set()
        start_at = 0
        reported_total: int | None = None
        while True:
            if first_page is not None:
                payload = first_page
                first_page = None
            else:
                payload = self._transport.request_json(
                    "GET",
                    path,
                    query={"startAt": start_at, "maxResults": page_size},
                )
            raw_records = payload.get(item_field)
            if not isinstance(raw_records, list):
                raise TransportError(
                    f"Jira response field {item_field!r} was not a list.",
                    retryable=False,
                )
            if any(not isinstance(record, dict) for record in raw_records):
                raise TransportError(
                    f"Jira response field {item_field!r} contained a non-object.",
                    retryable=False,
                )
            response_start_at = payload.get("startAt")
            if "startAt" in payload and (
                not isinstance(response_start_at, int)
                or isinstance(response_start_at, bool)
                or response_start_at != start_at
            ):
                raise TransportError(
                    "Jira pagination did not match the requested offset.",
                    retryable=False,
                )
            self._register_record_ids(
                raw_records,
                record_ids,
                subject="pagination",
            )
            records.extend(raw_records)

            raw_total = payload.get("total")
            if (
                not isinstance(raw_total, int)
                or isinstance(raw_total, bool)
                or raw_total < 0
            ):
                raise TransportError(
                    "Jira paginated response did not provide a valid total.",
                    retryable=False,
                )
            if reported_total is None:
                reported_total = raw_total
            elif raw_total != reported_total:
                raise TransportError(
                    "Jira paginated total changed between pages.",
                    retryable=False,
                )

            page_count = len(raw_records)
            next_start_at = start_at + page_count
            if next_start_at > reported_total:
                raise TransportError(
                    "Jira pagination exceeded the reported total.",
                    retryable=False,
                )
            start_at = next_start_at
            if start_at >= reported_total:
                break
            if page_count == 0:
                raise TransportError(
                    "Jira pagination ended before the reported total.",
                    retryable=False,
                )
        return records

    @staticmethod
    def _register_record_ids(
        records: list[dict[str, object]],
        record_ids: set[str],
        *,
        subject: str,
    ) -> None:
        """Reject duplicate non-empty record IDs in one collection."""

        for record in records:
            record_id = record.get("id")
            if not isinstance(record_id, str) or not record_id:
                raise TransportError(
                    f"Jira {subject} returned a record without a usable ID.",
                    retryable=False,
                )
            if record_id in record_ids:
                raise TransportError(
                    f"Jira {subject} returned a duplicate record ID.",
                    retryable=False,
                )
            record_ids.add(record_id)

    def _selection_failure(
        self,
        operation: str,
        error: TransportError,
    ) -> FailureRecord:
        """Convert a transport failure to a public selection failure."""

        return FailureRecord(
            scope="selection",
            operation=operation,
            message=str(error),
            occurred_at=self._clock(),
            http_status=error.http_status,
            exception_type=type(error).__name__,
        )

    def _selection_problem(self, operation: str, message: str) -> FailureRecord:
        """Build a public selection-consistency failure."""

        return FailureRecord(
            scope="selection",
            operation=operation,
            message=message,
            occurred_at=self._clock(),
        )