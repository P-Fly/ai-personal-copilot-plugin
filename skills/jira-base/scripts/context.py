"""Runtime paths shared by jira-base commands."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from errors import ConfigurationError
from paths import resolve_local_path


SCRIPT_ROOT = Path(__file__).resolve().parent
DEFAULT_SKILL_ROOT = SCRIPT_ROOT.parent
DEFAULT_CONFIG_PATH = Path(".config/config.json")
DEFAULT_OUTPUT_ROOT = Path(".out")


@dataclass(frozen=True)
class RuntimeContext:
    """Contain runtime paths for the installed skill."""

    skill_root: Path
    schema_dir: Path
    config_path: Path


def build_runtime_context() -> RuntimeContext:
    """Use the skill directory unless an explicit config path was provided."""

    override = os.environ.get("JIRA_BASE_CONFIG_PATH")
    if override is not None and not override.strip():
        raise ConfigurationError("JIRA_BASE_CONFIG_PATH must not be empty.")
    value = Path(override) if override is not None else DEFAULT_CONFIG_PATH
    try:
        config_path = resolve_local_path(
            value, base=DEFAULT_SKILL_ROOT, confined=not value.is_absolute()
        )
    except (OSError, ValueError) as error:
        raise ConfigurationError("Configuration path is not a usable local path.") from error
    return RuntimeContext(
        skill_root=DEFAULT_SKILL_ROOT,
        schema_dir=DEFAULT_SKILL_ROOT / "schemas",
        config_path=config_path,
    )