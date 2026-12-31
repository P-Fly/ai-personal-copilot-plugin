"""Dataset file operations, validation, and update locking."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from errors import DatasetError, JiraBaseOpsError, SchemaError
from paths import attachment_relative_path, issue_bundle_relative_path, resolve_within
from schema_validation import SchemaValidator
from services.strict_json import strict_json_loads


@dataclass
class DatasetUpdate:
    """Track whether releasing the acquired lock is safe after a failure."""

    writes_started: bool = False
    warnings: list[str] = field(default_factory=list)


class DatasetWorkspace:
    """Manage temporary candidate datasets and formal dataset paths."""

    def __init__(self, validator: SchemaValidator) -> None:
        self._validator = validator

    def create_empty_candidate(self, parent: Path) -> Path:
        """Create an empty hidden candidate under the formal parent."""

        try:
            parent.mkdir(parents=True, exist_ok=True)
            return Path(tempfile.mkdtemp(prefix=".jira-base-", dir=parent))
        except OSError as error:
            raise DatasetError("Unable to create dataset candidate.") from error

    @contextmanager
    def lock_dataset(self, dataset_root: Path) -> Iterator[DatasetUpdate]:
        """Hold an exclusive sibling lock and retain it after an uncertain update."""

        try:
            resolved = dataset_root.resolve()
        except (OSError, RuntimeError) as error:
            raise DatasetError("Unable to resolve the dataset lock location.") from error
        lock_path = resolved.with_name(f".{resolved.name}.jira-base.lock")
        try:
            lock_path.touch(mode=0o600, exist_ok=False)
        except FileExistsError as error:
            raise DatasetError(
                f"Dataset '{dataset_root}' has an existing lock '{lock_path}'. "
                "Another update may be running, or a previous update was interrupted "
                "or failed. Confirm no update is running and check the dataset "
                "before manually removing the lock."
            ) from error
        except OSError as error:
            raise DatasetError(
                f"Unable to create lock '{lock_path}' for dataset '{dataset_root}'."
            ) from error

        update = DatasetUpdate()
        try:
            yield update
        except JiraBaseOpsError as error:
            if update.writes_started:
                failure = DatasetError(
                    f"Dataset '{dataset_root}' may be partially updated. "
                    f"Lock retained at '{lock_path}'. {error}"
                )
                failure.warnings.extend(update.warnings)
                raise failure from error
            error.warnings.extend(update.warnings)
            warning = self._remove_lock(lock_path)
            if warning is not None:
                error.warnings.append(warning)
            raise
        else:
            warning = self._remove_lock(lock_path)
            if warning is not None:
                update.warnings.append(warning)

    @staticmethod
    def _remove_lock(lock_path: Path) -> str | None:
        try:
            lock_path.unlink()
        except OSError:
            return f"Unable to remove dataset lock '{lock_path}'."
        return None

    @staticmethod
    def replace_directory(staged: Path, destination: Path) -> None:
        """Replace one managed subtree with staged files, if any."""

        try:
            if destination.exists():
                shutil.rmtree(destination)
            if staged.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(destination)
        except OSError as error:
            raise DatasetError("Unable to replace a managed dataset directory.") from error

    @staticmethod
    def remove_issue(dataset_root: Path, issue_key: str) -> None:
        """Remove the bundle and binaries of an issue no longer selected."""

        bundle_path = dataset_root / issue_bundle_relative_path(issue_key)
        attachments = dataset_root / "attachments" / issue_key
        try:
            bundle_path.unlink()
            if attachments.exists():
                shutil.rmtree(attachments)
        except OSError as error:
            raise DatasetError(
                f"Unable to remove issue {issue_key} from the dataset."
            ) from error

    def read_manifest(self, dataset_root: Path) -> dict[str, object]:
        """Read and validate one existing dataset manifest."""

        manifest = self._read_json(dataset_root / "manifest.json")
        self._validator.validate_manifest(manifest)
        return manifest

    def write_json(self, path: Path, payload: object) -> None:
        """Replace one JSON document only after its temporary file is closed."""

        try:
            text = json.dumps(
                payload, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False
            )
        except ValueError as error:
            raise DatasetError(
                "Unable to write dataset file: non-finite JSON number."
            ) from error

        temporary_path: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix=".jira-base-",
                suffix=".tmp",
                dir=path.parent,
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(text + "\n")
            temporary_path.replace(path)
        except (OSError, UnicodeError) as error:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    raise DatasetError(
                        "Unable to write dataset JSON or remove its temporary file."
                    ) from cleanup_error
            raise DatasetError("Unable to write dataset file.") from error

    def read_issue_bundle(
        self,
        dataset_root: Path,
        issue_key: str,
    ) -> dict[str, object]:
        """Read one issue bundle from its trusted dataset-relative path."""

        return self._read_json(
            resolve_within(dataset_root, issue_bundle_relative_path(issue_key))
        )

    def validate_dataset(self, candidate: Path) -> dict[str, object]:
        """Validate manifest, referenced bundles, and downloaded binaries."""

        self._validate_regular_tree(candidate)
        manifest = self.read_manifest(candidate)
        issues = manifest["issues"]
        assert isinstance(issues, dict)

        for issue_key, raw_entry in issues.items():
            assert isinstance(issue_key, str)
            assert isinstance(raw_entry, dict)
            bundle_path = raw_entry["path"]
            if bundle_path is None:
                continue
            bundle = self.read_issue_bundle(candidate, issue_key)
            self.validate_issue_bundle(
                candidate, manifest, issue_key, bundle, raw_entry["failures"]
            )
        return manifest

    def validate_issue_bundle(
        self,
        root: Path,
        manifest: dict[str, object],
        issue_key: str,
        bundle: dict[str, object],
        failures: list[dict[str, object]],
    ) -> None:
        """Check a staged or persisted bundle and its binaries against its index."""

        self._validator.validate_issue_bundle(bundle)
        if (
            bundle["dataset_id"] != manifest["dataset_id"]
            or bundle["issue_key"] != issue_key
        ):
            raise SchemaError(
                "Issue bundle identity does not match its manifest entry."
            )
        if bundle["failures"] != failures:
            raise SchemaError("Issue bundle failures do not match its manifest entry.")
        collection = manifest["collection"]
        assert isinstance(collection, dict)
        self._validate_bundle_attachments(
            root,
            issue_key,
            bundle,
            require_downloads=not failures and collection["download_attachments"],
        )

    @staticmethod
    def _validate_regular_tree(root: Path) -> None:
        """Require a regular directory tree without symbolic links."""

        try:
            root_mode = root.lstat().st_mode
            if stat.S_ISLNK(root_mode) or root.is_junction():
                raise SchemaError("Dataset root must not be a symbolic link or junction.")
            if not stat.S_ISDIR(root_mode):
                raise SchemaError("Dataset root must be a directory.")
            for directory, child_directories, filenames in os.walk(
                root,
                followlinks=False,
                onerror=lambda error: (_ for _ in ()).throw(error),
            ):
                for name in child_directories:
                    path = Path(directory) / name
                    mode = path.lstat().st_mode
                    if stat.S_ISLNK(mode) or path.is_junction():
                        raise SchemaError("Dataset must not contain symbolic links or junctions.")
                    if not stat.S_ISDIR(mode):
                        raise SchemaError("Dataset directory entry must be a directory.")
                for name in filenames:
                    path = Path(directory) / name
                    mode = path.lstat().st_mode
                    if stat.S_ISLNK(mode) or path.is_junction():
                        raise SchemaError("Dataset must not contain symbolic links or junctions.")
                    if not stat.S_ISREG(mode):
                        raise SchemaError("Dataset file must be a regular file.")
        except SchemaError:
            raise
        except OSError as error:
            raise DatasetError("Unable to inspect dataset paths.") from error

    def commit_new(self, candidate: Path, destination: Path) -> str | None:
        """Publish a new candidate and return a post-commit sync warning."""

        if candidate.parent != destination.parent:
            raise DatasetError("Dataset candidate must be a sibling of its destination.")
        try:
            self._sync_tree(candidate)
            self._sync_directory(destination.parent)
            if os.path.lexists(destination):
                raise FileExistsError
            candidate.rename(destination)
        except FileExistsError as error:
            raise DatasetError("Dataset destination already exists.") from error
        except OSError as error:
            raise DatasetError("Unable to publish dataset.") from error
        try:
            self._sync_directory(destination.parent)
        except OSError as error:
            return "Dataset committed, but its parent directory could not be synced."
        return None

    @staticmethod
    def discard(candidate: Path) -> str | None:
        """Remove an unpublished candidate or report where to clean it up."""

        try:
            shutil.rmtree(candidate)
        except OSError:
            return (
                f"Unable to remove temporary directory '{candidate}'. "
                "Remove it manually."
            )
        return None

    @classmethod
    def _sync_tree(cls, root: Path) -> None:
        """Flush every candidate file and directory before publication."""

        directories: list[Path] = []
        for directory, _, filenames in os.walk(
            root,
            onerror=lambda error: (_ for _ in ()).throw(error),
        ):
            current_directory = Path(directory)
            directories.append(current_directory)
            for filename in filenames:
                mode = "r+b" if os.name == "nt" else "rb"
                with (current_directory / filename).open(mode) as candidate_file:
                    os.fsync(candidate_file.fileno())
        for directory in reversed(directories):
            cls._sync_directory(directory)

    @staticmethod
    def _sync_directory(path: Path) -> None:
        """Flush one directory entry set to stable storage."""

        if os.name == "nt":
            return
        directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    @staticmethod
    def _read_json(path: Path) -> dict[str, object]:
        try:
            payload = strict_json_loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise DatasetError(
                "Unable to read dataset JSON: non-standard JSON value."
            ) from error
        except OSError as error:
            raise DatasetError("Unable to read dataset JSON.") from error
        if not isinstance(payload, dict):
            raise DatasetError("Dataset JSON must contain an object.")
        return payload

    @staticmethod
    def _validate_bundle_attachments(
        candidate: Path,
        issue_key: str,
        bundle: dict[str, object],
        *,
        require_downloads: bool,
    ) -> None:
        attachments = bundle["attachments"]
        assert isinstance(attachments, list)
        attachment_ids: set[str] = set()
        for attachment in attachments:
            assert isinstance(attachment, dict)
            attachment_id = attachment["attachment_id"]
            download = attachment["download"]
            assert isinstance(attachment_id, str)
            assert isinstance(download, dict)
            if attachment_id in attachment_ids:
                raise SchemaError("Issue bundle contains a duplicate attachment ID.")
            attachment_ids.add(attachment_id)
            if download["status"] != "downloaded":
                if require_downloads:
                    raise SchemaError(
                        "A successful issue must include every requested download."
                    )
                continue
            expected_path = attachment_relative_path(issue_key, attachment_id)
            if download["path"] != expected_path.as_posix():
                raise SchemaError("Attachment path does not match its issue and attachment IDs.")
            binary_path = resolve_within(candidate, expected_path)
            if not binary_path.is_file() or binary_path.is_symlink():
                raise SchemaError("Downloaded attachment is missing.")
            expected_size = attachment["size_bytes"]
            expected_digest = download["sha256"]
            if not isinstance(expected_size, int) or isinstance(expected_size, bool):
                raise SchemaError("Downloaded attachment has no valid size.")
            if not isinstance(expected_digest, str):
                raise SchemaError("Downloaded attachment has no valid digest.")
            try:
                actual_size = binary_path.stat().st_size
                digest = hashlib.sha256()
                with binary_path.open("rb") as binary_file:
                    for chunk in iter(lambda: binary_file.read(64 * 1024), b""):
                        digest.update(chunk)
            except OSError as error:
                raise DatasetError(
                    "Unable to verify a downloaded attachment."
                ) from error
            if actual_size != expected_size:
                raise SchemaError("Downloaded attachment size does not match.")
            if digest.hexdigest() != expected_digest:
                raise SchemaError("Downloaded attachment digest does not match.")