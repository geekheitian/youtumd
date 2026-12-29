"""ASR correction chunking and reasoning_effort tests against a local fake endpoint.

每个用例用标准库 http.server 在 127.0.0.1 随机端口起一个假 OpenAI 兼容端点，
记录请求体并按脚本返回响应；不改动 urllib.request.urlopen，便于验证真实请求体。
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import bilibili_tool
import subscription_runner
import youtumd as tool
from libs.ai.capabilities import CORRECTION_CHUNK_CHARS, CORRECTION_MAX_TOKENS

TITLE = "测试标题"
GLOSSARY_FRAGMENT = "保守规则"

ENGINE_FILE_TEMPLATE = """
[engines.test-engine]
kind = "openai"
base_url = "http://127.0.0.1:{port}/v1"
model = "test-model"
api_key = "sk-file"

[capabilities]
correct = "test-engine"
summary = "test-engine"
"""

REASONING_ENGINE_FILE = """
[engines.test-engine]
kind = "openai"
base_url = "http://127.0.0.1:{port}/v1"
model = "test-model"
api_key = "sk-file"
reasoning_effort = "none"

[capabilities]
correct = "test-engine"
summary = "test-engine"
"""


def completion_body(content, finish_reason="stop"):
    """Build one chat-completions reply body."""
    return {
        "choices": [
            {
                "message": {"content": content},
                "finish_reason": finish_reason,
            }
        ]
    }


def echo_chunk(index, payload):
    """Reply with the ASR chunk carried by the prompt, so 输出等于输入."""
    prompt = payload["messages"][1]["content"]
    return 200, completion_body(prompt.split("ASR 文本：\n", 1)[1].rstrip("\n"))


def chunk_of(payload):
    """Return the ASR chunk carried by one request prompt."""
    prompt = payload["messages"][1]["content"]
    return prompt.split("ASR 文本：\n", 1)[1].rstrip("\n")


class _FakeEndpointHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append(payload)
        index = len(self.server.requests) - 1
        status, body = self.server.responder(index, payload)
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        return


DISCONNECT_BEFORE_HEADERS = "disconnect-before-headers"
DISCONNECT_MID_BODY = "disconnect-mid-body"


class _DisconnectingEndpointHandler(BaseHTTPRequestHandler):
    """同 _FakeEndpointHandler，但可以让单个请求在响应头前后断连。"""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append(payload)
        index = len(self.server.requests) - 1
        reply = self.server.responder(index, payload)
        if reply == DISCONNECT_BEFORE_HEADERS:
            self._drop()
            return
        if reply == DISCONNECT_MID_BODY:
            data = json.dumps(completion_body("半截响应")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[: len(data) // 2])
            self.wfile.flush()
            self._drop()
            return
        status, body = reply
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _drop(self):
        """立即关闭连接，客户端侧表现为 RemoteDisconnected 或 IncompleteRead。"""
        self.close_connection = True
        self.connection.close()

    def log_message(self, *args):
        return


class FakeEndpoint:
    """Local OpenAI-compatible endpoint on a random 127.0.0.1 port."""

    handler_class = _FakeEndpointHandler

    def __init__(self, responder):
        self.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler_class)
        self.server.requests = self.requests
        self.server.responder = responder
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self):
        return self.server.server_address[1]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        return False


class DisconnectingFakeEndpoint(FakeEndpoint):
    """允许指定请求断连的假端点，用于覆盖远端提前关闭连接。"""

    handler_class = _DisconnectingEndpointHandler


def make_app_config(base_dir: Path) -> tool.AppConfig:
    return tool.AppConfig(
        base_dir=base_dir,
        content_subdir="01-内容",
        default_channel_url=tool.DEFAULT_CHANNEL,
        default_channel_name=tool.DEFAULT_CHANNEL_NAME,
        default_limit=1,
    )


def make_lines(count: int, line_chars: int, tag: str) -> str:
    """Build unique lines so每一行只可能出现在一个块里."""
    return "\n".join(
        f"[{tag}{index:03d}]" + "字" * (line_chars - len(f"[{tag}{index:03d}]"))
        for index in range(1, count + 1)
    )


class CorrectionEndpointMixin:
    """对假端点跑一次 correct_asr_text 并记录 stdout。"""

    printed = ""

    def run_correction(self, endpoint, engines_content, asr_text):
        """Run correct_asr_text against the fake endpoint and return its output."""
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_path = Path(tmpdir) / "engines.toml"
            engines_path.write_text(
                engines_content.format(port=endpoint.port), encoding="utf-8"
            )
            env = {"YOUTUMD_ENGINES_FILE": str(engines_path)}
            stdout = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True):
                with contextlib.redirect_stdout(stdout):
                    output = tool.correct_asr_text(
                        TITLE, asr_text, make_app_config(Path(tmpdir))
                    )
        self.printed = stdout.getvalue()
        return output


class CorrectChunkingTests(CorrectionEndpointMixin, unittest.TestCase):
    def test_long_input_is_split_into_one_request_per_chunk(self):
        asr_text = make_lines(20, 700, "L")
        self.assertGreater(len(asr_text), CORRECTION_CHUNK_CHARS)
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )
        self.assertGreater(len(expected_chunks), 1)

        with FakeEndpoint(echo_chunk) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), len(expected_chunks))
        for index, payload in enumerate(endpoint.requests):
            prompt = payload["messages"][1]["content"]
            self.assertIn(f"视频标题：{TITLE}", prompt)
            self.assertIn(GLOSSARY_FRAGMENT, prompt)
            self.assertEqual(payload["max_tokens"], CORRECTION_MAX_TOKENS)
            own_chunk = expected_chunks[index]
            self.assertIn(own_chunk, prompt)
            for other_index, other_chunk in enumerate(expected_chunks):
                if other_index == index:
                    continue
                self.assertNotIn(other_chunk, prompt)
        self.assertEqual(output, "\n".join(expected_chunks))

    def test_truncated_chunk_falls_back_alone(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )

        def responder(index, payload):
            if index == 1:
                return 200, completion_body(chunk_of(payload)[:200], "length")
            return echo_chunk(index, payload)

        with FakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 2)
        self.assertEqual(
            output,
            "\n".join([expected_chunks[0], expected_chunks[1].strip()]),
        )
        self.assertIn("片段 ASR 2/2 输出不完整（结束原因=length", self.printed)

    def test_over_compressed_chunk_falls_back_alone(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )

        def responder(index, payload):
            if index == 0:
                # 保持行数（避开行数截断判定），但长度只剩约 2%，触发压缩回退。
                shortened = "\n".join(
                    line[:20] for line in chunk_of(payload).splitlines()
                )
                return 200, completion_body(shortened)
            return echo_chunk(index, payload)

        with FakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 2)
        self.assertEqual(
            output,
            "\n".join([expected_chunks[0].strip(), expected_chunks[1]]),
        )
        self.assertIn("ASR 1/2 纠错后信息量缩水", self.printed)
        self.assertNotIn("输出不完整", self.printed)

    def test_http_error_chunk_falls_back_alone(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )

        def responder(index, payload):
            if index == 0:
                return 500, {"error": {"message": "boom"}}
            return echo_chunk(index, payload)

        with FakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 2)
        self.assertEqual(
            output,
            "\n".join([expected_chunks[0].strip(), expected_chunks[1]]),
        )
        self.assertIn("ASR 1/2 纠错不可用", self.printed)

    def test_all_chunks_fallback_skips_completion_notice(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )

        def responder(index, payload):
            return 200, completion_body(chunk_of(payload)[:200], "length")

        with FakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 2)
        self.assertEqual(
            output,
            "\n".join([expected_chunks[0].strip(), expected_chunks[1].strip()]),
        )
        self.assertNotIn("已完成 ASR 纠错", self.printed)

    def test_short_input_stays_single_request(self):
        asr_text = "Open AI 发布了新模型"
        with FakeEndpoint(echo_chunk) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)
        self.assertEqual(len(endpoint.requests), 1)
        self.assertEqual(output, asr_text)


class RemoteDisconnectTests(CorrectionEndpointMixin, unittest.TestCase):
    def test_first_chunk_disconnect_keeps_original_and_continues(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )
        self.assertEqual(len(expected_chunks), 2)

        def responder(index, payload):
            if index == 0:
                return DISCONNECT_BEFORE_HEADERS
            return echo_chunk(index, payload)

        with DisconnectingFakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), len(expected_chunks))
        second_prompt = endpoint.requests[1]["messages"][1]["content"]
        self.assertIn(expected_chunks[1], second_prompt)
        self.assertEqual(output, expected_chunks[0].strip() + "\n" + expected_chunks[1])
        self.assertIn("ASR 1/2 纠错不可用", self.printed)
        self.assertIn("连接中断", self.printed)

    def test_middle_chunk_disconnect_leaves_first_and_third_intact(self):
        asr_text = make_lines(30, 900, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )
        self.assertEqual(len(expected_chunks), 3)

        def responder(index, payload):
            if index == 1:
                return DISCONNECT_BEFORE_HEADERS
            return echo_chunk(index, payload)

        with DisconnectingFakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 3)
        for index in (0, 2):
            self.assertIn(
                expected_chunks[index],
                endpoint.requests[index]["messages"][1]["content"],
            )
        self.assertEqual(
            output,
            "\n".join(
                [
                    expected_chunks[0],
                    expected_chunks[1].strip(),
                    expected_chunks[2],
                ]
            ),
        )
        self.assertIn("ASR 2/3 纠错不可用", self.printed)
        self.assertIn("已完成 ASR 纠错", self.printed)

    def test_body_cut_before_complete_response_falls_back_alone(self):
        asr_text = make_lines(20, 700, "L")
        expected_chunks = tool.split_text_for_model(
            asr_text, max_chars=CORRECTION_CHUNK_CHARS
        )
        self.assertEqual(len(expected_chunks), 2)

        def responder(index, payload):
            if index == 0:
                return DISCONNECT_MID_BODY
            return echo_chunk(index, payload)

        with DisconnectingFakeEndpoint(responder) as endpoint:
            output = self.run_correction(endpoint, ENGINE_FILE_TEMPLATE, asr_text)

        self.assertEqual(len(endpoint.requests), 2)
        self.assertEqual(output, expected_chunks[0].strip() + "\n" + expected_chunks[1])
        self.assertIn("ASR 1/2 纠错不可用", self.printed)


class ReasoningEffortPayloadTests(unittest.TestCase):
    def run_correction(self, endpoint, engines_content, extra_env=None):
        with tempfile.TemporaryDirectory() as tmpdir:
            engines_path = Path(tmpdir) / "engines.toml"
            engines_path.write_text(
                engines_content.format(port=endpoint.port), encoding="utf-8"
            )
            env = {"YOUTUMD_ENGINES_FILE": str(engines_path)}
            env.update(extra_env or {})
            with mock.patch.dict(os.environ, env, clear=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    return tool.correct_asr_text(
                        TITLE, "Open AI 发布了新模型", make_app_config(Path(tmpdir))
                    )

    def test_configured_reasoning_effort_is_sent(self):
        with FakeEndpoint(echo_chunk) as endpoint:
            self.run_correction(endpoint, REASONING_ENGINE_FILE)
        self.assertEqual(len(endpoint.requests), 1)
        self.assertEqual(endpoint.requests[0]["reasoning_effort"], "none")

    def test_unconfigured_reasoning_effort_key_is_absent(self):
        with FakeEndpoint(echo_chunk) as endpoint:
            self.run_correction(endpoint, ENGINE_FILE_TEMPLATE)
        self.assertEqual(len(endpoint.requests), 1)
        self.assertNotIn("reasoning_effort", endpoint.requests[0])
        self.assertNotIn("thinking", endpoint.requests[0])
        self.assertNotIn("enable_thinking", endpoint.requests[0])

    def test_env_overrides_file_reasoning_effort(self):
        env = {"YOUTUMD_ENGINE_TEST_ENGINE_REASONING_EFFORT": "low"}
        with FakeEndpoint(echo_chunk) as endpoint:
            self.run_correction(endpoint, REASONING_ENGINE_FILE, env)
        self.assertEqual(endpoint.requests[0]["reasoning_effort"], "low")

    def test_empty_env_does_not_override_file_reasoning_effort(self):
        env = {"YOUTUMD_ENGINE_TEST_ENGINE_REASONING_EFFORT": ""}
        with FakeEndpoint(echo_chunk) as endpoint:
            self.run_correction(endpoint, REASONING_ENGINE_FILE, env)
        self.assertEqual(endpoint.requests[0]["reasoning_effort"], "none")


BAD_REASONING_CONFIG = """
[engines.test-engine]
kind = "openai"
base_url = "https://engine.example.test/v1"
model = "test-model"
api_key = "sk-file"
reasoning_effort = 1

