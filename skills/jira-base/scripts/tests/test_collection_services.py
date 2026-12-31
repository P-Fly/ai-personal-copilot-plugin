"""Tests for issue aggregation, attachment limits, and atomic publication."""

from __future__ import annotations

import io
import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS_ROOT.parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from errors import DatasetError, SchemaError, TransportError  # noqa: E402
from models import CollectionSettings, HistoryCollection  # noqa: E402
from paths import resolve_within  # noqa: E402
from schema_validation import SchemaValidator  # noqa: E402
from services.attachment_downloader import AttachmentBudget  # noqa: E402
from services.dataset_workspace import DatasetWorkspace  # noqa: E402
from services.issue_collector import IssueCollector  # noqa: E402


class FakeJiraClient:
    """Provide deterministic issue facts and attachment streams."""

    def __init__(
        self,
        content: bytes = b"data",
        *,
        history_source_api: str | None = None,
    ) -> None:
        self.content = content
        self.history_source_api = history_source_api

    def get_issue(self, issue_key: str) -> dict[str, object]:
        return {
            "id": "10001",
            "key": issue_key,
            "names": {"customfield_10000": "Participants"},
            "fields": {
                "summary": "Raw summary",
                "customfield_10000": ["User(user)"],
                "status": None,
                "priority": None,
                "assignee": None,
                "reporter": None,
                "created": None,
                "updated": None,
                "attachment": [
                    {
                        "id": "20001",
                        "filename": "../../evidence.bin",
                        "size": len(self.content),
                        "mimeType": "application/octet-stream",
                        "author": {
                            "accountId": None,
                            "name": None,
                            "displayName": "User",
                        },
                        "created": "2026-08-27T00:00:00.000+0000",
                        "content": "https://jira.example.test/secure/attachment/20001",
                    }
                ],
            },
        }

    def get_histories(self, issue_key: str, page_size: int) -> HistoryCollection:
        records = (
            {
                "id": "30001",
                "created": "2026-08-27T00:00:00.000+0000",
                "author": None,
                "items": [
                    {
                        "field": "status",
                        "fieldId": "status",
                        "from": "1",
                        "fromString": "Open",
                        "to": "2",
                        "toString": "Done",
                    }
                ],
            },
        )
        source_api = self.history_source_api or (
            f"/rest/api/2/issue/{issue_key}/changelog"
        )
        return HistoryCollection(records, source_api)

    def get_comments(self, issue_key: str, page_size: int) -> list[dict[str, object]]:
        return [
            {
                "id": "40001",
                "created": "2026-08-27T00:00:00.000+0000",
                "updated": None,
                "author": None,
                "body": "Raw comment",
            }
        ]

    def consume_attachment(self, url: str, consumer: object) -> object:
        return consumer(  # type: ignore[operator]
            io.BytesIO(self.content),
            {"Content-Length": str(len(self.content))},
        )


def settings(
    *,
    download: bool = True,
    per_file: int = 100,
    total: int = 1000,
) -> CollectionSettings:
    return CollectionSettings(download, 50, per_file, total)


