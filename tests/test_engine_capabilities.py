"""End-to-end capability routing tests through a stubbed OpenAI-compatible endpoint."""

import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import youtumd as tool


ENGINE_FILE = """
[engines.test-engine]
kind = "openai"
base_url = "https://engine.example.test/v1"
model = "test-model"
api_key = "test-secret-key"

[capabilities]
enhance = "test-engine"
summary = "test-engine"
translate = "test-engine"
correct = "test-engine"
title = "test-engine"
"""

MULTI_ENGINE_FILE = """
[engines.deepseek]
kind = "openai"
base_url = "https://primary.example.test/v1"
model = "primary-model"
api_key = "primary-key"

[engines.deepseek-alt]
kind = "openai"
base_url = "https://alt.example.test/v1"
model = "alt-model"
api_key = "alt-key"

[capabilities]
enhance = "deepseek"
summary = "deepseek"
translate = "deepseek"
correct = "deepseek"
title = "deepseek"
"""


class FakeResponse:
    def __init__(self, content: str, finish_reason: str = "stop"):
        payload = {
            "choices": [
                {
                    "message": {"content": content},
                    "finish_reason": finish_reason,
                }
            ]
        }
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._body


def make_app_config(base_dir: Path) -> tool.AppConfig:
    return tool.AppConfig(
        base_dir=base_dir,
        content_subdir="01-内容",
        default_channel_url=tool.DEFAULT_CHANNEL,
        default_channel_name=tool.DEFAULT_CHANNEL_NAME,
        default_limit=1,
    )


