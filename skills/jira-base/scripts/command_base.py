"""Abstract command contract for jira-base."""

from __future__ import annotations

import argparse
from abc import ABC, abstractmethod

from context import RuntimeContext
from models import CommandResult


class Command(ABC):
    """Define one discoverable jira-base command."""

    name: str
    help: str

    @abstractmethod
    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        """Add command-specific arguments to the parser."""

    @abstractmethod
    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        """Execute the command and return a structured result."""