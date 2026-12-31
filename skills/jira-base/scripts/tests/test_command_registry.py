"""Tests for command registration and automatic module discovery."""

from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from command_registry import discover_commands  # noqa: E402


COMMAND_TEMPLATE = """
import argparse

from command_base import Command
from command_registry import register_command
from context import RuntimeContext
from models import CommandResult


@register_command
class {class_name}(Command):
    name = {command_name!r}
    help = {help_text!r}

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        pass

    def execute(self, args: argparse.Namespace, context: RuntimeContext) -> CommandResult:
        return CommandResult.success("ok")
"""


class CommandRegistryTests(unittest.TestCase):
    """Verify deterministic, file-only command extension behavior."""

    def setUp(self) -> None:
        self.enterContext(
            patch.multiple("command_registry", _COMMAND_TYPES={}, _DISCOVERED_PACKAGES=set())
        )

    def tearDown(self) -> None:
        for module_name in list(sys.modules):
            if module_name == "fixture_commands" or module_name.startswith(
                "fixture_commands."
            ):
                del sys.modules[module_name]

    def test_discovers_command_modules_in_filename_order(self) -> None:
        """Adding command files should be enough to register commands."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "fixture_commands"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            self._write_command(package / "zeta_cmd.py", "ZetaCommand", "zeta")
            self._write_command(package / "alpha_cmd.py", "AlphaCommand", "alpha")

            sys.path.insert(0, str(root))
            try:
                commands = discover_commands("fixture_commands")
            finally:
                sys.path.remove(str(root))

        self.assertEqual([command.name for command in commands], ["alpha", "zeta"])

    def test_rejects_module_without_registration(self) -> None:
        """Every discovered command module must register one command."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "fixture_commands"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "empty_cmd.py").write_text("VALUE = 1\n", encoding="utf-8")

            sys.path.insert(0, str(root))
            try:
                with self.assertRaisesRegex(RuntimeError, "exactly one command"):
                    discover_commands("fixture_commands")
            finally:
                sys.path.remove(str(root))

    def test_rejects_duplicate_command_names(self) -> None:
        """Two modules must not publish the same command name."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "fixture_commands"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            self._write_command(package / "first_cmd.py", "FirstCommand", "same")
            self._write_command(package / "second_cmd.py", "SecondCommand", "same")

            sys.path.insert(0, str(root))
            try:
                with self.assertRaisesRegex(ValueError, "Duplicate command name"):
                    discover_commands("fixture_commands")
            finally:
                sys.path.remove(str(root))

    def test_rejects_module_with_multiple_registrations(self) -> None:
        """A command module must not publish more than one command class."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "fixture_commands"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            command_text = textwrap.dedent(
                COMMAND_TEMPLATE.format(
                    class_name="FirstCommand",
                    command_name="first",
                    help_text="First.",
                )
                + COMMAND_TEMPLATE.format(
                    class_name="SecondCommand",
                    command_name="second",
                    help_text="Second.",
                )
            )
            (package / "multiple_cmd.py").write_text(command_text, encoding="utf-8")

            sys.path.insert(0, str(root))
            try:
                with self.assertRaisesRegex(RuntimeError, "found 2"):
                    discover_commands("fixture_commands")
            finally:
                sys.path.remove(str(root))

    def test_propagates_command_module_import_failure(self) -> None:
        """A broken command module should fail startup visibly."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            package = root / "fixture_commands"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "broken_cmd.py").write_text(
                "raise RuntimeError('broken import')\n",
                encoding="utf-8",
            )

            sys.path.insert(0, str(root))
            try:
                with self.assertRaisesRegex(RuntimeError, "broken import"):
                    discover_commands("fixture_commands")
            finally:
                sys.path.remove(str(root))

    @staticmethod
    def _write_command(path: Path, class_name: str, command_name: str) -> None:
        path.write_text(
            textwrap.dedent(
                COMMAND_TEMPLATE.format(
                    class_name=class_name,
                    command_name=command_name,
                    help_text=f"Help for {command_name}.",
                )
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    unittest.main()