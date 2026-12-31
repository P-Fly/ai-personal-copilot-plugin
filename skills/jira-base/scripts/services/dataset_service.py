"""Search, refresh, and retry lifecycle orchestration."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from errors import DatasetError, JiraBaseOpsError, SchemaError, redact_sensitive_message
from models import (
    CollectionSettings,
    CommandResult,
    FailureRecord,
    IssueCollectionResult,
    RuntimeConfig,
    SelectionSnapshot,
    warning_details,
)
from paths import issue_bundle_relative_path, require_safe_identifier
from schema_validation import SchemaValidator
from services.attachment_downloader import AttachmentBudget
from services.dataset_workspace import DatasetUpdate, DatasetWorkspace
from services.http_transport import HttpTransport
from services.issue_collector import IssueCollector
from services.jira_client import JiraClient
from time_utils import compact_utc, format_utc, utc_now


class DatasetService:
    """Build and publish application-neutral Jira datasets."""

    def __init__(
        self,
        config: RuntimeConfig,
        client: JiraClient,
        collector: IssueCollector,
        workspace: DatasetWorkspace,
        *,
        now: Callable[[], datetime] = utc_now,
        opaque_id: Callable[[], str] = lambda: secrets.token_hex(16),
    ) -> None:
        self._config = config
        self._client = client
        self._collector = collector
        self._workspace = workspace
        self._now = now
        self._opaque_id = opaque_id

    @classmethod
    def build(cls, config: RuntimeConfig, schema_dir: Path) -> "DatasetService":
        """Build the production service graph."""

        transport = HttpTransport(config)
        client = JiraClient(transport)
        return cls(
            config,
            client,
            IssueCollector(client),
            DatasetWorkspace(SchemaValidator(schema_dir)),
        )

    def search(
        self,
        jql: str,
        *,
        output_root: Path,
        page_size: int,
        download_attachments: bool,
    ) -> CommandResult:
        """Create and atomically publish one new Jira dataset."""

        event_time = self._now()
        dataset_id = self._new_dataset_id(event_time)
        destination = output_root / f"dataset_{dataset_id.replace('-', '_')}"
        candidate = self._workspace.create_empty_candidate(output_root)
        settings = self._settings(page_size, download_attachments)
        event_timestamp = format_utc(event_time)
        commit_warning: str | None = None
        try:
            selection = self._client.search_all(jql, page_size)
            manifest = self._collect_manifest(
                candidate,
                dataset_id=dataset_id,
                created_at=event_timestamp,
                jql=jql,
                settings=settings,
                selection=selection,
            )
            self._workspace.write_json(candidate / "manifest.json", manifest)
            self._workspace.validate_dataset(candidate)
            commit_warning = self._workspace.commit_new(candidate, destination)
        except Exception as error:
            warning = self._workspace.discard(candidate)
            if warning is not None:
                if isinstance(error, JiraBaseOpsError):
                    error.warnings.append(warning)
                else:
                    error.add_note(redact_sensitive_message(warning, self._config.pat))
            raise
        return self._result_from_manifest(
            manifest,
            path=destination,
            success_message="Jira dataset created.",
            incomplete_message="Jira dataset created with explicit incomplete results.",
            details=warning_details(self._config.pat, commit_warning),
        )

    def refresh(self, dataset_root: Path) -> CommandResult:
        """Re-run saved JQL and update the dataset at its original path."""

        with self._workspace.lock_dataset(dataset_root) as update:
            manifest = self._refresh_locked(dataset_root, update)
        return self._result_from_manifest(
            manifest,
            path=dataset_root,
            success_message="Jira dataset refreshed.",
            incomplete_message="Jira dataset refreshed with explicit incomplete results.",
            details=warning_details(self._config.pat, *update.warnings),
        )

    def _refresh_locked(
        self, dataset_root: Path, update: DatasetUpdate
    ) -> dict[str, object]:
        manifest = self._workspace.validate_dataset(dataset_root)
        generation = manifest["refresh_generation"]
        assert isinstance(generation, int)
        jql, settings = self._saved_contract(manifest)
        event_timestamp = format_utc(self._now())
        selection = self._client.search_all(jql, settings.page_size)
        if selection.failures:
            reason = self._failure_dict(selection.failures[0])["message"]
            raise DatasetError(f"Refresh stopped: JQL selection failed. {reason}")

        issue_keys = [
            require_safe_identifier(issue.get("key"), subject="issue key")
            for issue in selection.issues
        ]
        selected = set(issue_keys)
        if (
            len(selected) != len(issue_keys)
            or len(selected) != selection.reported_total
        ):
            raise DatasetError("Refresh stopped: inconsistent JQL issue count or keys.")

        issues = manifest["issues"]
        assert isinstance(issues, dict)
        for issue_key in issues.keys() - selected:
            entry = issues.pop(issue_key)
            if entry["path"] is not None:
                update.writes_started = True
                self._workspace.remove_issue(dataset_root, issue_key)

        manifest["refresh_generation"] = generation + 1
        manifest["refreshed_at"] = event_timestamp
        manifest["updated_at"] = event_timestamp
        manifest["selection_result"] = {
            "reported_total": selection.reported_total,
            "fetched_issue_count": len(issue_keys),
            "consistent": True,
        }
        manifest["selection_failures"] = []
        return self._update_issues(dataset_root, update, manifest, settings, issue_keys)

    def retry(self, dataset_root: Path) -> CommandResult:
        """Retry only partial and failed issue entries without re-running JQL."""

        with self._workspace.lock_dataset(dataset_root) as update:
            manifest = self._retry_locked(dataset_root, update)
        details = warning_details(self._config.pat, *update.warnings)
        if manifest is None:
            return CommandResult.success(
                "No partial or failed issue entries require retry.",
                path=dataset_root,
                details=details,
            )
        return self._result_from_manifest(
            manifest,
            path=dataset_root,
            success_message="Eligible Jira issue entries retried successfully.",
            incomplete_message="Jira dataset updated with incomplete retry results.",
            details=details,
        )

    def _retry_locked(
        self, dataset_root: Path, update: DatasetUpdate
    ) -> dict[str, object] | None:
        manifest = self._workspace.validate_dataset(dataset_root)
        _, settings = self._saved_contract(manifest)
        raw_issues = manifest["issues"]
        assert isinstance(raw_issues, dict)
        eligible_keys = [
            issue_key
            for issue_key, entry in raw_issues.items()
            if isinstance(entry, dict) and entry.get("status") in {"partial", "failed"}
        ]
        if not eligible_keys:
            return None

        manifest["updated_at"] = format_utc(self._now())
        manifest["selection_failures"] = self._redact_failure_payloads(
            manifest["selection_failures"]
        )
        return self._update_issues(
            dataset_root, update, manifest, settings, eligible_keys
        )

    def _update_issues(
        self,
        dataset_root: Path,
        update: DatasetUpdate,
        manifest: dict[str, object],
        settings: CollectionSettings,
        issue_keys: list[str],
    ) -> dict[str, object]:
        """Stage one issue at a time and commit only complete replacements."""

        dataset_id = manifest["dataset_id"]
        raw_issues = manifest["issues"]
        selection_result = manifest["selection_result"]
        assert isinstance(dataset_id, str)
        assert isinstance(raw_issues, dict)
        assert isinstance(selection_result, dict)
        issues = {
            str(issue_key): self._redact_issue_entry(entry)
            for issue_key, entry in raw_issues.items()
            if isinstance(entry, dict)
        }
        used = self._attachment_bytes(dataset_root)
        for issue_key in issue_keys:
            # Only a successful replacement can release the old attachment allowance.
            budget = AttachmentBudget(
                settings.max_total_attachment_bytes,
                used=used - self._issue_attachment_bytes(dataset_root, issue_key),
            )
            attempt_root = self._workspace.create_empty_candidate(dataset_root.parent)
            try:
                result = self._collector.collect(
                    issue_key,
                    dataset_id,
                    settings,
                    attempt_root,
                    budget,
                )
                issues[issue_key] = self._apply_issue_update(
                    dataset_root,
                    attempt_root,
                    manifest,
                    issue_key,
                    result,
                    issues.get(issue_key),
                    update,
                )
                if issues[issue_key]["status"] == "success":
                    used = budget.used
            finally:
                warning = self._workspace.discard(attempt_root)
                if warning is not None:
                    update.warnings.append(warning)

        manifest["issues"] = issues
        manifest["summary"] = self._summary(
            issues, selection_consistent=bool(selection_result["consistent"])
        )
        self._synchronize_bundle_failures(dataset_root, issues, update)
        update.writes_started = True
        self._workspace.write_json(dataset_root / "manifest.json", manifest)
        return self._workspace.validate_dataset(dataset_root)

    def _collect_manifest(
        self,
        candidate: Path,
        *,
        dataset_id: str,
        created_at: str,
        jql: str,
        settings: CollectionSettings,
        selection: SelectionSnapshot,
    ) -> dict[str, object]:
        """Build a new search dataset, including any readable partial facts."""

        issues: dict[str, dict[str, object]] = {}
        selection_failures = list(selection.failures)
        budget = AttachmentBudget(settings.max_total_attachment_bytes)
        for raw_issue in selection.issues:
            raw_key = raw_issue.get("key")
            try:
                issue_key = require_safe_identifier(raw_key, subject="issue key")
            except DatasetError as error:
                selection_failures.append(
                    FailureRecord(
                        scope="selection",
                        operation="normalize_issue_key",
                        message=str(error),
                        occurred_at=format_utc(self._now()),
                    )
                )
                continue
            result = self._collector.collect(
                issue_key,
                dataset_id,
                settings,
                candidate,
                budget,
            )
            failure_payloads = self._failure_dicts(result.failures)
            issues[issue_key] = self._index_entry(result, failure_payloads)
            if result.bundle is not None:
                result.bundle["failures"] = failure_payloads
                self._workspace.write_json(
                    candidate / issue_bundle_relative_path(issue_key),
                    result.bundle,
                )

        selection_consistent = (
            selection.consistent
            and not selection_failures
            and selection.reported_total == len(issues)
        )
        return {
            "schema_version": "1.0",
            "dataset_id": dataset_id,
            "created_at": created_at,
            "updated_at": created_at,
            "refreshed_at": None,
            "refresh_generation": 0,
            "summary": self._summary(
                issues,
                selection_consistent=selection_consistent,
            ),
            "selection": {"jql": jql},
            "selection_result": {
                "reported_total": selection.reported_total,
                "fetched_issue_count": len(issues),
                "consistent": selection_consistent,
            },
            "collection": settings.to_dict(),
            "issues": issues,
            "selection_failures": [
                self._failure_dict(failure) for failure in selection_failures
            ],
        }

    @staticmethod
    def _index_entry(
        result: IssueCollectionResult,
        failures: list[dict[str, object]],
    ) -> dict[str, object]:
        return {
            "status": result.status,
            "path": issue_bundle_relative_path(result.issue_key).as_posix()
            if result.bundle is not None
            else None,
            "failures": failures,
        }

    def _failure_dict(self, failure: FailureRecord) -> dict[str, object]:
        """Return one persisted failure without the configured PAT."""

        payload = self._redact_failure_payload(failure.to_dict())
        payload["message"] = redact_sensitive_message(
            failure.complete_message,
            self._config.pat,
        )
        return payload

    def _redact_failure_payload(
        self,
        failure: dict[str, object],
    ) -> dict[str, object]:
        """Copy one validated failure payload without the current PAT."""

        payload = dict(failure)
        message = payload["message"]
        assert isinstance(message, str)
        payload["message"] = redact_sensitive_message(message, self._config.pat)
        return payload

    def _redact_failure_payloads(
        self,
        failures: object,
    ) -> list[dict[str, object]]:
        """Copy validated persisted failures without the current PAT."""

        assert isinstance(failures, list)
        return [
            self._redact_failure_payload(failure)
            for failure in failures
            if isinstance(failure, dict)
        ]

    def _redact_issue_entry(
        self,
        entry: dict[str, object],
    ) -> dict[str, object]:
        """Copy one validated issue index entry with redacted failures."""

        redacted = dict(entry)
        redacted["failures"] = self._redact_failure_payloads(entry["failures"])
        return redacted

    def _failure_dicts(
        self,
        failures: tuple[FailureRecord, ...],
    ) -> list[dict[str, object]]:
        """Return persisted forms for one collection's failures."""

        return [self._failure_dict(failure) for failure in failures]

    def _synchronize_bundle_failures(
        self,
        dataset_root: Path,
        issues: dict[str, dict[str, object]],
        update: DatasetUpdate,
    ) -> None:
        """Keep bundle failures equal to redacted manifest index failures."""

        for issue_key, entry in issues.items():
            if entry["status"] != "partial":
                continue
            bundle = self._workspace.read_issue_bundle(dataset_root, issue_key)
            if bundle["failures"] == entry["failures"]:
                continue
            bundle["failures"] = entry["failures"]
            update.writes_started = True
            self._workspace.write_json(
                dataset_root / issue_bundle_relative_path(issue_key),
                bundle,
            )

    @staticmethod
    def _summary(
        issues: dict[str, dict[str, object]],
        *,
        selection_consistent: bool,
    ) -> dict[str, object]:
        counts = {
            status: sum(entry.get("status") == status for entry in issues.values())
            for status in ("success", "partial", "failed", "not_found")
        }
        return {
            "selected": len(issues),
            **counts,
            "complete": selection_consistent
            and counts["partial"] == 0
            and counts["failed"] == 0
            and counts["not_found"] == 0,
        }

    def _settings(
        self,
        page_size: int,
        download_attachments: bool,
    ) -> CollectionSettings:
        return CollectionSettings(
            download_attachments=download_attachments,
            page_size=page_size,
            max_attachment_bytes=self._config.max_attachment_bytes,
            max_total_attachment_bytes=self._config.max_total_attachment_bytes,
        )

    @staticmethod
    def _saved_contract(
        manifest: dict[str, object],
    ) -> tuple[str, CollectionSettings]:
        selection = manifest["selection"]
        collection = manifest["collection"]
        assert isinstance(selection, dict)
        assert isinstance(collection, dict)
        return str(selection["jql"]), CollectionSettings(
            download_attachments=bool(collection["download_attachments"]),
            page_size=int(collection["page_size"]),
            max_attachment_bytes=int(collection["max_attachment_bytes"]),
            max_total_attachment_bytes=int(collection["max_total_attachment_bytes"]),
        )

    def _new_dataset_id(self, event_time: datetime) -> str:
        """Return a fresh ID, retrying only when the opaque source is empty."""

        opaque = self._opaque_id()
        if not opaque:
            raise DatasetError("Dataset opaque ID source returned an empty value.")
        return f"{compact_utc(event_time)}-{opaque}"

    @staticmethod
    def _result_from_manifest(
        manifest: dict[str, object],
        *,
        path: Path,
        success_message: str,
        incomplete_message: str,
        details: tuple[tuple[str, object], ...] = (),
    ) -> CommandResult:
        summary = manifest["summary"]
        assert isinstance(summary, dict)
        if summary["complete"]:
            return CommandResult.success(success_message, path=path, details=details)
        return CommandResult.incomplete(
            incomplete_message,
            path=path,
            details=details,
        )

    def _apply_issue_update(
        self,
        dataset_root: Path,
        attempt_root: Path,
        manifest: dict[str, object],
        issue_key: str,
        result: IssueCollectionResult,
        prior: dict[str, object] | None,
        update: DatasetUpdate,
    ) -> dict[str, object]:
        """Replace all facts together or keep the prior bundle with new failures."""

        failures = result.failures
        if result.status == "success":
            assert result.bundle is not None
            try:
                self._workspace.validate_issue_bundle(
                    attempt_root, manifest, issue_key, result.bundle, []
                )
            except SchemaError as error:
                failures = (
                    FailureRecord(
                        scope="issue",
                        operation="validate_issue_bundle",
                        message=str(error),
                        occurred_at=format_utc(self._now()),
                    ),
                )
            else:
                update.writes_started = True
                self._workspace.replace_directory(
                    attempt_root / "attachments" / issue_key,
                    dataset_root / "attachments" / issue_key,
                )
                self._workspace.write_json(
                    dataset_root / issue_bundle_relative_path(issue_key),
                    result.bundle,
                )
                return self._index_entry(result, [])

        prior_path = prior["path"] if prior is not None else None
        status = "not_found" if result.status == "not_found" else "failed"
        return {
            "status": "partial" if prior_path is not None else status,
            "path": prior_path,
            "failures": self._failure_dicts(failures),
        }

    @staticmethod
    def _attachment_bytes(root: Path) -> int:
        attachments = root / "attachments"
        if not attachments.is_dir():
            return 0
        try:
            return sum(
                path.stat().st_size
                for path in attachments.rglob("*")
                if path.is_file() and not path.is_symlink()
            )
        except OSError as error:
            raise DatasetError("Unable to inspect dataset attachments.") from error

    @staticmethod
    def _issue_attachment_bytes(root: Path, issue_key: str) -> int:
        attachments = root / "attachments" / issue_key
        if not attachments.is_dir():
            return 0
        try:
            return sum(
                path.stat().st_size
                for path in attachments.rglob("*")
                if path.is_file() and not path.is_symlink()
            )
        except OSError as error:
            raise DatasetError(
                "Unable to inspect issue attachments."
            ) from error