class CollectionServiceTests(unittest.TestCase):
    """Verify collection facts, safety limits, and atomic replacement."""

    def test_collects_bundle_and_uses_attachment_id_as_path(self) -> None:
        """A hostile filename must never influence the binary path."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                FakeJiraClient(),  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "success")
            assert result.bundle is not None
            SchemaValidator(SKILL_ROOT / "schemas").validate_issue_bundle(result.bundle)
            issue = result.bundle["issue"]
            assert isinstance(issue, dict)
            fields = issue["fields"]
            assert isinstance(fields, dict)
            self.assertEqual(fields["customfield_10000"], ["User(user)"])
            source = issue["source"]
            assert isinstance(source, dict)
            raw = source["raw"]
            assert isinstance(raw, dict)
            self.assertEqual(raw["names"], {"customfield_10000": "Participants"})
            self.assertEqual(raw["fields"], fields)
            attachment = result.bundle["attachments"][0]  # type: ignore[index]
            self.assertEqual(
                attachment["download"]["path"],  # type: ignore[index]
                "attachments/ABC-1/20001",
            )
            self.assertEqual(
                attachment["download"]["sha256"],  # type: ignore[index]
                hashlib.sha256(b"data").hexdigest(),
            )
            self.assertEqual(
                attachment["source"]["api"],  # type: ignore[index]
                "/rest/api/2/issue/ABC-1",
            )
            self.assertTrue((root / "attachments/ABC-1/20001").is_file())

    def test_collects_actual_history_source_api(self) -> None:
        """A fallback changelog must retain its actual expanded issue endpoint."""

        source_api = "/rest/api/2/issue/ABC-1?fields=id&expand=changelog"
        with tempfile.TemporaryDirectory() as temp_dir:
            result = IssueCollector(
                FakeJiraClient(history_source_api=source_api),  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(download=False),
                Path(temp_dir),
                AttachmentBudget(1000),
            )

        self.assertEqual(result.status, "success")
        assert result.bundle is not None
        history = result.bundle["histories"][0]  # type: ignore[index]
        self.assertEqual(history["source"]["api"], source_api)  # type: ignore[index]

    def test_collects_history_when_platform_omits_field_id(self) -> None:
        """A platform-optional field ID must not discard its history."""

        client = FakeJiraClient()
        original_get_histories = client.get_histories

        def get_histories(issue_key: str, page_size: int) -> HistoryCollection:
            collection = original_get_histories(issue_key, page_size)
            records = [dict(collection.records[0])]
            records[0]["items"] = [
                {
                    "field": "status",
                    "from": "1",
                    "fromString": "Open",
                    "to": "2",
                    "toString": "Done",
                }
            ]
            return HistoryCollection(tuple(records), collection.source_api)

        client.get_histories = get_histories  # type: ignore[method-assign]
        result = IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:00Z",
        ).collect(
            "ABC-1",
            "20260827T000000Z-abcd",
            settings(download=False),
            Path("/tmp/unused"),
            AttachmentBudget(1000),
        )

        self.assertEqual(result.status, "success")
        assert result.bundle is not None
        item = result.bundle["histories"][0]["items"][0]  # type: ignore[index]
        self.assertIsNone(item["field_id"])

    def test_attachment_over_limit_marks_issue_partial_without_file(self) -> None:
        """A rejected binary should preserve metadata and record the failure."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                FakeJiraClient(b"12345"),  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(per_file=4),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "partial")
            assert result.bundle is not None
            attachment = result.bundle["attachments"][0]  # type: ignore[index]
            self.assertEqual(attachment["download"]["status"], "failed")  # type: ignore[index]
            self.assertFalse((root / "attachments/ABC-1/20001").exists())

    def test_attachment_metadata_is_kept_when_download_not_requested(self) -> None:
        """Default collection should preserve metadata without a binary file."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                FakeJiraClient(),  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(download=False),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "success")
            assert result.bundle is not None
            attachment = result.bundle["attachments"][0]  # type: ignore[index]
            self.assertEqual(attachment["attachment_id"], "20001")
            self.assertEqual(
                attachment["download"]["status"],  # type: ignore[index]
                "not_requested",
            )
            self.assertIsNone(attachment["download"]["sha256"])  # type: ignore[index]
            self.assertFalse((root / "attachments").exists())

    def test_total_attachment_budget_marks_later_binary_failed(self) -> None:
        """The candidate-wide total limit should apply across attachment files."""

        client = FakeJiraClient(b"data")
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            fields = issue["fields"]
            assert isinstance(fields, dict)
            first = fields["attachment"][0]  # type: ignore[index]
            second = dict(first)
            second["id"] = "20002"
            second["filename"] = "evidence.bin"
            fields["attachment"] = [first, second]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(total=6),
                root,
                AttachmentBudget(6),
            )

            self.assertEqual(result.status, "partial")
            assert result.bundle is not None
            attachments = result.bundle["attachments"]
            self.assertEqual(
                attachments[0]["download"]["status"],  # type: ignore[index]
                "downloaded",
            )
            self.assertEqual(
                attachments[1]["download"]["status"],  # type: ignore[index]
                "failed",
            )
            self.assertTrue((root / "attachments/ABC-1/20001").is_file())
            self.assertFalse((root / "attachments/ABC-1/20002").exists())

    def test_stream_larger_than_metadata_is_removed_and_recorded(self) -> None:
        """A stream that exceeds its declared safe size must leave no partial file."""

        client = FakeJiraClient(b"12345")
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            fields = issue["fields"]
            assert isinstance(fields, dict)
            fields["attachment"][0]["size"] = 4  # type: ignore[index]
            return issue

        def consume_attachment(url: str, consumer: object) -> object:
            return consumer(io.BytesIO(b"12345"), {})  # type: ignore[operator]

        client.get_issue = get_issue  # type: ignore[method-assign]
        client.consume_attachment = consume_attachment  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(per_file=4),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "partial")
            self.assertTrue(
                any("stream exceeds limit" in failure.message for failure in result.failures)
            )
            self.assertFalse((root / "attachments/ABC-1/20001").exists())
            self.assertEqual(list((root / "attachments/ABC-1").glob("*.part")), [])

    def test_attachment_stream_retry_replaces_partial_file(self) -> None:
        """A retried stream should start from an empty temporary file."""

        class InterruptedStream:
            def read(self, _: int = -1) -> bytes:
                raise ConnectionError("interrupted")

        client = FakeJiraClient(b"data")

        def consume_attachment(url: str, consumer: object) -> object:
            try:
                consumer(InterruptedStream(), {"Content-Length": "4"})  # type: ignore[operator]
            except ConnectionError:
                return consumer(  # type: ignore[operator]
                    io.BytesIO(b"data"),
                    {"Content-Length": "4"},
                )
            raise AssertionError("Interrupted stream did not fail.")

        client.consume_attachment = consume_attachment  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "success")
            self.assertEqual(
                (root / "attachments/ABC-1/20001").read_bytes(),
                b"data",
            )
            self.assertEqual(list((root / "attachments/ABC-1").glob("*.part")), [])

    def test_duplicate_filenames_use_distinct_attachment_id_paths(self) -> None:
        """Duplicate Jira filenames must not overwrite one another."""

        client = FakeJiraClient(b"data")
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            fields = issue["fields"]
            assert isinstance(fields, dict)
            first = dict(fields["attachment"][0])  # type: ignore[index]
            first["filename"] = "same.bin"
            second = dict(first)
            second["id"] = "20002"
            fields["attachment"] = [first, second]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(),
                root,
                AttachmentBudget(1000),
            )

            self.assertEqual(result.status, "success")
            self.assertTrue((root / "attachments/ABC-1/20001").is_file())
            self.assertTrue((root / "attachments/ABC-1/20002").is_file())

    def test_duplicate_attachment_id_is_scoped_and_not_downloaded_twice(self) -> None:
        """Duplicate IDs must not overwrite a binary or consume budget twice."""

        client = FakeJiraClient(b"data")
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            fields = issue["fields"]
            assert isinstance(fields, dict)
            first = dict(fields["attachment"][0])  # type: ignore[index]
            fields["attachment"] = [first, dict(first)]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        budget = AttachmentBudget(1000)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(),
                root,
                budget,
            )

            assert result.bundle is not None
            self.assertEqual(result.status, "partial")
            self.assertEqual(len(result.bundle["attachments"]), 1)  # type: ignore[arg-type]
            self.assertEqual(budget.used, 4)
            self.assertIn("duplicate attachment ID", result.failures[0].message)

    def test_malformed_attachment_id_is_scoped_to_metadata(self) -> None:
        """An unsafe ID must not abort collection of the whole dataset."""

        client = FakeJiraClient()
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            issue["fields"]["attachment"][0]["id"] = "../secret"  # type: ignore[index]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(),
                Path(temp_dir),
                AttachmentBudget(1000),
            )

        assert result.bundle is not None
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.bundle["attachments"], [])
        self.assertEqual(result.failures[0].scope, "attachment_metadata")
        self.assertNotIn("secret", result.failures[0].message)

    def test_issue_404_has_no_bundle_and_not_found_status(self) -> None:
        """An unreadable issue must not be represented as an empty issue."""

        client = FakeJiraClient()

        def not_found(_: str) -> dict[str, object]:
            raise TransportError("HTTP 404", http_status=404)

        client.get_issue = not_found  # type: ignore[method-assign]
        result = IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:00Z",
        ).collect(
            "ABC-404",
            "20260827T000000Z-abcd",
            settings(download=False),
            Path("/tmp/unused"),
            AttachmentBudget(1000),
        )

        self.assertEqual(result.status, "not_found")
        self.assertIsNone(result.bundle)

    def test_missing_stable_issue_field_fails_normalization(self) -> None:
        """An omitted field must not be represented as a known null value."""

        client = FakeJiraClient()
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            del issue["fields"]["status"]  # type: ignore[index]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        result = IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:00Z",
        ).collect(
            "ABC-1",
            "20260827T000000Z-abcd",
            settings(download=False),
            Path("/tmp/unused"),
            AttachmentBudget(1000),
        )

        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.bundle)
        self.assertIn("missing required field(s): status", result.failures[0].message)

    def test_wrong_issue_field_types_are_not_normalized_to_null(self) -> None:
        """Malformed facts must not be represented as known missing values."""

        mutations = (
            ("summary", 123),
            ("status", {"id": "1", "name": 456}),
            ("status", {"id": "1"}),
            ("status", {"id": 1, "name": "Open"}),
            ("created", "secret"),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                client = FakeJiraClient()
                original_get_issue = client.get_issue

                def get_issue(issue_key: str) -> dict[str, object]:
                    issue = original_get_issue(issue_key)
                    issue["fields"][field] = value  # type: ignore[index]
                    return issue

                client.get_issue = get_issue  # type: ignore[method-assign]
                result = IssueCollector(
                    client,  # type: ignore[arg-type]
                    clock=lambda: "2026-08-27T00:00:00Z",
                ).collect(
                    "ABC-1",
                    "20260827T000000Z-abcd",
                    settings(download=False),
                    Path("/tmp/unused"),
                    AttachmentBudget(1000),
                )

                self.assertEqual(result.status, "failed")
                self.assertIsNone(result.bundle)
                self.assertIn(field, result.failures[0].message)
                if isinstance(value, str):
                    self.assertNotIn(value, result.failures[0].message)

    def test_platform_specific_user_identity_fields_may_be_absent(self) -> None:
        """Cloud and Server user objects expose different identity fields."""

        users = (
            {
                "accountId": "cloud-account",
                "displayName": "Cloud User",
            },
            {
                "name": "server-user",
                "displayName": "Server User",
            },
        )
        for user in users:
            with self.subTest(user=user):
                client = FakeJiraClient()
                original_get_issue = client.get_issue

                def get_issue(issue_key: str) -> dict[str, object]:
                    issue = original_get_issue(issue_key)
                    issue["fields"]["assignee"] = user  # type: ignore[index]
                    return issue

                client.get_issue = get_issue  # type: ignore[method-assign]
                result = IssueCollector(
                    client,  # type: ignore[arg-type]
                    clock=lambda: "2026-08-27T00:00:00Z",
                ).collect(
                    "ABC-1",
                    "20260827T000000Z-abcd",
                    settings(download=False),
                    Path("/tmp/unused"),
                    AttachmentBudget(1000),
                )

                self.assertEqual(result.status, "success")
                assert result.bundle is not None
                assignee = result.bundle["issue"]["assignee"]  # type: ignore[index]
                self.assertEqual(assignee["account_id"], user.get("accountId"))
                self.assertEqual(assignee["name"], user.get("name"))

    def test_numeric_history_value_id_is_not_stringified(self) -> None:
        """Malformed history identifiers must remain explicit failures."""

        client = FakeJiraClient()
        original_get_histories = client.get_histories

        def get_histories(issue_key: str, page_size: int) -> HistoryCollection:
            collection = original_get_histories(issue_key, page_size)
            records = [dict(collection.records[0])]
            records[0]["items"] = [
                {
                    "field": "status",
                    "fieldId": "status",
                    "from": 1,
                    "fromString": "Open",
                    "to": "2",
                    "toString": "Done",
                }
            ]
            return HistoryCollection(tuple(records), collection.source_api)

        client.get_histories = get_histories  # type: ignore[method-assign]
        result = IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:00Z",
        ).collect(
            "ABC-1",
            "20260827T000000Z-abcd",
            settings(download=False),
            Path("/tmp/unused"),
            AttachmentBudget(1000),
        )

        assert result.bundle is not None
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.bundle["histories"], [])
        self.assertEqual(result.failures[0].scope, "history")

    def test_missing_nested_source_facts_are_not_normalized_to_null(self) -> None:
        """Missing source members must become scoped collection failures."""

        cases = ("comment", "attachment_metadata", "history")
        for scope in cases:
            with self.subTest(scope=scope):
                client = FakeJiraClient()
                if scope == "comment":
                    original_get_comments = client.get_comments

                    def get_comments(
                        issue_key: str,
                        page_size: int,
                    ) -> list[dict[str, object]]:
                        records = original_get_comments(issue_key, page_size)
                        del records[0]["body"]
                        return records

                    client.get_comments = get_comments  # type: ignore[method-assign]
                elif scope == "attachment_metadata":
                    original_get_issue = client.get_issue

                    def get_issue(issue_key: str) -> dict[str, object]:
                        issue = original_get_issue(issue_key)
                        del issue["fields"]["attachment"][0]["filename"]  # type: ignore[index]
                        return issue

                    client.get_issue = get_issue  # type: ignore[method-assign]
                else:
                    original_get_histories = client.get_histories

                    def get_histories(
                        issue_key: str,
                        page_size: int,
                    ) -> HistoryCollection:
                        collection = original_get_histories(issue_key, page_size)
                        records = [dict(collection.records[0])]
                        del records[0]["author"]
                        return HistoryCollection(tuple(records), collection.source_api)

                    client.get_histories = get_histories  # type: ignore[method-assign]

                result = IssueCollector(
                    client,  # type: ignore[arg-type]
                    clock=lambda: "2026-08-27T00:00:00Z",
                ).collect(
                    "ABC-1",
                    "20260827T000000Z-abcd",
                    settings(download=False),
                    Path("/tmp/unused"),
                    AttachmentBudget(1000),
                )

                assert result.bundle is not None
                self.assertEqual(result.status, "partial")
                self.assertEqual(result.failures[0].scope, scope)
                self.assertIn("is missing", result.failures[0].message)

    def test_source_timestamp_preserves_fractional_seconds(self) -> None:
        """Jira source timestamps must not lose subsecond precision."""

        client = FakeJiraClient()
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            issue["fields"]["created"] = "2026-08-27T00:00:00.123400+0000"  # type: ignore[index]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        result = IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:01Z",
        ).collect(
            "ABC-1",
            "20260827T000000Z-abcd",
            settings(download=False),
            Path("/tmp/unused"),
            AttachmentBudget(1000),
        )

        assert result.bundle is not None
        issue = result.bundle["issue"]
        self.assertEqual(issue["created_at"], "2026-08-27T00:00:00.1234Z")  # type: ignore[index]

    def test_attachment_write_failure_uses_local_write_scope(self) -> None:
        """A local attachment write error should be explicit and single-line."""

        client = FakeJiraClient()
        original_get_issue = client.get_issue

        def get_issue(issue_key: str) -> dict[str, object]:
            issue = original_get_issue(issue_key)
            issue["fields"]["attachment"][0]["id"] = "secret"  # type: ignore[index]
            return issue

        client.get_issue = get_issue  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch(
                "services.attachment_downloader.AttachmentDownloader._write_stream",
                side_effect=OSError(5, "disk full", "/tmp/secret.part"),
            ):
                result = IssueCollector(
                    client,  # type: ignore[arg-type]
                    clock=lambda: "2026-08-27T00:00:00Z",
                ).collect(
                    "ABC-1",
                    "20260827T000000Z-abcd",
                    settings(),
                    Path(temp_dir),
                    AttachmentBudget(1000),
                )

        self.assertEqual(result.status, "partial")
        self.assertEqual(result.failures[0].scope, "local_write")
        self.assertEqual(result.failures[0].message, "Unable to write attachment data.")
        self.assertNotIn("secret", result.failures[0].message)

    def test_attachment_response_numbers_are_not_exposed(self) -> None:
        """Jira-provided sizes must not enter public attachment failures."""

        client = FakeJiraClient()

        def consume_attachment(url: str, consumer: object) -> object:
            return consumer(  # type: ignore[operator]
                io.BytesIO(b"data"),
                {"Content-Length": "123456"},
            )

        client.consume_attachment = consume_attachment  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as temp_dir:
            result = IssueCollector(
                client,  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-1",
                "20260827T000000Z-abcd",
                settings(per_file=10),
                Path(temp_dir),
                AttachmentBudget(1000),
            )

        self.assertEqual(result.status, "partial")
        self.assertNotIn("123456", result.failures[0].message)

    def test_candidate_creation_failure_is_a_domain_error(self) -> None:
        """Candidate directory failures should not escape as raw OSError."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            blocked = Path(temp_dir) / "blocked"
            blocked.write_text("file", encoding="utf-8")

            with self.assertRaisesRegex(DatasetError, "Unable to create"):
                workspace.create_empty_candidate(blocked / "child")

    def test_validation_rejects_symbolic_links(self) -> None:
        """Dataset updates must not follow a link into an external directory."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "dataset"
            outside = root / "outside"
            source.mkdir()
            outside.mkdir()
            (outside / "secret.txt").write_text("secret", encoding="utf-8")
            try:
                (source / "extra").symlink_to(outside, target_is_directory=True)
            except OSError as error:
                if getattr(error, "winerror", None) == 1314:
                    self.skipTest("Creating a symlink is not permitted on this Windows runner.")
                raise

            with self.assertRaisesRegex(SchemaError, "symbolic links"):
                workspace.validate_dataset(source)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "requires FIFO support")
    def test_validation_rejects_non_regular_dataset_file(self) -> None:
        """A FIFO must fail before any JSON reader can block on it."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = Path(temp_dir) / "dataset"
            candidate.mkdir()
            os.mkfifo(candidate / "manifest.json")

            with self.assertRaisesRegex(SchemaError, "regular file"):
                workspace.validate_dataset(candidate)

    def test_validation_rejects_bundle_failures_mismatching_index(self) -> None:
        """A success index must not hide failures stored in its bundle."""

        document = (SKILL_ROOT / "references/dataset-schema.md").read_text(
            encoding="utf-8"
        )
        blocks = re.findall(r"```json\n(.*?)\n```", document, re.DOTALL)
        manifest, bundle = (json.loads(block) for block in blocks)
        bundle["failures"] = [
            {
                "scope": "history",
                "operation": "get_histories",
                "message": "unexpected failure",
                "occurred_at": "2026-08-25T09:30:00Z",
            }
        ]

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = Path(temp_dir) / "dataset"
            candidate.mkdir()
            workspace.write_json(candidate / "manifest.json", manifest)
            workspace.write_json(candidate / "issues/ABC-123.json", bundle)

            with self.assertRaisesRegex(SchemaError, "failures do not match"):
                workspace.validate_dataset(candidate)

    def test_validation_rejects_attachment_digest_mismatch(self) -> None:
        """Same-size binary replacement must fail dataset validation."""

        document = (SKILL_ROOT / "references/dataset-schema.md").read_text(
            encoding="utf-8"
        )
        blocks = re.findall(r"```json\n(.*?)\n```", document, re.DOTALL)
        manifest = json.loads(blocks[0])
        dataset_id = manifest["dataset_id"]
        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            candidate = Path(temp_dir) / "dataset"
            candidate.mkdir()
            result = IssueCollector(
                FakeJiraClient(),  # type: ignore[arg-type]
                clock=lambda: "2026-08-27T00:00:00Z",
            ).collect(
                "ABC-123",
                dataset_id,
                settings(),
                candidate,
                AttachmentBudget(1000),
            )
            assert result.bundle is not None
            manifest["collection"]["download_attachments"] = True
            workspace.write_json(candidate / "manifest.json", manifest)
            workspace.write_json(candidate / "issues/ABC-123.json", result.bundle)
            workspace.validate_dataset(candidate)
            (candidate / "attachments/ABC-123/20001").write_bytes(b"DATA")

            with self.assertRaisesRegex(SchemaError, "digest does not match"):
                workspace.validate_dataset(candidate)

    def test_dataset_json_rejects_non_finite_numbers(self) -> None:
        """Dataset files must remain interoperable standards-compliant JSON."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.assertRaisesRegex(DatasetError, "non-finite"):
                workspace.write_json(root / "written.json", {"value": float("nan")})

            manifest = root / "manifest.json"
            for content in (
                '{"value": NaN}',
                '{"value": 1e400}',
                '{"value": 1, "value": 2}',
            ):
                manifest.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(DatasetError, "non-standard JSON"):
                    workspace.read_manifest(root)

    def test_dataset_json_preserves_readable_unicode(self) -> None:
        """Dataset files should expose source Unicode text without ASCII escapes."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "written.json"
            workspace.write_json(path, {"body": "测试下ok了就把这笔close"})

            content = path.read_text(encoding="utf-8")

        self.assertIn('"body": "测试下ok了就把这笔close"', content)
        self.assertNotIn(r"\u6d4b", content)
        self.assertEqual(json.loads(content)["body"], "测试下ok了就把这笔close")

    def test_json_write_error_does_not_expose_dynamic_path(self) -> None:
        """Dataset IO diagnostics must not expose Jira-derived file names."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "issues" / "secret.json"
            with patch(
                "tempfile.NamedTemporaryFile",
                side_effect=OSError(5, "disk full", str(path)),
            ):
                with self.assertRaises(DatasetError) as error:
                    workspace.write_json(path, {})

        self.assertNotIn("secret", str(error.exception))

    def test_path_error_does_not_expose_dynamic_component(self) -> None:
        """Path containment failures must not echo Jira-derived components."""

        with self.assertRaises(DatasetError) as error:
            resolve_within(SKILL_ROOT, SKILL_ROOT / "secret")

        self.assertNotIn("secret", str(error.exception))

    def test_new_publication_never_replaces_an_existing_directory(self) -> None:
        """Atomic publication must preserve an already existing destination."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir)
            destination = parent / "dataset"
            destination.mkdir()
            (destination / "old.txt").write_text("old", encoding="utf-8")
            candidate = workspace.create_empty_candidate(parent)
            (candidate / "new.txt").write_text("new", encoding="utf-8")

            with self.assertRaisesRegex(DatasetError, "already exists"):
                workspace.commit_new(candidate, destination)

            self.assertEqual(
                (destination / "old.txt").read_text(encoding="utf-8"),
                "old",
            )
            self.assertTrue(candidate.is_dir())

    def test_candidate_scan_error_prevents_publication(self) -> None:
        """A failed candidate scan must stop before directory rename."""

        workspace = DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas"))
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir)
            candidate = workspace.create_empty_candidate(parent)
            destination = parent / "dataset"

            def fail_walk(root: Path, *, onerror: object):
                onerror(OSError("scan failed"))  # type: ignore[operator]
                return iter(())

            with patch(
                "services.dataset_workspace.os.walk",
                side_effect=fail_walk,
            ), patch.object(Path, "rename") as rename:
                with self.assertRaisesRegex(DatasetError, "Unable to publish"):
                    workspace.commit_new(candidate, destination)

            rename.assert_not_called()

if __name__ == "__main__":
    unittest.main()