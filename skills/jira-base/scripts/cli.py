"""CLI parsing, command dispatch, and result rendering for jira-base."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from command_base import Command
from command_registry import discover_commands
from context import RuntimeContext, build_runtime_context
from errors import (
    JiraBaseOpsError,
    normalize_error_message,
    redact_sensitive_message,
)
from models import CommandResult, warning_details
from services.config_loader import load_runtime_config


class PublicArgumentParser(argparse.ArgumentParser):
    """Reject invalid arguments without echoing untrusted values."""

    def error(self, message: str) -> None:
        del message
        self.exit(2, "Error: Invalid command arguments.\n")


def build_parser() -> argparse.ArgumentParser:
    """Build the parser from all automatically discovered commands."""

    parser = PublicArgumentParser(
        description="Collect Jira facts into versioned local datasets."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command_type in discover_commands():
        command = command_type()
        command_parser = subparsers.add_parser(command.name, help=command.help)
        command.configure_parser(command_parser)
        command_parser.set_defaults(command_handler=command)

    return parser


def parse_args(
    argv: Sequence[str] | None = None,
) -> argparse.Namespace:
    """Parse command arguments."""

    parser = build_parser()
    arguments = list(argv) if argv is not None else sys.argv[1:]
    return parser.parse_args(arguments)


def render_result(result: CommandResult) -> None:
    """Render one structured result to stdout or stderr."""

    stream = sys.stderr if result.status == "failed" else sys.stdout
    print(normalize_error_message(f"Status: {result.status}"), file=stream)
    print(normalize_error_message(result.message), file=stream)
    if result.path is not None:
        print(normalize_error_message(f"Dataset: {result.path}"), file=stream)
    for key, value in result.details:
        print(normalize_error_message(f"{key}: {value}"), file=stream)


def execute_command(
    args: argparse.Namespace,
    context: RuntimeContext,
) -> CommandResult:
    """Execute the parsed command and normalize expected failures."""

    command = args.command_handler
    if not isinstance(command, Command):
        return CommandResult.failure("No command handler was selected.")
    try:
        return command.execute(args, context)
    except JiraBaseOpsError as error:
        try:
            pat = load_runtime_config(context).pat
        except JiraBaseOpsError:
            pat = ""
        return CommandResult.failure(
            redact_sensitive_message(error, pat),
            details=warning_details(pat, *error.warnings),
        )


def main(
    argv: Sequence[str] | None = None,
    *,
    context: RuntimeContext | None = None,
) -> int:
    """Run jira-base and return its process exit code."""

    args = parse_args(argv)
    try:
        runtime = context or build_runtime_context()
    except JiraBaseOpsError as error:
        result = CommandResult.failure(str(error))
    else:
        result = execute_command(args, runtime)
    render_result(result)
    return result.exit_code