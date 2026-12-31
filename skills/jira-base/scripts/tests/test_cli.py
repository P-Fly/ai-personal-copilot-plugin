"""Tests for CLI result normalization, rendering, and exit behavior."""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from cli import execute_command, main, render_result  # noqa: E402
from command_base import Command  # noqa: E402
from context import RuntimeContext  # noqa: E402
from errors import DatasetError  # noqa: E402
from models import CommandResult  # noqa: E402


class SuccessfulCommand(Command):
    """Return one deterministic successful result."""

    name = "success"
    help = "Succeed."

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        pass

    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        return CommandResult.success("completed", path=context.skill_root / "dataset")


class FailingCommand(Command):
    """Raise one expected domain failure."""

    name = "failure"
    help = "Fail."

    def configure_parser(self, parser: argparse.ArgumentParser) -> None:
        pass

    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        raise DatasetError("candidate invalid\nretry later")


class PatMatchingFailingCommand(FailingCommand):
    """Raise a static diagnostic containing the configured PAT."""

    def execute(
        self,
        args: argparse.Namespace,
        context: RuntimeContext,
    ) -> CommandResult:
        raise DatasetError("Dataset root must not be a symbolic link.")


def runtime_context() -> RuntimeContext:
    """Return a minimal deterministic runtime context."""

    root = Path("/tmp/jira-base-cli-tests")
    return RuntimeContext(
        root,
        root / "schemas",
        root / "config.json",
    )


class CliTests(unittest.TestCase):
    """Verify stable stdout, stderr, and process exit behavior."""

    def test_execute_normalizes_expected_domain_failure(self) -> None:
        """Expected command failures should become failed results."""

        result = execute_command(
            argparse.Namespace(command_handler=FailingCommand()),
            runtime_context(),
        )

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.message, "candidate invalid retry later")

    def test_expected_domain_failure_is_bounded(self) -> None:
        """Public domain errors must have one repository-wide length limit."""

        error = DatasetError("x" * 5000)

        self.assertEqual(len(str(error)), 4096)

    def test_execute_redacts_pat_from_complete_domain_failure(self) -> None:
        """Static diagnostic text must pass through the final PAT-aware boundary."""

        with patch("cli.load_runtime_config", return_value=Mock(pat="Dataset")):
            result = execute_command(
                argparse.Namespace(command_handler=PatMatchingFailingCommand()),
                runtime_context(),
            )

        self.assertNotIn("Dataset", result.message)

    def test_rendered_detail_line_is_bounded(self) -> None:
        """Labels added at render time must remain inside the public limit."""

        stdout = io.StringIO()
        result = CommandResult.success(
            "ok",
            details=(("Warning", "x" * 5000),),
        )
        with contextlib.redirect_stdout(stdout):
            render_result(result)

        self.assertTrue(all(len(line) <= 4096 for line in stdout.getvalue().splitlines()))

    def test_render_routes_success_and_failure_to_expected_streams(self) -> None:
        """Committed outcomes use stdout while failures use stderr."""

        stdout = io.StringIO()
        stderr = io.StringIO()
        dataset = runtime_context().skill_root / "dataset"
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            render_result(CommandResult.success("ok", path=dataset))
            render_result(CommandResult.failure("failed"))

        self.assertIn("Status: success", stdout.getvalue())
        self.assertIn(f"Dataset: {dataset}", stdout.getvalue())
        self.assertIn("Status: failed", stderr.getvalue())
        self.assertIn("failed", stderr.getvalue())

    def test_main_returns_result_exit_code_and_renders_output(self) -> None:
        """The executable boundary should return the structured result code."""

        args = argparse.Namespace(command_handler=SuccessfulCommand())
        output = io.StringIO()
        with patch("cli.parse_args", return_value=args):
            with contextlib.redirect_stdout(output):
                exit_code = main([], context=runtime_context())

        self.assertEqual(exit_code, 0)
        self.assertIn("Status: success", output.getvalue())
        self.assertIn("completed", output.getvalue())


if __name__ == "__main__":
    unittest.main()