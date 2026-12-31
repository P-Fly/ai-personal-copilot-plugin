"""Tests for Draft 2020-12 dataset validation."""

from __future__ import annotations

import copy
import builtins
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
SKILL_ROOT = SCRIPTS_ROOT.parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from errors import SchemaError  # noqa: E402
from schema_validation import SchemaValidator  # noqa: E402


def load_document_examples() -> tuple[dict[str, object], dict[str, object]]:
    """Load the normative human-readable manifest and bundle examples."""

    document = (SKILL_ROOT / "references/dataset-schema.md").read_text(
        encoding="utf-8"
    )
    blocks = re.findall(r"```json\n(.*?)\n```", document, re.DOTALL)
    manifest, bundle = (json.loads(block) for block in blocks)
    return manifest, bundle


class SchemaValidationTests(unittest.TestCase):
    """Verify bundled references and runtime-only invariants."""

    def setUp(self) -> None:
        self.validator = SchemaValidator(SKILL_ROOT / "schemas")

    def test_validates_documented_examples(self) -> None:
        """Both public JSON examples must remain executable contracts."""

        manifest, bundle = load_document_examples()
        self.validator.validate_manifest(manifest)
        self.validator.validate_issue_bundle(bundle)

    def test_validates_utc_timestamps_without_losing_fractional_precision(self) -> None:
        """Both schemas must check actual dates and times, not only the Z suffix."""

        manifest, bundle = load_document_examples()
        for timestamp in (
            "not-a-timeZ",
            "2026-02-30T09:30:00Z",
            "2026-08-25T24:00:00Z",
            "2026-08-25T09:30Z",
            "2026-08-25T09:30:00+00:00",
        ):
            with self.subTest(timestamp=timestamp):
                manifest["updated_at"] = timestamp
                bundle["collected_at"] = timestamp
                with self.assertRaises(SchemaError):
                    self.validator.validate_manifest(manifest)
                with self.assertRaises(SchemaError):
                    self.validator.validate_issue_bundle(bundle)

        precise = "2024-02-29T23:59:59.123456789012345678Z"
        bundle["collected_at"] = precise
        self.validator.validate_issue_bundle(bundle)
        self.assertEqual(bundle["collected_at"], precise)

    def test_rejects_summary_count_mismatch(self) -> None:
        """Runtime validation should enforce cross-field counter equality."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        summary = invalid["summary"]
        assert isinstance(summary, dict)
        summary["selected"] = 3

        with self.assertRaisesRegex(SchemaError, "summary.selected"):
            self.validator.validate_manifest(invalid)

    def test_rejects_status_counts_that_do_not_match_issue_entries(self) -> None:
        """Equal totals must not hide incorrect per-status summary counts."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        summary = invalid["summary"]
        assert isinstance(summary, dict)
        summary["success"], summary["partial"] = (
            summary["partial"],
            summary["success"],
        )

        with self.assertRaisesRegex(SchemaError, "summary.success"):
            self.validator.validate_manifest(invalid)

    def test_rejects_false_complete_for_derived_complete_dataset(self) -> None:
        """A complete dataset must not retain a false completeness flag."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        issues = invalid["issues"]
        summary = invalid["summary"]
        selection_result = invalid["selection_result"]
        assert isinstance(issues, dict)
        assert isinstance(summary, dict)
        assert isinstance(selection_result, dict)
        issues.pop("ABC-456")
        summary.update(
            {
                "selected": 1,
                "success": 1,
                "partial": 0,
                "failed": 0,
                "not_found": 0,
                "complete": False,
            }
        )
        selection_result.update(
            {"reported_total": 1, "fetched_issue_count": 1, "consistent": True}
        )

        with self.assertRaisesRegex(SchemaError, "derived dataset completeness"):
            self.validator.validate_manifest(invalid)

    def test_rejects_issue_path_mismatch(self) -> None:
        """An index path must correspond to its containing issue key."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        issues = invalid["issues"]
        assert isinstance(issues, dict)
        entry = issues["ABC-123"]
        assert isinstance(entry, dict)
        entry["path"] = "issues/OTHER-1.json"

        with self.assertRaisesRegex(SchemaError, "does not match"):
            self.validator.validate_manifest(invalid)

    def test_rejects_success_entry_with_failures(self) -> None:
        """A successful issue index entry must not carry failure records."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        issues = invalid["issues"]
        assert isinstance(issues, dict)
        entry = issues["ABC-123"]
        assert isinstance(entry, dict)
        entry["failures"] = [
            {
                "scope": "issue",
                "operation": "get_issue",
                "message": "unexpected",
                "occurred_at": "2026-08-25T09:30:00Z",
            }
        ]

        with self.assertRaisesRegex(SchemaError, "failures"):
            self.validator.validate_manifest(invalid)

    def test_rejects_multiline_failure_message(self) -> None:
        """Stored failure messages must follow the single-line contract."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        issues = invalid["issues"]
        assert isinstance(issues, dict)
        entry = issues["ABC-456"]
        assert isinstance(entry, dict)
        failures = entry["failures"]
        assert isinstance(failures, list)
        failures[0]["message"] = "line one\nline two"

        with self.assertRaisesRegex(SchemaError, "message"):
            self.validator.validate_manifest(invalid)

    def test_rejects_oversized_failure_messages(self) -> None:
        """Persisted issue and selection failures must share the public limit."""

        manifest, bundle = load_document_examples()
        invalid_bundle = copy.deepcopy(bundle)
        invalid_bundle["failures"] = [
            {
                "scope": "issue",
                "operation": "get_issue",
                "message": "x" * 4097,
                "occurred_at": "2026-08-25T09:30:00Z",
            }
        ]
        with self.assertRaisesRegex(SchemaError, "message"):
            self.validator.validate_issue_bundle(invalid_bundle)

        invalid_manifest = copy.deepcopy(manifest)
        invalid_manifest["selection_result"]["consistent"] = False
        invalid_manifest["selection_failures"] = [
            {
                "scope": "selection",
                "operation": "search_page",
                "message": "x" * 4097,
                "occurred_at": "2026-08-25T09:30:00Z",
            }
        ]
        with self.assertRaisesRegex(SchemaError, "message"):
            self.validator.validate_manifest(invalid_manifest)

    def test_required_error_does_not_expose_dynamic_object_key(self) -> None:
        """Schema diagnostics may name schema fields but not instance keys."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        issues = invalid["issues"]
        assert isinstance(issues, dict)
        entry = issues.pop("ABC-456")
        assert isinstance(entry, dict)
        entry.pop("path")
        issues["secret"] = entry

        with self.assertRaises(SchemaError) as error:
            self.validator.validate_manifest(invalid)

        self.assertIn("missing required field(s): path", str(error.exception))
        self.assertNotIn("secret", str(error.exception))

    def test_downloaded_attachment_requires_known_size(self) -> None:
        """A downloaded binary cannot be verified without an integer size."""

        _, bundle = load_document_examples()
        invalid = copy.deepcopy(bundle)
        invalid["attachments"] = [
            {
                "attachment_id": "1",
                "filename": "a.bin",
                "mime_type": "application/octet-stream",
                "size_bytes": None,
                "created_at": None,
                "author": None,
                "download": {
                    "status": "downloaded",
                    "path": "attachments/ABC-123/1",
                    "sha256": "0" * 64,
                    "collected_at": "2026-08-25T09:30:00Z",
                },
                "source": {
                    "api": "/rest/api/2/attachment/1",
                    "collected_at": "2026-08-25T09:30:00Z",
                    "raw": {},
                },
            }
        ]

        with self.assertRaisesRegex(SchemaError, "size_bytes"):
            self.validator.validate_issue_bundle(invalid)

    def test_rejects_unsupported_manifest_schema_version(self) -> None:
        """Datasets from an unknown schema version must fail before use."""

        manifest, _ = load_document_examples()
        invalid = copy.deepcopy(manifest)
        invalid["schema_version"] = "2.0"

        with self.assertRaisesRegex(SchemaError, "schema_version"):
            self.validator.validate_manifest(invalid)

    def test_missing_required_schema_fails_validator_startup(self) -> None:
        """A missing bundled schema must not degrade to partial validation."""

        with tempfile.TemporaryDirectory() as temp_dir:
            schema_dir = Path(temp_dir)
            for name in ("common.schema.json", "manifest.schema.json"):
                shutil.copy2(SKILL_ROOT / "schemas" / name, schema_dir / name)

            with self.assertRaisesRegex(SchemaError, "issue-bundle.schema.json"):
                SchemaValidator(schema_dir)

    def test_schema_load_error_does_not_expose_os_details(self) -> None:
        """Bundled schema IO failures must not reveal errno or dynamic paths."""

        with patch(
            "pathlib.Path.read_text",
            side_effect=OSError(2, "missing", "/tmp/2.schema.json"),
        ):
            with self.assertRaises(SchemaError) as error:
                SchemaValidator(SKILL_ROOT / "schemas")

        self.assertEqual(
            str(error.exception),
            "Unable to load bundled schema common.schema.json.",
        )

    def test_missing_jsonschema_dependency_fails_validator_startup(self) -> None:
        """Runtime validation must not silently continue without jsonschema."""

        real_import = builtins.__import__

        def import_without_jsonschema(name: str, *args: object, **kwargs: object) -> object:
            if name == "jsonschema":
                raise ImportError("jsonschema unavailable")
            return real_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=import_without_jsonschema):
            with self.assertRaisesRegex(SchemaError, "uv sync --locked"):
                SchemaValidator(SKILL_ROOT / "schemas")


if __name__ == "__main__":
    unittest.main()