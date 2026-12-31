"""Tests for stable Jira response normalization."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from normalizers import normalize_change_item, normalize_timestamp  # noqa: E402


def change_item(**overrides: object) -> dict[str, object]:
    """Build one representative Jira changelog item."""

    item: dict[str, object] = {
        "field": "status",
        "fieldId": "status",
        "from": "1",
        "fromString": "Open",
        "to": "2",
        "toString": "Done",
    }
    item.update(overrides)
    return item


class ChangeItemNormalizerTests(unittest.TestCase):
    """Verify Jira changelog field identifier compatibility."""

    def test_missing_field_id_is_normalized_to_null(self) -> None:
        """Jira Server may omit the platform-specific field ID."""

        item = change_item()
        del item["fieldId"]

        normalized = normalize_change_item(item)

        self.assertIsNone(normalized["field_id"])

    def test_null_field_id_is_preserved(self) -> None:
        """An explicit source null must remain null."""

        normalized = normalize_change_item(change_item(fieldId=None))

        self.assertIsNone(normalized["field_id"])

    def test_string_field_id_is_preserved(self) -> None:
        """An available Jira field ID must remain unchanged."""

        normalized = normalize_change_item(change_item(fieldId="status"))

        self.assertEqual(normalized["field_id"], "status")

    def test_invalid_field_id_is_rejected(self) -> None:
        """An available malformed field ID must remain a failure."""

        with self.assertRaisesRegex(
            ValueError,
            r"history item\.fieldId must be a string or null\.",
        ):
            normalize_change_item(change_item(fieldId=1))


class TimestampNormalizerTests(unittest.TestCase):
    """Verify exact source precision independently of datetime microseconds."""

    def test_preserves_fractional_seconds_beyond_microseconds(self) -> None:
        """Supported source precision must not depend on the Python version."""

        for fractional in ("123", "123456", "123456789", "000000001", "123456789012345678"):
            with self.subTest(fractional=fractional):
                source = f"2026-10-03T08:00:00.{fractional}Z"
                self.assertEqual(normalize_timestamp(source, subject="timestamp"), source)

    def test_converts_timezone_without_rounding_fractional_seconds(self) -> None:
        """Date rollover and exact fractions must survive UTC conversion."""

        cases = (
            ("2026-10-03T00:00:00.123456789+0800", "2026-10-02T16:00:00.123456789Z"),
            ("2026-10-03T23:30:00.000000001-02:00", "2026-10-04T01:30:00.000000001Z"),
            ("2026-10-03T08:00:00.123000000Z", "2026-10-03T08:00:00.123Z"),
            ("2026-10-03T08:00:00.000000000Z", "2026-10-03T08:00:00Z"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(normalize_timestamp(source, subject="timestamp"), expected)

    def test_rejects_invalid_fractional_timestamps(self) -> None:
        """Exact fraction handling must retain date and timezone validation."""

        for source in (
            "2026-02-30T08:00:00.123456789Z",
            "2026-10-03T25:00:00.123456789Z",
            "2026-10-03T08:00:00.xyzZ",
            "2026-10-03T08:00:00.Z",
            "2026-10-03T08:00:00.123456789",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                normalize_timestamp(source, subject="timestamp")


if __name__ == "__main__":
    unittest.main()