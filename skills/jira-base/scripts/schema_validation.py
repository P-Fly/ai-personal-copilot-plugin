"""Draft 2020-12 validation for jira-base public datasets."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from errors import SchemaError
from paths import issue_bundle_relative_path, resolve_local_path


SCHEMA_FILES = (
    "common.schema.json",
    "manifest.schema.json",
    "issue-bundle.schema.json",
)


def _is_utc_timestamp(value: object) -> bool:
    """Check the dataset's UTC date-time format without rewriting fractional digits."""

    if not isinstance(value, str):
        return True
    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z", value, re.ASCII
    ):
        return False
    datetime.fromisoformat(value)
    return True


class SchemaValidator:
    """Load bundled schemas once and validate public JSON documents."""

    def __init__(self, schema_dir: Path) -> None:
        try:
            from jsonschema import Draft202012Validator, FormatChecker
            from referencing import Registry, Resource
        except ImportError as error:
            raise SchemaError(
                "Dataset validation dependencies are missing; run uv sync --locked for jira-base."
            ) from error

        schemas = {
            name: self._load_schema(schema_dir / name)
            for name in SCHEMA_FILES
        }
        try:
            registry = Registry().with_resources(
                (schema["$id"], Resource.from_contents(schema))
                for schema in schemas.values()
            )
            for schema in schemas.values():
                Draft202012Validator.check_schema(schema)
        except Exception as error:
            raise SchemaError("Invalid bundled JSON Schema.") from error

        format_checker = FormatChecker()
        format_checker.checks("date-time", raises=ValueError)(_is_utc_timestamp)
        self._manifest_validator: Any = Draft202012Validator(
            schemas["manifest.schema.json"],
            registry=registry,
            format_checker=format_checker,
        )
        self._bundle_validator: Any = Draft202012Validator(
            schemas["issue-bundle.schema.json"],
            registry=registry,
            format_checker=format_checker,
        )

    @staticmethod
    def _load_schema(path: Path) -> dict[str, object]:
        """Load one required schema object."""

        path = path.absolute()
        try:
            local_path = resolve_local_path(path, base=path.parent)
            payload = json.loads(local_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise SchemaError(
                f"Unable to load bundled schema {path.name}."
            ) from error
        if not isinstance(payload, dict) or not isinstance(payload.get("$id"), str):
            raise SchemaError(
                f"Bundled schema {path.name} must be an object with a string $id."
            )
        return payload

    def validate_manifest(self, manifest: object) -> None:
        """Validate manifest schema and runtime-only invariants."""

        self._validate(self._manifest_validator, manifest, subject="manifest")
        assert isinstance(manifest, dict)
        self._validate_manifest_invariants(manifest)

    def validate_issue_bundle(self, bundle: object) -> None:
        """Validate one aggregate issue bundle."""

        self._validate(self._bundle_validator, bundle, subject="issue bundle")

    @staticmethod
    def _validate(validator: Any, value: object, *, subject: str) -> None:
        """Raise one stable error for the first validation failure."""

        errors = sorted(validator.iter_errors(value), key=lambda error: list(error.path))
        if not errors:
            return
        error = errors[0]
        schema_path = list(error.absolute_schema_path)
        location_parts = [
            part
            for index, part in enumerate(schema_path)
            if isinstance(part, str)
            and index > 0
            and schema_path[index - 1] == "properties"
        ]
        location = ".".join(location_parts) or "<root>"
        if (
            error.validator == "required"
            and isinstance(error.validator_value, list)
            and isinstance(error.instance, dict)
        ):
            missing = sorted(set(error.validator_value) - set(error.instance))
            detail = "missing required field(s): " + ", ".join(missing)
        else:
            detail = f"failed {error.validator!r} validation"
        raise SchemaError(
            f"Invalid {subject} at {location}: {detail}."
        )

    @staticmethod
    def _validate_manifest_invariants(manifest: dict[str, object]) -> None:
        """Validate counters and key/path relations beyond JSON Schema."""

        summary = manifest["summary"]
        issues = manifest["issues"]
        selection_result = manifest["selection_result"]
        assert isinstance(summary, dict)
        assert isinstance(issues, dict)
        assert isinstance(selection_result, dict)

        # JSON Schema's integer type also accepts integral floats such as 0.0.
        if not isinstance(manifest["refresh_generation"], int):
            raise SchemaError("Manifest refresh_generation must be a JSON integer.")

        selected = summary["selected"]
        status_total = sum(
            int(summary[name])
            for name in ("success", "partial", "failed", "not_found")
        )
        if selected != len(issues) or selected != status_total:
            raise SchemaError(
                "Manifest summary.selected must equal the issue index size and status total."
            )

        for status in ("success", "partial", "failed", "not_found"):
            actual_count = sum(
                isinstance(entry, dict) and entry.get("status") == status
                for entry in issues.values()
            )
            if summary[status] != actual_count:
                raise SchemaError(
                    f"Manifest summary.{status} must equal the number of "
                    f"{status} issue entries."
                )

        for issue_key, raw_entry in issues.items():
            assert isinstance(issue_key, str)
            assert isinstance(raw_entry, dict)
            expected_path = issue_bundle_relative_path(issue_key).as_posix()
            path = raw_entry["path"]
            if path is not None and path != expected_path:
                raise SchemaError("Manifest issue path does not match its issue key.")

        fetched_count = selection_result["fetched_issue_count"]
        if fetched_count != len(issues):
            raise SchemaError(
                "selection_result.fetched_issue_count must equal the issue index size."
            )
        if selection_result["consistent"]:
            reported_total = selection_result["reported_total"]
            if reported_total != fetched_count:
                raise SchemaError(
                    "A consistent selection must reconcile reported_total and "
                    "fetched_issue_count."
                )

        selection_failures = manifest["selection_failures"]
        assert isinstance(selection_failures, list)
        expected_complete = (
            selection_result["consistent"]
            and not selection_failures
            and all(
                isinstance(entry, dict) and entry.get("status") == "success"
                for entry in issues.values()
            )
        )
        if summary["complete"] != expected_complete:
            raise SchemaError(
                "Manifest summary.complete must equal the derived dataset completeness."
            )