class EngineCapabilityRoutingTests(unittest.TestCase):
    def open_engines_file(self, tmpdir: str, content: str) -> str:
        path = Path(tmpdir) / "engines.toml"
        path.write_text(content, encoding="utf-8")
        return str(path)

    def assert_request_from_profile(
        self,
        mock_urlopen,
        expected_url: str,
        expected_model: str,
        expected_key: str,
    ):
        request = mock_urlopen.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        headers = dict(request.header_items())
        self.assertEqual(request.full_url, expected_url)
        self.assertEqual(payload["model"], expected_model)
        self.assertEqual(headers.get("Authorization"), f"Bearer {expected_key}")

    @mock.patch("urllib.request.urlopen")
    def test_enhance_uses_bound_profile(self, mock_urlopen):
        subtitle_text = "这是一段需要整理的字幕内容" * 20
        enhanced = subtitle_text + "。"
        mock_urlopen.return_value = FakeResponse(enhanced)
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, ENGINE_FILE)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                output = tool.enhance_subtitle_text(
                    "测试标题", subtitle_text, make_app_config(Path(tmpdir))
                )
        self.assertEqual(output, enhanced)
        self.assert_request_from_profile(
            mock_urlopen,
            "https://engine.example.test/v1/chat/completions",
            "test-model",
            "test-secret-key",
        )

    @mock.patch("urllib.request.urlopen")
    def test_summary_uses_bound_profile(self, mock_urlopen):
        summary_body = (
            "### 核心主题\n测试摘要\n\n"
            "### 关键观点\n- 观点一\n\n"
            "### 重要结论\n结论\n\n"
            "### 可行动点\n- 行动一"
        )
        mock_urlopen.return_value = FakeResponse(summary_body)
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, ENGINE_FILE)
            config = make_app_config(Path(tmpdir))
            context = tool.build_channel_context(tool.DEFAULT_CHANNEL, config)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                markdown = tool.generate_summary(
                    "测试标题",
                    "video123",
                    "字幕内容",
                    context,
                    config,
                    {"compact": "20260101", "display": "2026-01-01"},
                )
        self.assertIn("### 核心主题", markdown)
        self.assertIn("summary_provider: test-engine", markdown)
        self.assert_request_from_profile(
            mock_urlopen,
            "https://engine.example.test/v1/chat/completions",
            "test-model",
            "test-secret-key",
        )

    @mock.patch("urllib.request.urlopen")
    def test_translate_uses_bound_profile(self, mock_urlopen):
        subtitle_text = "hello world this is the subtitle body " * 10
        translated = "这是字幕翻译结果。" * 10
        mock_urlopen.return_value = FakeResponse(translated)
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, ENGINE_FILE)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                output = tool.translate_subtitle_to_chinese(
                    subtitle_text, make_app_config(Path(tmpdir))
                )
        self.assertEqual(output, translated)
        self.assert_request_from_profile(
            mock_urlopen,
            "https://engine.example.test/v1/chat/completions",
            "test-model",
            "test-secret-key",
        )

    @mock.patch("urllib.request.urlopen")
    def test_correct_uses_bound_profile(self, mock_urlopen):
        asr_text = "Open AI 发布了新模型" * 20
        corrected = "OpenAI 发布了新模型" * 20
        mock_urlopen.return_value = FakeResponse(corrected)
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, ENGINE_FILE)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                output = tool.correct_asr_text(
                    "测试标题", asr_text, make_app_config(Path(tmpdir))
                )
        self.assertEqual(output, corrected)
        self.assert_request_from_profile(
            mock_urlopen,
            "https://engine.example.test/v1/chat/completions",
            "test-model",
            "test-secret-key",
        )

    @mock.patch("urllib.request.urlopen")
    def test_title_uses_bound_profile(self, mock_urlopen):
        mock_urlopen.return_value = FakeResponse("翻译后的标题")
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, ENGINE_FILE)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                output = tool.translate_to_chinese("Original English Title")
        self.assertEqual(output, "翻译后的标题")
        self.assert_request_from_profile(
            mock_urlopen,
            "https://engine.example.test/v1/chat/completions",
            "test-model",
            "test-secret-key",
        )

    @mock.patch("urllib.request.urlopen")
    def test_capability_env_override_routes_to_alternate_profile(self, mock_urlopen):
        subtitle_text = "hello world this is the subtitle body"
        mock_urlopen.return_value = FakeResponse("这是翻译结果")
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, MULTI_ENGINE_FILE)
            env = {
                "YOUTUMD_ENGINES_FILE": engines_file,
                "YOUTUMD_CAPABILITY_TRANSLATE": "deepseek-alt",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                output = tool.translate_subtitle_to_chinese(
                    subtitle_text, make_app_config(Path(tmpdir))
                )
        self.assertEqual(output, "这是翻译结果")
        self.assert_request_from_profile(
            mock_urlopen,
            "https://alt.example.test/v1/chat/completions",
            "alt-model",
            "alt-key",
        )

    def test_unconfigured_capabilities_use_original_fallbacks(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_file = str(Path(tmpdir) / "missing-engines.toml")
            config = make_app_config(Path(tmpdir))
            context = tool.build_channel_context(tool.DEFAULT_CHANNEL, config)
            env = {"YOUTUMD_ENGINES_FILE": missing_file}
            with mock.patch.dict(os.environ, env, clear=True):
                enhanced = tool.enhance_subtitle_text("标题", "原始字幕内容", config)
                translated = tool.translate_subtitle_to_chinese("hello", config)
                corrected = tool.correct_asr_text("标题", "原始转写", config)
                title = tool.translate_to_chinese("Original Title")
                summary = tool.generate_summary(
                    "标题",
                    "video123",
                    "字幕内容",
                    context,
                    config,
                    {"compact": "20260101", "display": "2026-01-01"},
                )
        self.assertEqual(enhanced, "原始字幕内容")
        self.assertIsNone(translated)
        self.assertEqual(corrected, "原始转写")
        self.assertEqual(title, "Original Title")
        self.assertIn("## 内容摘要", summary)

    def test_local_asr_profile_feeds_getters_and_env_overrides(self):
        local_file = """
[engines.local]
kind = "local_asr"
python = "/usr/bin/python3"
model = "small"
browser_executable = "/usr/bin/chrome"
playwright_require = "playwright-core"
work_dir = ""
probe_url = "https://www.youtube.com/robots.txt"
capture_seconds = 45
warmup_seconds = 3
max_seconds = 1800
navigation_timeout_seconds = 60
capture_retries = 2
network_timeout_seconds = 15

[capabilities]
transcribe = "local"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, local_file)
            env = {
                "YOUTUMD_ENGINES_FILE": engines_file,
                "YTSUBMD_ASR_MODEL": "large",
                "YTSUBMD_ASR_CAPTURE_SECONDS": "60",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(tool.get_asr_model_name(), "large")
                self.assertEqual(tool.get_asr_capture_seconds(), 60)
                self.assertEqual(tool.get_asr_navigation_timeout_seconds(), 60)
                self.assertEqual(tool.get_playwright_require_target(), "playwright-core")

    @mock.patch("urllib.request.urlopen")
    def test_missing_api_key_falls_back_without_request(self, mock_urlopen):
        no_key_file = """
[engines.test-engine]
kind = "openai"
base_url = "https://engine.example.test/v1"
model = "test-model"
api_key = ""

[capabilities]
enhance = "test-engine"
translate = "test-engine"
title = "test-engine"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, no_key_file)
            config = make_app_config(Path(tmpdir))
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                enhanced = tool.enhance_subtitle_text("标题", "原始字幕内容", config)
                translated = tool.translate_subtitle_to_chinese("hello", config)
                title = tool.translate_to_chinese("Original Title")
        self.assertEqual(enhanced, "原始字幕内容")
        self.assertIsNone(translated)
        self.assertEqual(title, "Original Title")
        mock_urlopen.assert_not_called()

    @mock.patch("urllib.request.urlopen")
    def test_primary_429_falls_back_to_secondary_profile(self, mock_urlopen):
        fallback_file = """
[engines.primary]
kind = "openai"
base_url = "https://primary.example.test/v1"
model = "primary-model"
api_key = "primary-key"

[engines.backup]
kind = "openai"
base_url = "https://backup.example.test/v1"
model = "backup-model"
api_key = "backup-key"

[capabilities]
title = ["primary", "backup"]
"""
        rate_limit_error = urllib.error.HTTPError(
            "https://primary.example.test/v1/chat/completions",
            429,
            "Too Many Requests",
            {},
            io.BytesIO(b'{"error":{"code":"weekly_credit_limit"}}'),
        )
        mock_urlopen.side_effect = [rate_limit_error, FakeResponse("中文标题")]
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_file = self.open_engines_file(tmpdir, fallback_file)
            with mock.patch.dict(
                os.environ, {"YOUTUMD_ENGINES_FILE": engines_file}, clear=True
            ):
                translated = tool.translate_to_chinese("English Title")
        self.assertEqual(translated, "中文标题")
        self.assertEqual(mock_urlopen.call_count, 2)
        first_req = mock_urlopen.call_args_list[0].args[0]
        second_req = mock_urlopen.call_args_list[1].args[0]
        self.assertEqual(first_req.full_url, "https://primary.example.test/v1/chat/completions")
        self.assertEqual(second_req.full_url, "https://backup.example.test/v1/chat/completions")
        self.assertEqual(json.loads(second_req.data.decode("utf-8"))["model"], "backup-model")


if __name__ == "__main__":
    unittest.main()