[capabilities]
summary = "test-engine"
"""

BAD_REASONING_REASON = "档案 test-engine 字段 reasoning_effort 必须是字符串"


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


class ReasoningEffortConfigErrorTests(unittest.TestCase):
    cli_modules = (
        ("youtumd", tool, "youtumd.py"),
        ("bilibili_tool", bilibili_tool, "bilibili_tool.py"),
        ("subscription_runner", subscription_runner, "subscription_runner.py"),
    )

    def test_non_string_reasoning_effort_exits_one_per_cli(self):
        for name, module, script in self.cli_modules:
            with self.subTest(cli=name):
                with tempfile.TemporaryDirectory() as tmpdir:
                    engines_path = Path(tmpdir) / "engines.toml"
                    engines_path.write_text(BAD_REASONING_CONFIG, encoding="utf-8")
                    exit_code, output = run_cli(module, [script], engines_path)
                self.assertEqual(exit_code, 1, output)
                self.assertNotIn("Traceback", output)
                error_lines = [
                    line
                    for line in output.splitlines()
                    if line.startswith("   ❌ 引擎配置")
                ]
                self.assertEqual(len(error_lines), 1, output)
                self.assertIn(str(engines_path), error_lines[0])
                self.assertIn(BAD_REASONING_REASON, error_lines[0])

    def test_help_and_version_exit_zero_with_bad_reasoning_effort(self):
        for name, module, script in self.cli_modules:
            for argument in ("--help", "--version"):
                with self.subTest(cli=name, argument=argument):
                    with tempfile.TemporaryDirectory() as tmpdir:
                        engines_path = Path(tmpdir) / "engines.toml"
                        engines_path.write_text(BAD_REASONING_CONFIG, encoding="utf-8")
                        exit_code, output = run_cli(
                            module, [script, argument], engines_path
                        )
                    self.assertEqual(exit_code, 0, output)
                    self.assertNotIn("引擎配置", output)


if __name__ == "__main__":
    unittest.main()
