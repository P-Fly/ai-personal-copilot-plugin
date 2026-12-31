"""Trusted path and identifier helpers for jira-base datasets."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from errors import DatasetError


SAFE_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_RESERVED_WINDOWS_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{prefix}{number}" for prefix in ("COM", "LPT") for number in "123456789¹²³"}
)


def require_safe_identifier(value: object, *, subject: str) -> str:
    """Return one filesystem-safe Jira identifier or raise."""

    if (
        not isinstance(value, str)
        or not SAFE_IDENTIFIER_PATTERN.fullmatch(value)
        or ".." in value
        or value.endswith(".")
        or value.split(".", 1)[0].upper() in _RESERVED_WINDOWS_NAMES
    ):
        raise DatasetError(f"Unsafe {subject}.")
    return value


def issue_bundle_relative_path(issue_key: str) -> Path:
    """Return the dataset-relative aggregate bundle path for an issue."""

    safe_key = require_safe_identifier(issue_key, subject="issue key")
    return Path("issues") / f"{safe_key}.json"


def attachment_relative_path(issue_key: str, attachment_id: str) -> Path:
    """Return the dataset-relative binary path for an attachment."""

    safe_key = require_safe_identifier(issue_key, subject="issue key")
    safe_attachment_id = require_safe_identifier(
        attachment_id,
        subject="attachment ID",
    )
    return Path("attachments") / safe_key / safe_attachment_id


def resolve_within(root: Path, relative_path: Path) -> Path:
    """Resolve a relative path and ensure it remains under its root."""

    if relative_path.is_absolute():
        raise DatasetError("Dataset path must be relative.")
    resolved_root = root.resolve()
    resolved_path = (resolved_root / relative_path).resolve()
    try:
        resolved_path.relative_to(resolved_root)
    except ValueError as error:
        raise DatasetError("Dataset path escapes its root.") from error
    return resolved_path


def resolve_local_path(value: Path, *, base: Path, confined: bool = True) -> Path:
    """Resolve a local path without crossing links or a configured boundary."""

    if (value.anchor and not value.is_absolute()) or ".." in value.parts:
        raise ValueError("Ambiguous or parent-relative path.")
    path = value if value.is_absolute() else base / value
    if os.name == "nt" and path.drive.startswith(("\\\\?\\", "\\\\.\\")):
        raise ValueError("Windows device namespace paths are not supported.")
    if confined and not path.is_relative_to(base):
        raise ValueError("Path is outside its allowed directory.")
    for part in path.parts[1:]:
        if any(ord(character) < 32 for character in part):
            raise ValueError("Path contains control characters.")
        if os.name == "nt" and (
            part.endswith((" ", "."))
            or any(character in part for character in '<>:"|?*')
            or part.split(".", 1)[0].rstrip(" ").upper() in _RESERVED_WINDOWS_NAMES
        ):
            raise ValueError("Path contains a Windows reserved name.")
    for component in (*reversed(path.parents), path):
        try:
            status = component.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(status.st_mode) or (
            os.name == "nt"
            and status.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("Path uses a symbolic link or junction.")
        if component != path and not stat.S_ISDIR(status.st_mode):
            raise ValueError("A parent path is not a directory.")
    return path