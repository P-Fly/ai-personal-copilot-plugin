"""Auto-discovered retry command."""

from __future__ import annotations

import argparse

from command_base import Command
from command_registry import register_command
from command_utils import build_service, resolve_dataset_path
from context import RuntimeContext
from models import CommandResult


@register_command
class RetryCommand(Command):
    """Retry only partial and failed entries in an existing dataset."""

    name = "retry"
    help = "Retry partial and failed entries without re-running JQL."

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--dataset-dir", required=True, help="Existing dataset under output_root.")

    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        service, config = build_service(context)
        return service.retry(resolve_dataset_path(args.dataset_dir, config.output_root))