"""End-to-end tests for search, refresh, and retry dataset lifecycles."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS_ROOT.parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from cli import main  # noqa: E402
from context import RuntimeContext  # noqa: E402
from errors import DatasetError, SchemaError, TransportError  # noqa: E402
from models import (  # noqa: E402
    FailureRecord,
    HistoryCollection,
    RuntimeConfig,
    SelectionSnapshot,
)
from schema_validation import SchemaValidator  # noqa: E402
from services.dataset_service import DatasetService  # noqa: E402
from services.dataset_workspace import DatasetUpdate, DatasetWorkspace  # noqa: E402
from services.http_transport import HttpTransport  # noqa: E402
from services.issue_collector import IssueCollector  # noqa: E402


NOW = datetime(2026, 8, 27, tzinfo=timezone.utc)


def attachment(identifier: str) -> dict[str, object]:
    """Describe a four-byte attachment served by the lifecycle client."""

    return {
        "id": identifier,
        "filename": f"{identifier}.bin",
        "mimeType": "application/octet-stream",
        "size": 4,
        "created": None,
        "author": None,
        "content": f"/attachment/{identifier}",
    }


class LifecycleClient:
    """Provide mutable Jira facts for lifecycle tests."""

    def __init__(self) -> None:
        self.issue_keys = ["ABC-1"]
        self.fail_issue = False
        self.fail_comments = False
        self.attachments: list[dict[str, object]] = []
        self.fail_attachment = False
        self.search_calls = 0
        self.selection_failures: tuple[FailureRecord, ...] = ()

    def search_all(self, jql: str, page_size: int) -> SelectionSnapshot:
        self.search_calls += 1
        return SelectionSnapshot(
            tuple({"id": str(index), "key": key} for index, key in enumerate(self.issue_keys)),
            len(self.issue_keys),
            self.selection_failures,
        )

    def get_issue(self, issue_key: str) -> dict[str, object]:
        if self.fail_issue:
            raise TransportError("temporary failure", retryable=True)
        return {
            "id": issue_key.removeprefix("ABC-"),
            "key": issue_key,
            "fields": {
                "summary": f"Summary {issue_key}",
                "status": None,
                "priority": None,
                "assignee": None,
                "reporter": None,
                "created": None,
                "updated": None,
                "attachment": self.attachments,
            },
        }

    def get_histories(self, issue_key: str, page_size: int) -> HistoryCollection:
        return HistoryCollection(
            (),
            f"/rest/api/2/issue/{issue_key}/changelog",
        )

    def get_comments(self, issue_key: str, page_size: int) -> list[dict[str, object]]:
        if self.fail_comments:
            raise TransportError("comment failure", retryable=True)
        return []

    def consume_attachment(self, url: str, consumer: object) -> tuple[int, str]:
        if self.fail_attachment:
            raise TransportError("attachment failure", retryable=True)
        return consumer(io.BytesIO(b"DATA"), {})  # type: ignore[operator]


def runtime_config(output_root: Path, *, pat: str = "secret") -> RuntimeConfig:
    return RuntimeConfig(
        base_url="https://jira.example.test",
        pat=pat,
        request_timeout_seconds=5,
        output_root=output_root,
        default_search_limit=50,
        max_retries=0,
        retry_backoff_seconds=0,
        max_attachment_bytes=100,
        max_total_attachment_bytes=1000,
    )


def build_service(
    output_root: Path,
    client: LifecycleClient,
    *,
    pat: str = "secret",
) -> DatasetService:
    return DatasetService(
        runtime_config(output_root, pat=pat),
        client,  # type: ignore[arg-type]
        IssueCollector(
            client,  # type: ignore[arg-type]
            clock=lambda: "2026-08-27T00:00:00Z",
        ),
        DatasetWorkspace(SchemaValidator(SKILL_ROOT / "schemas")),
        now=lambda: NOW,
        opaque_id=lambda: "abcd",
    )


class DatasetLifecycleTests(unittest.TestCase):
    """Verify lifecycle identity, selection, and retry contracts."""

    def test_search_then_refresh_preserves_identity_and_updates_selection(self) -> None:
        """Refresh should re-run JQL and replace the saved selection at the same path."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC ORDER BY key",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            original = json.loads(
                (created.path / "manifest.json").read_text(encoding="utf-8")
            )
            client.issue_keys = ["ABC-2"]

            refreshed = service.refresh(created.path)
            assert refreshed.path is not None
            current = json.loads(
                (refreshed.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(refreshed.path, created.path)
            self.assertEqual(list(output_root.iterdir()), [created.path])
            self.assertFalse((created.path / "issues/ABC-1.json").exists())
            self.assertEqual(current["dataset_id"], original["dataset_id"])
            self.assertEqual(current["created_at"], original["created_at"])
            self.assertEqual(original["created_at"], original["updated_at"])
            self.assertEqual(current["updated_at"], current["refreshed_at"])
            self.assertEqual(current["refresh_generation"], 1)
            self.assertEqual(set(current["issues"]), {"ABC-2"})
            self.assertEqual(client.search_calls, 2)

    def test_refresh_rejects_incomplete_selection_before_any_updates(self) -> None:
        """Reject unreliable selections before collecting or changing any issue."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir).resolve()
            client = LifecycleClient()
            client.attachments = [attachment("A")]
            dataset = build_service(root, client).search(
                "project = ABC",
                output_root=root,
                page_size=1,
                download_attachments=True,
            ).path
            assert dataset is not None
            config = root / "config.json"
            config.touch(mode=0o600)
            config_data = {
                "base_url": "https://jira.example.test",
                "pat": "mock-jira-token",
                "output_root": str(root),
            }
            config.write_text(json.dumps(config_data), encoding="utf-8")
            context = RuntimeContext(SKILL_ROOT, SKILL_ROOT / "schemas", config)

            def contents() -> dict[Path, bytes]:
                return {p: p.read_bytes() for p in dataset.rglob("*") if p.is_file()}

            original = contents()
            first = {"total": 2, "issues": [{"key": "ABC-1"}]}
            for responses, reason in (
                ([TransportError("HTTP 401", http_status=401)], "HTTP 401"),
                ([first, TransportError("page timed out")], "page timed out"),
                ([first, {"total": 2, "issues": []}], "total"),
                ([first, {"total": 2, "issues": [{"key": "../bad"}]}], "Unsafe"),
                ([{"total": 1, "issues": [{"key": "ABC..4"}]}], "Unsafe"),
            ):
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    self.subTest(reason=reason),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                    patch.object(HttpTransport, "request_json", side_effect=responses),
                    patch.object(IssueCollector, "collect") as collect,
                ):
                    code = main(
                        ["refresh", "--dataset-dir", dataset.name], context=context
                    )
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertIn("Status: failed", stderr.getvalue())
                    self.assertIn(reason, stderr.getvalue())
                    collect.assert_not_called()
                    self.assertEqual(contents(), original)
                    self.assertEqual(set(root.iterdir()), {dataset, config})

    def test_invalid_manifest_stops_updates_before_jira_or_removal(self) -> None:
        """Reject invalid inputs before a new selection could remove old issues."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=1,
                download_attachments=False,
            ).path
            assert dataset is not None
            client.issue_keys = []
            path = dataset / "manifest.json"
            original = json.loads(path.read_text())
            bundle = dataset / "issues/ABC-1.json"
            old_bytes = bundle.read_bytes()
            for invalid in (
                {"refresh_generation": 0.0},
                {"selection": {"jql": " \t\n"}},
            ):
                for command in (service.refresh, service.retry):
                    with self.subTest(invalid=invalid, command=command.__name__):
                        payload = json.dumps({**original, **invalid})
                        path.write_text(payload, encoding="utf-8")
                        with self.assertRaises(SchemaError):
                            command(dataset)
                        self.assertEqual(client.search_calls, 1)
                        self.assertEqual(path.read_text(encoding="utf-8"), payload)
                        self.assertEqual(bundle.read_bytes(), old_bytes)
                        self.assertEqual(list(root.iterdir()), [dataset])

    def test_invalid_issue_detail_does_not_stop_refresh(self) -> None:
        """An invalid key in one detail response affects only that issue."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            client.issue_keys = ["ABC-1", "ABC-2", "ABC-3"]
            client.attachments = [attachment("old")]
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=5,
                download_attachments=True,
            ).path
            assert dataset is not None
            original = client.get_issue
            client.attachments = [attachment("new")]

            def get_issue(key: str) -> dict[str, object]:
                issue = original(key)
                if key == "ABC-2":
                    issue["key"] = "invalid key"
                return issue

            with patch.object(client, "get_issue", side_effect=get_issue):
                result = service.refresh(dataset)
            self.assertEqual(result.status, "incomplete")
            entries = json.loads((dataset / "manifest.json").read_text())["issues"]
            self.assertEqual(entries["ABC-2"]["status"], "partial")
            self.assertEqual(
                entries["ABC-2"]["failures"][0]["operation"], "normalize_issue"
            )
            self.assertTrue((dataset / "attachments/ABC-2/old").is_file())
            self.assertTrue((dataset / "attachments/ABC-3/new").is_file())
            self.assertEqual(list(root.iterdir()), [dataset])

    def test_requested_downloads_are_required_for_success_only(self) -> None:
        """A missing download cannot hide behind a successful index entry."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            client.attachments = [attachment("A")]
            client.fail_attachment = True
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=1,
                download_attachments=True,
            ).path
            assert dataset is not None
            self.assertEqual(service.retry(dataset).status, "incomplete")
            path = dataset / "manifest.json"
            manifest = json.loads(path.read_text())
            manifest["issues"]["ABC-1"].update(status="success", failures=[])
            manifest["summary"].update(success=1, partial=0, complete=True)
            path.write_text(json.dumps(manifest), encoding="utf-8")
            bundle_path = dataset / "issues/ABC-1.json"
            bundle = json.loads(bundle_path.read_text())
            bundle["failures"] = []
            for status in ("failed", "not_requested"):
                with self.subTest(status=status):
                    bundle["attachments"][0]["download"]["status"] = status
                    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
                    with self.assertRaisesRegex(SchemaError, "download"):
                        service.retry(dataset)
                    self.assertEqual(list(root.iterdir()), [dataset])

    def test_refresh_accepts_complete_empty_selection(self) -> None:
        """A confirmed empty selection removes old bundles and attachments."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            client.attachments = [attachment("A")]
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=10,
                download_attachments=True,
            ).path
            assert dataset is not None
            client.issue_keys = []
            result = service.refresh(dataset)
            self.assertEqual(result.exit_code, 0)
            manifest = json.loads((dataset / "manifest.json").read_text())
            self.assertEqual(manifest["issues"], {})
            self.assertEqual(manifest["selection_result"]["reported_total"], 0)
            self.assertTrue(manifest["summary"]["complete"])
            self.assertFalse((dataset / "issues/ABC-1.json").exists())
            self.assertFalse((dataset / "attachments/ABC-1").exists())

    def test_refresh_keeps_whole_failed_issue_and_continues(self) -> None:
        """Discard partial attempts, reserve retained bytes, and retry failures."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            client.issue_keys = ["ABC-1", "ABC-2", "ABC-3"]
            client.attachments = [attachment("A")]
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=10,
                download_attachments=True,
            ).path
            assert dataset is not None
            manifest_path = dataset / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["collection"]["max_total_attachment_bytes"] = 12
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            old = json.loads((dataset / "issues/ABC-2.json").read_text())
            client.issue_keys = ["ABC-1", "ABC-2", "ABC-4", "ABC-5"]
            client.attachments = [attachment("B")]

            def comments(issue_key: str, page_size: int) -> list[dict[str, object]]:
                if issue_key in {"ABC-2", "ABC-4"}:
                    raise TransportError("comment unavailable")
                return []

            with patch.object(client, "get_comments", side_effect=comments):
                result = service.refresh(dataset)
            self.assertEqual(result.status, "incomplete")
            self.assertEqual(result.path, dataset)
            manifest = json.loads(manifest_path.read_text())
            self.assertEqual(
                manifest["summary"],
                {
                    "selected": 4,
                    "success": 2,
                    "partial": 1,
                    "failed": 1,
                    "not_found": 0,
                    "complete": False,
                },
            )
            entries = manifest["issues"]
            self.assertEqual(entries["ABC-2"]["status"], "partial")
            self.assertEqual(entries["ABC-2"]["failures"][0]["scope"], "comment")
            old["failures"] = entries["ABC-2"]["failures"]
            self.assertEqual(
                json.loads((dataset / "issues/ABC-2.json").read_text()), old
            )
            self.assertEqual((dataset / "attachments/ABC-2/A").read_bytes(), b"DATA")
            self.assertFalse((dataset / "attachments/ABC-2/B").exists())
            self.assertNotIn("ABC-3", entries)
            self.assertFalse((dataset / "attachments/ABC-3").exists())
            self.assertEqual(entries["ABC-4"]["status"], "failed")
            self.assertIsNone(entries["ABC-4"]["path"])
            self.assertFalse((dataset / "issues/ABC-4.json").exists())
            self.assertFalse((dataset / "attachments/ABC-4").exists())
            for key in ("ABC-1", "ABC-5"):
                self.assertEqual(entries[key]["status"], "success")
                binary = dataset / "attachments" / key / "B"
                self.assertEqual(binary.read_bytes(), b"DATA")
            self.assertEqual(list(root.iterdir()), [dataset])

            client.attachments = []
            with patch.object(client, "get_issue", wraps=client.get_issue) as get_issue:
                self.assertEqual(service.retry(dataset).exit_code, 0)
            self.assertEqual(
                [c.args[0] for c in get_issue.call_args_list], ["ABC-2", "ABC-4"]
            )
            self.assertFalse((dataset / "attachments/ABC-2").exists())
            self.assertEqual(client.search_calls, 2)

    def test_persisted_failure_does_not_contain_pat(self) -> None:
        """Final manifest and bundle failure messages must be PAT-free."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            created = build_service(
                output_root,
                client,
                pat="comment",
            ).search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )

            assert created.path is not None
            manifest = json.loads((created.path / "manifest.json").read_text())
            bundle = json.loads((created.path / "issues/ABC-1.json").read_text())

        self.assertNotIn(
            "comment",
            manifest["issues"]["ABC-1"]["failures"][0]["message"],
        )
        self.assertNotIn("comment", bundle["failures"][0]["message"])

    def test_retry_redacts_retained_failures_with_current_pat(self) -> None:
        """Retry must clean old failures before recommitting a cloned dataset."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            client.selection_failures = (
                FailureRecord(
                    scope="selection",
                    operation="search_page",
                    message="Jira total changed",
                    occurred_at="2026-08-27T00:00:00Z",
                ),
            )
            created = build_service(output_root, client).search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None

            client.fail_comments = False
            retried = build_service(output_root, client, pat="Jira").retry(created.path)
            assert retried.path is not None
            manifest = json.loads((retried.path / "manifest.json").read_text())

        self.assertNotIn(
            "Jira",
            manifest["selection_failures"][0]["message"],
        )

    def test_retry_redacts_retained_long_pat_prefix(self) -> None:
        """Retry must remove a long PAT prefix retained by an older limit."""

        pat = "x" * 5000
        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            client.selection_failures = (
                FailureRecord(
                    scope="selection",
                    operation="search_page",
                    message=pat[:4096],
                    occurred_at="2026-08-27T00:00:00Z",
                ),
            )
            created = build_service(output_root, client).search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None

            client.fail_comments = False
            retried = build_service(output_root, client, pat=pat).retry(created.path)
            assert retried.path is not None
            manifest = json.loads((retried.path / "manifest.json").read_text())

        self.assertNotIn(
            "x" * 100,
            manifest["selection_failures"][0]["message"],
        )

    def test_retry_does_not_search_and_recovers_failed_issue(self) -> None:
        """Retry should touch eligible entries without executing saved JQL."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(output_root, client)
            client.fail_issue = True
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            self.assertEqual(created.exit_code, 1)
            self.assertEqual(client.search_calls, 1)
            client.fail_issue = False

            retried = service.retry(created.path)
            assert retried.path is not None
            manifest = json.loads(
                (retried.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(retried.exit_code, 0)
            self.assertEqual(retried.path, created.path)
            self.assertEqual(list(output_root.iterdir()), [created.path])
            self.assertEqual(client.search_calls, 1)
            self.assertEqual(manifest["issues"]["ABC-1"]["status"], "success")
            self.assertTrue(manifest["summary"]["complete"])

    def test_retry_failed_issue_can_become_not_found(self) -> None:
        """A current 404 must replace a failed entry with not_found evidence."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_issue = True
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None

            client.get_issue = Mock(  # type: ignore[method-assign]
                side_effect=TransportError("missing", http_status=404)
            )
            retried = service.retry(created.path)
            assert retried.path is not None
            manifest = json.loads(
                (retried.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(retried.exit_code, 1)
            self.assertEqual(manifest["issues"]["ABC-1"]["status"], "not_found")
            self.assertIsNone(manifest["issues"]["ABC-1"]["path"])
            self.assertEqual(manifest["summary"]["not_found"], 1)

    def test_retry_with_no_eligible_entries_is_noop(self) -> None:
        """A complete dataset should not be rewritten or access Jira on retry."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            manifest_path = created.path / "manifest.json"
            original = manifest_path.read_bytes()
            client.get_issue = Mock()  # type: ignore[method-assign]

            result = service.retry(created.path)

            self.assertEqual(result.exit_code, 0)
            self.assertEqual(result.path, created.path)
            self.assertEqual(manifest_path.read_bytes(), original)
            self.assertEqual(list(output_root.iterdir()), [created.path])
            client.get_issue.assert_not_called()

    def test_search_validation_failure_leaves_no_formal_dataset(self) -> None:
        """A pre-commit schema failure should discard the candidate tree."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir) / "output"
            client = LifecycleClient()
            service = build_service(output_root, client)
            service._workspace.validate_dataset = Mock(  # type: ignore[method-assign]
                side_effect=SchemaError("candidate invalid")
            )

            with self.assertRaisesRegex(SchemaError, "candidate invalid"):
                service.search(
                    "project = ABC",
                    output_root=output_root,
                    page_size=10,
                    download_attachments=False,
                )

            self.assertTrue(output_root.is_dir())
            self.assertEqual(list(output_root.iterdir()), [])

    def test_search_collision_preserves_existing_destination(self) -> None:
        """A generated-path collision must preserve old data and discard the candidate."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            destination = output_root / "dataset_20260827T000000Z_abcd"
            destination.mkdir()
            marker = destination / "old.txt"
            marker.write_text("old", encoding="utf-8")
            client = LifecycleClient()
            service = build_service(output_root, client)

            with self.assertRaisesRegex(DatasetError, "already exists"):
                service.search(
                    "project = ABC",
                    output_root=output_root,
                    page_size=10,
                    download_attachments=False,
                )

            self.assertEqual(marker.read_text(encoding="utf-8"), "old")
            self.assertEqual(list(output_root.iterdir()), [destination])

    def test_retry_failure_preserves_prior_partial_bundle(self) -> None:
        """An unusable retry keeps prior facts and records the latest failure."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            bundle_path = created.path / "issues/ABC-1.json"
            prior_bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            client.fail_comments = False
            client.fail_issue = True

            retried = service.retry(created.path)
            assert retried.path is not None
            manifest = json.loads(
                (retried.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(retried.exit_code, 1)
            self.assertEqual(client.search_calls, 1)
            current_bundle = json.loads(
                (retried.path / "issues/ABC-1.json").read_text(encoding="utf-8")
            )
            for field in (
                "schema_version",
                "dataset_id",
                "issue_key",
                "collected_at",
                "issue",
                "histories",
                "comments",
                "attachments",
            ):
                self.assertEqual(current_bundle[field], prior_bundle[field])
            entry = manifest["issues"]["ABC-1"]
            self.assertEqual(entry["status"], "partial")
            self.assertEqual(entry["path"], "issues/ABC-1.json")
            self.assertTrue(entry["failures"])
            self.assertEqual(current_bundle["failures"], entry["failures"])
            self.assertIn("temporary failure", entry["failures"][0]["message"])

    def test_partial_retry_does_not_merge_successful_endpoint_facts(self) -> None:
        """Complementary partial attempts must not combine facts from different runs."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            client.get_histories = Mock(  # type: ignore[method-assign]
                return_value=HistoryCollection(
                    (
                        {
                            "id": "history-1",
                            "created": "2026-08-27T00:00:00Z",
                            "author": None,
                            "items": [],
                        },
                    ),
                    "/rest/api/2/issue/ABC-1/changelog",
                )
            )
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None

            client.fail_comments = False
            client.get_histories = Mock(  # type: ignore[method-assign]
                side_effect=TransportError("history failure", retryable=True)
            )
            client.get_comments = Mock(  # type: ignore[method-assign]
                return_value=[
                    {
                        "id": "comment-1",
                        "created": None,
                        "updated": None,
                        "author": None,
                        "body": "current comment",
                    }
                ]
            )

            result = service.retry(created.path)
            assert result.path is not None
            bundle = json.loads(
                (result.path / "issues/ABC-1.json").read_text(encoding="utf-8")
            )

            self.assertEqual(result.exit_code, 1)
            self.assertEqual(bundle["histories"][0]["history_id"], "history-1")
            self.assertEqual(bundle["comments"], [])
            self.assertEqual(bundle["failures"][0]["scope"], "history")

    def test_partial_retry_preserves_prior_attachments_until_success(self) -> None:
        """An attachment failure must not change any facts or existing binaries."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_comments = True
            client.attachments = [attachment("A")]
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=True,
            )
            assert created.path is not None
            self.assertTrue((created.path / "attachments/ABC-1/A").is_file())

            client.attachments = [attachment("B")]
            client.fail_attachment = True
            client.fail_comments = False

            result = service.retry(created.path)
            assert result.path is not None
            bundle = json.loads(
                (result.path / "issues/ABC-1.json").read_text(encoding="utf-8")
            )

            raw_attachments = bundle["issue"]["source"]["raw"]["fields"]["attachment"]
            self.assertEqual(result.exit_code, 1)
            self.assertEqual([item["id"] for item in raw_attachments], ["A"])
            self.assertEqual(
                [item["attachment_id"] for item in bundle["attachments"]],
                ["A"],
            )
            self.assertEqual(
                bundle["attachments"][0]["download"]["status"], "downloaded"
            )
            self.assertEqual(bundle["failures"][0]["scope"], "attachment_download")
            binaries = result.path / "attachments/ABC-1"
            self.assertEqual((binaries / "A").read_bytes(), b"DATA")
            self.assertFalse((binaries / "B").exists())
            self.assertEqual(result.path, created.path)
            self.assertEqual(list(output_root.iterdir()), [created.path])

            client.fail_attachment = False
            self.assertEqual(service.retry(created.path).exit_code, 0)
            self.assertFalse((binaries / "A").exists())
            self.assertEqual((binaries / "B").read_bytes(), b"DATA")

    def test_retry_does_not_modify_successful_bundle(self) -> None:
        """Retry should leave ineligible success bundles byte-for-byte unchanged."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.issue_keys = ["ABC-1", "ABC-2"]
            original_get_issue = client.get_issue
            fail_second_issue = True

            def get_issue(issue_key: str) -> dict[str, object]:
                if issue_key == "ABC-2" and fail_second_issue:
                    raise TransportError("temporary failure", retryable=True)
                return original_get_issue(issue_key)

            client.get_issue = get_issue  # type: ignore[method-assign]
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            success_bundle = created.path / "issues/ABC-1.json"
            payload = json.loads(success_bundle.read_text(encoding="utf-8"))
            success_bundle.write_text(
                json.dumps(payload, separators=(",", ":")), encoding="utf-8"
            )
            original_success = success_bundle.read_bytes()
            fail_second_issue = False

            with (
                patch(
                    "shutil.copytree",
                    side_effect=AssertionError("Retry must not clone the dataset."),
                ),
                patch.object(
                    service._workspace, "write_json", wraps=service._workspace.write_json
                ) as write_json,
            ):
                retried = service.retry(created.path)

            self.assertEqual(retried.exit_code, 0)
            assert retried.path is not None
            self.assertEqual(success_bundle.read_bytes(), original_success)
            self.assertEqual(
                (retried.path / "issues/ABC-1.json").read_bytes(), original_success
            )
            self.assertEqual(client.search_calls, 1)
            self.assertFalse(
                any(call.args[0].name == "ABC-1.json" for call in write_json.call_args_list)
            )

    def test_retained_bundle_failures_are_redacted_before_commit(self) -> None:
        """Safety redaction may rewrite retained failures, but not their facts."""

        service = DatasetService.__new__(DatasetService)
        service._config = runtime_config(Path("/unused"), pat="retained-token")
        original_entry = {
            "status": "partial",
            "path": "issues/ABC-1.json",
            "failures": [{"message": "Prior retained-token failure"}],
        }
        entry = service._redact_issue_entry(original_entry)
        bundle = {"issue": {"summary": "retained facts"}, "failures": original_entry["failures"]}
        service._workspace = Mock()
        service._workspace.read_issue_bundle.return_value = bundle

        service._synchronize_bundle_failures(
            Path("/dataset"), {"ABC-1": entry}, DatasetUpdate()
        )

        service._workspace.write_json.assert_called_once()
        self.assertEqual(bundle["issue"], {"summary": "retained facts"})
        self.assertNotIn("retained-token", bundle["failures"][0]["message"])

    def test_selection_failure_commits_explicit_incomplete_dataset(self) -> None:
        """A valid selection failure should commit but return non-zero."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.search_all = Mock(  # type: ignore[method-assign]
                return_value=SelectionSnapshot(
                    ({"id": "1", "key": "ABC-1"},),
                    1,
                    (
                        FailureRecord(
                            scope="selection",
                            operation="search_page",
                            message="total changed",
                            occurred_at="2026-08-27T00:00:00Z",
                        ),
                    ),
                )
            )
            service = build_service(output_root, client)

            result = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert result.path is not None
            manifest = json.loads(
                (result.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(result.exit_code, 1)
            self.assertFalse(manifest["summary"]["complete"])
            self.assertFalse(manifest["selection_result"]["consistent"])
            self.assertEqual(len(manifest["selection_failures"]), 1)

    def test_retry_success_does_not_hide_selection_failure(self) -> None:
        """Recovered issues cannot make an inconsistent selection complete."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_issue = True
            client.search_all = Mock(  # type: ignore[method-assign]
                return_value=SelectionSnapshot(
                    ({"id": "1", "key": "ABC-1"},),
                    1,
                    (
                        FailureRecord(
                            scope="selection",
                            operation="search_page",
                            message="total changed",
                            occurred_at="2026-08-27T00:00:00Z",
                        ),
                    ),
                )
            )
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            client.fail_issue = False

            retried = service.retry(created.path)
            assert retried.path is not None
            manifest = json.loads(
                (retried.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(manifest["issues"]["ABC-1"]["status"], "success")
            self.assertFalse(manifest["summary"]["complete"])
            self.assertEqual(retried.exit_code, 1)

    def test_refresh_rejects_invalid_bundle_before_replacing_attachments(self) -> None:
        """An invalid staged bundle must not replace an existing issue."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.attachments = [attachment("A")]
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=True,
            )
            assert created.path is not None
            client.attachments = [attachment("B")]
            with patch.object(service._collector, "_clock", return_value="invalid"):
                result = service.refresh(created.path)

            self.assertEqual(result.status, "incomplete")
            bundle = json.loads((created.path / "issues/ABC-1.json").read_text())
            self.assertEqual(
                bundle["failures"][0]["operation"], "validate_issue_bundle"
            )
            self.assertEqual(bundle["attachments"][0]["attachment_id"], "A")
            self.assertTrue((created.path / "attachments/ABC-1/A").is_file())
            self.assertFalse((created.path / "attachments/ABC-1/B").exists())
            self.assertEqual(list(output_root.iterdir()), [created.path])

    def test_search_uses_one_lifecycle_timestamp(self) -> None:
        """Dataset naming, creation, and update fields should share one instant."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            time_calls = 0

            def advancing_now() -> datetime:
                nonlocal time_calls
                value = NOW + timedelta(seconds=time_calls)
                time_calls += 1
                return value

            service = build_service(output_root, client)
            service._now = advancing_now

            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            manifest = json.loads(
                (created.path / "manifest.json").read_text(encoding="utf-8")
            )

            self.assertEqual(time_calls, 1)
            self.assertEqual(manifest["created_at"], manifest["updated_at"])

    def test_refresh_rejects_invalid_manifest_before_jira_access(self) -> None:
        """Refresh should validate its machine source before any Jira request."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            dataset_root = output_root / "dataset_invalid"
            dataset_root.mkdir()
            (dataset_root / "manifest.json").write_text("[]\n", encoding="utf-8")
            client = LifecycleClient()
            service = build_service(output_root, client)

            with self.assertRaisesRegex(DatasetError, "must contain an object"):
                service.refresh(dataset_root)

            self.assertEqual(client.search_calls, 0)

    def test_refresh_manifest_write_failure_leaves_lock_and_old_manifest(self) -> None:
        """A failed manifest replacement must preserve the old JSON and retain the lock."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            dataset = created.path
            manifest_path = dataset / "manifest.json"
            original_manifest = manifest_path.read_bytes()
            client.issue_keys = ["ABC-2"]
            original_replace = Path.replace

            def replace(source: Path, target: Path) -> Path:
                if target == manifest_path:
                    raise OSError("manifest replacement failed")
                return original_replace(source, target)

            with (
                patch.object(Path, "replace", replace),
                self.assertRaisesRegex(DatasetError, "may be partially updated"),
            ):
                service.refresh(dataset)

            self.assertEqual(manifest_path.read_bytes(), original_manifest)
            self.assertTrue((dataset / "issues/ABC-2.json").is_file())
            self.assertEqual(
                set(output_root.iterdir()),
                {dataset, output_root / f".{dataset.name}.jira-base.lock"},
            )

    def test_refresh_lock_cleanup_warning_preserves_validated_result(self) -> None:
        """A failure to unlock after validation must not hide the result."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            client.issue_keys.append("ABC-2")
            lock_path = output_root.resolve() / f".{created.path.name}.jira-base.lock"
            original_unlink = Path.unlink

            def unlink(path: Path, missing_ok: bool = False) -> None:
                if path == lock_path:
                    raise PermissionError("lock cleanup failed")
                original_unlink(path, missing_ok=missing_ok)

            with patch.object(Path, "unlink", unlink):
                refreshed = service.refresh(created.path)

            manifest = json.loads(
                (created.path / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(refreshed.exit_code, 0)
            self.assertEqual(refreshed.path, created.path)
            self.assertEqual(refreshed.details[0][0], "Warning")
            self.assertIn(str(lock_path), str(refreshed.details[0][1]))
            self.assertTrue(lock_path.is_file())
            self.assertEqual(set(manifest["issues"]), {"ABC-1", "ABC-2"})

    def test_staging_cleanup_failure_preserves_result_and_reports_paths(self) -> None:
        """Report every leftover staging directory, without hiding issue failures."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            client = LifecycleClient()
            client.issue_keys = ["ABC-1", "ABC-2"]
            client.fail_comments = True
            client.attachments = [attachment("A")]
            service = build_service(root, client)
            dataset = service.search(
                "project = ABC",
                output_root=root,
                page_size=2,
                download_attachments=True,
            ).path
            assert dataset is not None
            with patch("os.rmdir", side_effect=PermissionError("busy")):
                result = service.retry(dataset)

            self.assertEqual(result.status, "incomplete")
            self.assertEqual(result.path, dataset)
            leftovers = list(root.glob(".jira-base-*"))
            self.assertEqual(len(leftovers), 2)
            warnings = [str(v) for k, v in result.details if k == "Warning"]
            for directory in leftovers:
                self.assertTrue(any(str(directory) in w for w in warnings))
            self.assertFalse((root / f".{dataset.name}.jira-base.lock").exists())

    def test_search_cleanup_warning_preserves_original_failure(self) -> None:
        """A failed publication still reports its error and the cleanup path."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config = root / "config.json"
            config.touch(mode=0o600)
            values = {"base_url": "https://jira.example.test", "pat": "mock-pat"}
            config.write_text(json.dumps(values), encoding="utf-8")
            context = RuntimeContext(root, SKILL_ROOT / "schemas", config)
            stderr = io.StringIO()
            with (
                contextlib.redirect_stderr(stderr),
                patch.object(
                    HttpTransport,
                    "request_json",
                    return_value={"total": 0, "issues": []},
                ),
                patch.object(
                    DatasetWorkspace,
                    "commit_new",
                    side_effect=DatasetError("publish failed"),
                ),
                patch("os.rmdir", side_effect=PermissionError("busy")),
            ):
                code = main(["search", "--jql", "project = ABC"], context=context)

            self.assertEqual(code, 1)
            self.assertIn("Status: failed", stderr.getvalue())
            self.assertIn("publish failed", stderr.getvalue())
            self.assertIn("Warning:", stderr.getvalue())
            self.assertIn(str(next((root / ".out").iterdir())), stderr.getvalue())

    def test_retry_failure_before_writing_preserves_dataset_and_removes_lock(self) -> None:
        """A handled failure during staging must not leave an update lock."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_issue = True
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            assert created.path is not None
            original_manifest = (created.path / "manifest.json").read_bytes()

            with (
                patch.object(
                    service._collector, "collect", side_effect=DatasetError("staging failed")
                ),
                self.assertRaisesRegex(DatasetError, "^staging failed$"),
            ):
                service.retry(created.path)

            self.assertEqual(
                (created.path / "manifest.json").read_bytes(),
                original_manifest,
            )
            self.assertEqual(list(output_root.iterdir()), [created.path])

    def test_retry_lock_blocks_concurrent_refresh(self) -> None:
        """A refresh must not read a dataset while retry owns its lock."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir)
            client = LifecycleClient()
            client.fail_issue = True
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            dataset = created.path
            assert dataset is not None
            client.fail_issue = False
            original_get_issue = client.get_issue
            contender = build_service(output_root, client)

            def get_issue(issue_key: str) -> dict[str, object]:
                with (
                    patch.object(contender._workspace, "validate_dataset") as validate,
                    self.assertRaisesRegex(DatasetError, "existing lock"),
                ):
                    contender.refresh(dataset)
                validate.assert_not_called()
                return original_get_issue(issue_key)

            with patch.object(client, "get_issue", side_effect=get_issue):
                result = service.retry(dataset)

            self.assertEqual(result.exit_code, 0)
            self.assertEqual(client.search_calls, 1)
            self.assertEqual(list(output_root.iterdir()), [dataset])

    def test_abrupt_exit_during_retry_blocks_later_commands(self) -> None:
        """An abrupt process exit after a write leaves a lock both commands respect."""

        with tempfile.TemporaryDirectory() as temp_dir:
            output_root = Path(temp_dir).resolve()
            client = LifecycleClient()
            client.fail_issue = True
            service = build_service(output_root, client)
            created = service.search(
                "project = ABC",
                output_root=output_root,
                page_size=10,
                download_attachments=False,
            )
            dataset = created.path
            assert dataset is not None
            manifest_path = dataset / "manifest.json"
            original_manifest = manifest_path.read_bytes()
            child_code = """
import os
import sys
from pathlib import Path
from unittest.mock import patch
from test_dataset_lifecycle import LifecycleClient, build_service

dataset = Path(sys.argv[1])
service = build_service(dataset.parent, LifecycleClient())
write_json = service._workspace.write_json

def write_and_exit(path, payload):
    write_json(path, payload)
    if path == dataset / 'issues' / 'ABC-1.json':
        os._exit(23)

with patch.object(service._workspace, 'write_json', side_effect=write_and_exit):
    service.retry(dataset)
"""
            child = subprocess.run(
                [sys.executable, "-B", "-c", child_code, str(dataset)],
                cwd=Path(__file__).resolve().parent,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(child.returncode, 23, child.stderr)
            lock_path = output_root / f".{dataset.name}.jira-base.lock"
            bundle = dataset / "issues/ABC-1.json"
            staged_bundle = bundle.read_bytes()
            self.assertTrue(lock_path.is_file())
            self.assertEqual(manifest_path.read_bytes(), original_manifest)

            config_path = output_root / "config.json"
            config_path.touch(mode=0o600)
            config_path.write_text(
                json.dumps(
                    {
                        "base_url": "https://jira.example.test",
                        "pat": "mock-jira-token",
                        "output_root": str(output_root),
                    }
                ),
                encoding="utf-8",
            )
            context = RuntimeContext(SKILL_ROOT, SKILL_ROOT / "schemas", config_path)
            for command in ("refresh", "retry"):
                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    self.subTest(command=command),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                    patch.object(DatasetWorkspace, "validate_dataset") as validate,
                    patch.object(HttpTransport, "request_json") as request,
                ):
                    exit_code = main(
                        [command, "--dataset-dir", dataset.name], context=context
                    )
                    self.assertEqual(exit_code, 1)
                    validate.assert_not_called()
                    request.assert_not_called()
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertIn("Status: failed", stderr.getvalue())
                    self.assertIn(str(dataset), stderr.getvalue())
                    self.assertIn(str(lock_path), stderr.getvalue())
                    self.assertIn("interrupted", stderr.getvalue())
                    self.assertTrue(lock_path.is_file())
                    self.assertEqual(manifest_path.read_bytes(), original_manifest)
                    self.assertEqual(bundle.read_bytes(), staged_bundle)


if __name__ == "__main__":
    unittest.main()