"""Tests for the standalone configuration and its CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from cli import main
from context import RuntimeContext, build_runtime_context
from errors import ConfigurationError
from services.config_loader import initialize_config, load_runtime_config


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "skill"
        self.root.mkdir()
        shutil.copytree(SCRIPTS_ROOT.parent / "templates", self.root / "templates")
        self.path = self.root / ".config" / "config.json"
        self.context = RuntimeContext(self.root, self.root / "schemas", self.path)

    def write_config(self, **values: object) -> None:
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(values), encoding="utf-8")
        if os.name == "posix":
            self.path.chmod(0o600)

    def test_default_and_only_supported_override_are_skill_relative(self) -> None:
        with patch("context.DEFAULT_SKILL_ROOT", self.root), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(build_runtime_context().config_path, self.path)
            os.environ["JIRA_BASE_CONFIG_PATH"] = "profiles/jira.json"
            self.assertEqual(build_runtime_context().config_path, self.root / "profiles/jira.json")
            os.environ["JIRA_BASE_CONFIG_PATH"] = str(self.root.parent / "external.json")
            self.assertEqual(build_runtime_context().config_path, self.root.parent / "external.json")
            os.environ["JIRA_BASE_CONFIG_PATH"] = "../unexpected.json"
            with self.assertRaises(ConfigurationError):
                build_runtime_context()

    def test_init_creates_private_template_and_does_not_replace_it(self) -> None:
        initialize_config(self.context)
        original = self.path.read_bytes()
        generated = json.loads(original)
        self.assertEqual(generated["base_url"], "")
        self.assertEqual(generated["pat"], "")
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(ConfigurationError, "not overwritten"):
            initialize_config(self.context)
        self.assertEqual(self.path.read_bytes(), original)

        credentials = {"base_url": "https://jira.example.test", "pat": "test-token"}
        self.write_config(**credentials)
        defaults = load_runtime_config(self.context)
        self.assertEqual(generated.keys(), vars(defaults).keys())
        self.write_config(**{**generated, **credentials})
        self.assertEqual(load_runtime_config(self.context), defaults)

    def test_credentials_are_required_and_diagnostics_do_not_echo_them(self) -> None:
        cases = (
            ({"pat": "private-token"}, "base_url"),
            ({"base_url": "https://jira.example.test"}, "pat"),
            ({"base_url": "https://jira.example.test", "pat": "private-token\n"}, "pat"),
            ({"base_url": "http://jira.example.test", "pat": "private-token"}, "HTTPS"),
            ({"base_url": "https://jira.example.test", "pat": "private-token", "max_retries": True}, "max_retries"),
            ({"base_url": "https://jira.example.test", "pat": "private-token", "private-token": 1}, "unknown"),
        )
        for values, expected in cases:
            with self.subTest(field=expected):
                self.write_config(**values)
                with self.assertRaisesRegex(ConfigurationError, expected) as error:
                    load_runtime_config(self.context)
                self.assertNotIn("private-token", str(error.exception))

    def test_output_is_local_by_default_and_external_only_when_explicit(self) -> None:
        credentials = {"base_url": "https://jira.example.test", "pat": "test-token"}
        self.write_config(**credentials)
        self.assertEqual(load_runtime_config(self.context).output_root, self.root / ".out")
        external = self.root.parent / "Jira downloads"
        self.write_config(**credentials, output_root=str(external))
        self.assertEqual(load_runtime_config(self.context).output_root, external)
        self.write_config(**credentials, output_root="../unexpected")
        with self.assertRaisesRegex(ConfigurationError, "output_root"):
            load_runtime_config(self.context)

    def test_validate_stays_offline_but_check_requests_current_user(self) -> None:
        self.write_config(base_url="https://jira.example.test", pat="test-token")
        with contextlib.redirect_stdout(io.StringIO()), patch("commands.config_cmd.HttpTransport") as transport:
            self.assertEqual(main(["config", "validate"], context=self.context), 0)
            transport.assert_not_called()
            transport.return_value.request_json.return_value = {"name": "test-user"}
            self.assertEqual(main(["config", "check"], context=self.context), 0)
            transport.return_value.request_json.assert_called_once_with("GET", "/rest/api/2/myself")
            transport.return_value.request_json.return_value = {}
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(main(["config", "check"], context=self.context), 1)
            self.assertIn("did not return an authenticated user", errors.getvalue())

    def test_config_symlink_cannot_read_credentials_outside_skill(self) -> None:
        external = self.root.parent / "data.json"
        external.write_text('{"base_url": "https://jira.example.test", "pat": "test-token"}')
        self.path.parent.mkdir()
        try:
            self.path.symlink_to(external)
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Creating a symlink is not permitted on this Windows runner.")
            raise
        with self.assertRaisesRegex(ConfigurationError, "without links"):
            load_runtime_config(self.context)

    def test_invalid_parent_is_reported_during_offline_validation(self) -> None:
        (self.root / "not-a-directory").write_text("", encoding="utf-8")
        self.write_config(
            base_url="https://jira.example.test",
            pat="test-token",
            output_root="not-a-directory/output",
        )
        with self.assertRaisesRegex(ConfigurationError, "output_root"):
            load_runtime_config(self.context)
