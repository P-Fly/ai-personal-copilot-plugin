"""Tests for generated CLI arguments and complete-JQL input behavior."""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from cli import parse_args  # noqa: E402
from command_utils import positive_integer, resolve_dataset_path, resolve_jql  # noqa: E402
from context import RuntimeContext  # noqa: E402
from errors import DatasetError  # noqa: E402
from models import CommandResult, RuntimeConfig  # noqa: E402


class CliContractTests(unittest.TestCase):
    """Verify generated help, selection arguments, and command precedence."""

    def test_generated_cli_contains_standard_help(self) -> None:
        """Registry discovery should generate standard top-level and command help."""

        for help_option in ("-h", "--help"):
            with self.subTest(scope="top-level", help_option=help_option):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    with self.assertRaises(SystemExit) as exit_context:
                        parse_args([help_option])

                self.assertEqual(exit_context.exception.code, 0)
                self.assertIn("{config,refresh,retry,search}", output.getvalue())

            with self.subTest(scope="search", help_option=help_option):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    with self.assertRaises(SystemExit) as exit_context:
                        parse_args(["search", help_option])

                self.assertEqual(exit_context.exception.code, 0)
                self.assertIn("--jql JQL", output.getvalue())
                self.assertIn("--jql-file JQL_FILE", output.getvalue())

    def test_help_alias_is_rejected(self) -> None:
        """Only argparse's standard help options should be accepted."""

        for arguments in (["help"], ["help", "search"]):
            with self.subTest(arguments=arguments):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as exit_context:
                        parse_args(arguments)

                self.assertEqual(exit_context.exception.code, 2)

    def test_search_requires_exactly_one_jql_source(self) -> None:
        """Search should reject missing or competing JQL sources."""

        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as missing:
                parse_args(["search"])
            with self.assertRaises(SystemExit) as competing:
                parse_args(
                    [
                        "search",
                        "--jql",
                        "project = ABC",
                        "--jql-file",
                        "query.jql",
                    ]
                )

        self.assertEqual(missing.exception.code, 2)
        self.assertEqual(competing.exception.code, 2)

    def test_stateful_commands_require_and_preserve_dataset_directory(self) -> None:
        """Refresh and retry should require one explicit dataset directory."""

        for command in ("refresh", "retry"):
            with self.subTest(command=command):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as missing:
                        parse_args([command])
                self.assertEqual(missing.exception.code, 2)

                args = parse_args(
                    [command, "--dataset-dir", "out/jira/dataset_1"]
                )
                self.assertEqual(args.dataset_dir, "out/jira/dataset_1")

    def test_dataset_paths_cannot_escape_output_root(self) -> None:
        """Only dataset children of the configured output directory are accepted."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_root = root / ".out"
            self.assertEqual(resolve_dataset_path("dataset", output_root), output_root / "dataset")
            for value in (str(root / "outside"), "../outside", "."):
                with self.subTest(value=value), self.assertRaises(DatasetError):
                    resolve_dataset_path(value, output_root)

    def test_jql_file_error_does_not_expose_os_details(self) -> None:
        """Local file failures must not reveal errno or dynamic paths."""

        args = argparse.Namespace(jql=None, jql_file="sensitive.jql")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.assertRaises(DatasetError) as error:
                resolve_jql(args, RuntimeContext(root, root / "schemas", root / "config.json"))

        self.assertIn("Unable to read", str(error.exception))
        self.assertNotIn("sensitive.jql", str(error.exception))

    def test_parser_errors_do_not_echo_invalid_arguments(self) -> None:
        """Argparse failures must remain single-line, bounded, and value-free."""

        cases = (
            ["bad\nsecret"],
            ["help", "bad\nsecret"],
            ["search", "--jql", "x", "--page-size", "9" * 5000],
        )
        for arguments in cases:
            with self.subTest(arguments=arguments[:2]):
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as exit_context:
                        parse_args(arguments)

                self.assertEqual(exit_context.exception.code, 2)
                lines = stderr.getvalue().splitlines()
                self.assertTrue(all(len(line) <= 4096 for line in lines))
                self.assertNotIn("secret", stderr.getvalue())
                self.assertNotIn("9" * 100, stderr.getvalue())

    def test_limit_accepts_only_positive_integers(self) -> None:
        """REST page size must be a positive integer."""

        self.assertEqual(positive_integer("17"), 17)
        for value in ("0", "-1", "abc"):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    positive_integer(value)

    def test_inline_jql_is_preserved_exactly(self) -> None:
        """Complete inline JQL, including key lists and ordering, is opaque."""

        jql = " key in (ABC-1, ABC-2) ORDER BY updated DESC "
        args = argparse.Namespace(jql=jql, jql_file=None)

        root = SCRIPTS_ROOT.parent
        self.assertEqual(resolve_jql(args, RuntimeContext(root, root / "schemas", root / "config.json")), jql)

    def test_jql_file_removes_only_one_terminal_line_ending(self) -> None:
        """File input should preserve all content except one final line ending."""

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "query.jql"
            path.write_bytes(b"key in (ABC-1, ABC-2) ORDER BY key\r\n\r\n")
            root = path.parent
            args = argparse.Namespace(jql=None, jql_file="query.jql")

            resolved = resolve_jql(args, RuntimeContext(root, root / "schemas", root / "config.json"))

        self.assertEqual(resolved, "key in (ABC-1, ABC-2) ORDER BY key\r\n")

    def test_jql_file_rejects_empty_and_non_utf8_content(self) -> None:
        """Empty and invalid UTF-8 input files should fail explicitly."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            empty = root / "empty.jql"
            empty.write_text("", encoding="utf-8")
            blank = root / "blank.jql"
            blank.write_bytes(b"  \t\r\n\r\n")
            invalid = root / "invalid.jql"
            invalid.write_bytes(b"\xff")

            for path in (empty, blank, invalid):
                with self.subTest(path=path.name):
                    args = argparse.Namespace(jql=None, jql_file=str(path))
                    with self.assertRaises(DatasetError):
                        resolve_jql(args, RuntimeContext(root, root / "schemas", root / "config.json"))

            with self.assertRaisesRegex(DatasetError, "JQL must not be empty"):
                resolve_jql(
                    argparse.Namespace(jql=" \t ", jql_file=None),
                    RuntimeContext(root, root / "schemas", root / "config.json"),
                )

    def test_jql_file_rejects_external_input_and_the_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            parent = Path(temp_dir)
            root = parent / "skill"
            root.mkdir()
            outside = parent / "outside.jql"
            outside.write_text("project = ABC", encoding="utf-8")
            config = root / "config.json"
            config.write_text('{"pat": "test-token"}', encoding="utf-8")
            context = RuntimeContext(root, root / "schemas", config)
            for path in (outside, config):
                with self.subTest(path=path.name), self.assertRaises(DatasetError):
                    resolve_jql(argparse.Namespace(jql=None, jql_file=str(path)), context)

    def test_search_cli_values_override_config_defaults(self) -> None:
        """Explicit page size should override config without changing output."""

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            context = RuntimeContext(
                skill_root=root,
                schema_dir=root / "schemas",
                config_path=root / "config.json",
            )
            config = RuntimeConfig(
                base_url="https://jira.example.test",
                pat="secret",
                request_timeout_seconds=5,
                output_root=root / "configured-output",
                default_search_limit=50,
                max_retries=0,
                retry_backoff_seconds=0,
                max_attachment_bytes=100,
                max_total_attachment_bytes=1000,
            )
            service = Mock()
            service.search.return_value = CommandResult.success("ok")
            args = parse_args(
                [
                    "search",
                    "--jql",
                    "project = ABC",
                    "--limit",
                    "7",
                    "--download-attachments",
                ]
            )

            with patch(
                "commands.search_cmd.build_service",
                return_value=(service, config),
            ):
                result = args.command_handler.execute(args, context)

        self.assertEqual(result.exit_code, 0)
        service.search.assert_called_once_with(
            "project = ABC",
            output_root=root / "configured-output",
            page_size=7,
            download_attachments=True,
        )

    def test_search_uses_config_defaults_when_options_are_omitted(self) -> None:
        """Configured output root and page size should supply omitted options."""

        root = Path("/tmp/jira-base-cli-contract")
        context = RuntimeContext(
            root,
            root / "schemas",
            root / "config.json",
        )
        config = RuntimeConfig(
            base_url="https://jira.example.test",
            pat="secret",
            request_timeout_seconds=5,
            output_root=root / "configured-output",
            default_search_limit=23,
            max_retries=0,
            retry_backoff_seconds=0,
            max_attachment_bytes=100,
            max_total_attachment_bytes=1000,
        )
        service = Mock()
        service.search.return_value = CommandResult.success("ok")
        args = parse_args(["search", "--jql", "project = ABC"])

        with patch(
            "commands.search_cmd.build_service",
            return_value=(service, config),
        ):
            args.command_handler.execute(args, context)

        service.search.assert_called_once_with(
            "project = ABC",
            output_root=config.output_root,
            page_size=23,
            download_attachments=False,
        )


if __name__ == "__main__":
    unittest.main()