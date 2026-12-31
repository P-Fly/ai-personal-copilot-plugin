"""Shared CLI argument parsing and runtime service construction."""

from __future__ import annotations

import argparse
from pathlib import Path

from context import RuntimeContext
from errors import DatasetError
from models import RuntimeConfig
from paths import resolve_local_path
from services.config_loader import load_runtime_config
from services.dataset_service import DatasetService


def positive_integer(value: str) -> int:
    """Parse a positive integer for argparse."""

    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def resolve_dataset_path(value: str, output_root: Path) -> Path:
    """Require a dataset below the configured output root."""

    try:
        path = resolve_local_path(Path(value), base=output_root)
        if path == output_root:
            raise ValueError("The output root itself is not a dataset.")
    except (OSError, ValueError) as error:
        raise DatasetError("Dataset path must be below output_root without links.") from error
    return path


def resolve_jql(args: argparse.Namespace, context: RuntimeContext) -> str:
    """Resolve inline or file JQL while removing only one terminal line ending."""

    if args.jql is not None:
        jql = args.jql
    else:
        try:
            path = resolve_local_path(Path(args.jql_file), base=context.skill_root)
            if not path.is_file():
                raise ValueError("JQL input must be a regular file.")
            if context.config_path.is_file() and path.samefile(context.config_path):
                raise ValueError("The config file is not a query file.")
            with path.open(encoding="utf-8", newline="") as query_file:
                jql = query_file.read()
        except (OSError, ValueError) as error:
            raise DatasetError("Unable to read a regular UTF-8 JQL file inside the skill.") from error
        if jql.endswith("\r\n"):
            jql = jql[:-2]
        elif jql.endswith("\n"):
            jql = jql[:-1]
    if not jql.strip():
        raise DatasetError("JQL must not be empty.")
    return jql


def build_service(context: RuntimeContext) -> tuple[DatasetService, RuntimeConfig]:
    """Load runtime config and construct the production dataset service."""

    config = load_runtime_config(context)
    return DatasetService.build(config, context.schema_dir), config