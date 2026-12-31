"""Auto-discovered search command."""

from __future__ import annotations

import argparse

from command_base import Command
from command_registry import register_command
from command_utils import (
    build_service,
    positive_integer,
    resolve_jql,
)
from context import RuntimeContext
from models import CommandResult


@register_command
class SearchCommand(Command):
    """Create one new Jira fact dataset from complete JQL."""

    name = "search"
    help = "Create a Jira fact dataset from complete JQL."

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        selection = parser.add_mutually_exclusive_group(required=True)
        selection.add_argument("--jql", help="Complete JQL expression.")
        selection.add_argument("--jql-file", help="UTF-8 file containing complete JQL.")
        parser.add_argument(
            "--limit",
            type=positive_integer,
            help="Jira REST page size; does not truncate the result set.",
        )
        parser.add_argument(
            "--download-attachments",
            action="store_true",
            help="Download attachment binaries in addition to metadata.",
        )

    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        service, config = build_service(context)
        page_size = args.limit or config.default_search_limit
        return service.search(
            resolve_jql(args, context),
            output_root=config.output_root,
            page_size=page_size,
            download_attachments=args.download_attachments,
        )