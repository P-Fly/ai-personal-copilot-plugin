"""Standalone Jira configuration commands."""

from __future__ import annotations

import argparse

from command_base import Command
from command_registry import register_command
from context import RuntimeContext
from errors import TransportError
from models import CommandResult
from services.config_loader import initialize_config, load_runtime_config
from services.http_transport import HttpTransport


@register_command
class ConfigCommand(Command):
    """Initialize, validate, or check authentication for local configuration."""

    name = "config"
    help = "Initialize or validate configuration, or check Jira authentication."

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True)
        actions.add_parser("init", help="Write an empty credential template.")
        actions.add_parser("validate", help="Validate the config without network access.")
        actions.add_parser("check", help="Validate the config and check Jira authentication.")

    def execute(self, args: argparse.Namespace, context: RuntimeContext) -> CommandResult:
        if args.action == "init":
            initialize_config(context)
            return CommandResult.success("Configuration created. Fill in base_url and pat.")
        config = load_runtime_config(context)
        if args.action == "check":
            user = HttpTransport(config).request_json("GET", "/rest/api/2/myself")
            if not any(isinstance(user.get(key), str) and user[key] for key in ("name", "accountId")):
                raise TransportError("Jira did not return an authenticated user.")
            return CommandResult.success("Jira authentication check succeeded.")
        return CommandResult.success("Configuration is valid.")
