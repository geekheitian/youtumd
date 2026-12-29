"""CLI startup behaviour when engines.toml is broken.

A bad engine config must not reach the user as a traceback: each CLI prints one
line with the config path and the reason, then exits 1. Argument handling stays
usable, so --help and --version still exit 0 with a broken config.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bilibili_tool
import subscription_runner
import youtumd

MISSING_FIELD_CONFIG = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"

[capabilities]
summary = "deepseek"
"""

MISSING_FIELD_REASON = "档案 deepseek 缺少字段 api_key"

KIND_MISMATCH_CONFIG = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = "sk-file"

[capabilities]
transcribe = "deepseek"
"""

KIND_MISMATCH_REASON = "能力 transcribe 绑定的档案 deepseek 类型为 openai，应为 local_asr"

SYNTAX_ERROR_CONFIG = """
[engines.deepseek
kind = "openai"
"""

SYNTAX_ERROR_REASON = "解析失败"


def run_cli(module, argv, engines_path):
    """Run one CLI main() in-process and capture stdout plus the exit code."""
    stdout = io.StringIO()
    exit_code = 0
    with tempfile.TemporaryDirectory() as tmpdir:
        env = {
            "PYTHON_DOTENV_DISABLED": "1",
            "YOUTUMD_ENGINES_FILE": str(engines_path),
            "YTSUBMD_BASE_DIR": tmpdir,
        }
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(sys, "argv", argv):
                try:
                    with contextlib.redirect_stdout(stdout):
                        module.main()
                except SystemExit as error:
                    exit_code = error.code if isinstance(error.code, int) else 1
    return exit_code, stdout.getvalue()


class CliEngineConfigErrorTests(unittest.TestCase):
    cli_modules = (
        ("youtumd", youtumd, "youtumd.py"),
        ("bilibili_tool", bilibili_tool, "bilibili_tool.py"),
        ("subscription_runner", subscription_runner, "subscription_runner.py"),
    )

    def write_config(self, tmpdir: str, content: str) -> Path:
        path = Path(tmpdir) / "engines.toml"
        path.write_text(content, encoding="utf-8")
        return path

    def assert_single_error_line(self, output: str, engines_path: Path, reason: str) -> None:
        self.assertNotIn("Traceback", output)
        error_lines = [
            line for line in output.splitlines() if line.startswith("   ❌ 引擎配置")
        ]
        self.assertEqual(len(error_lines), 1, output)
        line = error_lines[0]
        self.assertIn(str(engines_path), line)
        self.assertIn(reason, line)
        self.assertNotIn("sk-file", line)

    def test_each_cli_reports_missing_field_and_exits_one(self):
        for name, module, script in self.cli_modules:
            with self.subTest(cli=name):
                with tempfile.TemporaryDirectory() as tmpdir:
                    engines_path = self.write_config(tmpdir, MISSING_FIELD_CONFIG)
                    exit_code, output = run_cli(module, [script], engines_path)
                self.assertEqual(exit_code, 1, output)
                self.assert_single_error_line(output, engines_path, MISSING_FIELD_REASON)

    def test_each_cli_reports_kind_mismatch_and_exits_one(self):
        for name, module, script in self.cli_modules:
            with self.subTest(cli=name):
                with tempfile.TemporaryDirectory() as tmpdir:
                    engines_path = self.write_config(tmpdir, KIND_MISMATCH_CONFIG)
                    exit_code, output = run_cli(module, [script], engines_path)
                self.assertEqual(exit_code, 1, output)
                self.assert_single_error_line(output, engines_path, KIND_MISMATCH_REASON)

    def test_each_cli_reports_toml_syntax_error_and_exits_one(self):
        for name, module, script in self.cli_modules:
            with self.subTest(cli=name):
                with tempfile.TemporaryDirectory() as tmpdir:
                    engines_path = self.write_config(tmpdir, SYNTAX_ERROR_CONFIG)
                    exit_code, output = run_cli(module, [script], engines_path)
                self.assertEqual(exit_code, 1, output)
                self.assert_single_error_line(output, engines_path, SYNTAX_ERROR_REASON)

    def test_help_and_version_still_exit_zero_with_broken_config(self):
        for name, module, script in self.cli_modules:
            for argument in ("--help", "--version"):
                with self.subTest(cli=name, argument=argument):
                    with tempfile.TemporaryDirectory() as tmpdir:
                        engines_path = self.write_config(tmpdir, SYNTAX_ERROR_CONFIG)
                        exit_code, output = run_cli(module, [script, argument], engines_path)
                    self.assertEqual(exit_code, 0, output)
                    self.assertNotIn("Traceback", output)
                    self.assertNotIn("引擎配置", output)

    def test_valid_config_prints_bindings_without_secret(self):
        valid_config = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = "sk-secret-value"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_path = self.write_config(tmpdir, valid_config)
            with mock.patch.object(youtumd, "get_channel_videos", return_value=[]):
                exit_code, output = run_cli(youtumd, ["youtumd.py"], engines_path)
        self.assertEqual(exit_code, 0, output)
        self.assertIn("summary: 档案 deepseek / 模型 deepseek-model", output)
        self.assertNotIn("sk-secret-value", output)


if __name__ == "__main__":
    unittest.main()
