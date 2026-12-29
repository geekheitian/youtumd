"""Subtitle fidelity tests against local OpenAI-compatible and YouTube-panel servers.

外部引擎与 yt-dlp 都用本机可运行的真实服务或脚本替代，被测的请求构造、
分块、截断回退和公开入口流程按原样执行。
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import youtumd as tool
from libs.ai.capabilities import (
    CORRECTION_CHUNK_CHARS,
    ENHANCE_CHUNK_CHARS,
    TRANSLATION_CHUNK_CHARS,
)
from subscriptions import Glossary
from tests.test_correct_chunking import FakeEndpoint, completion_body as completion, make_app_config
from tests.test_transcript_panel import PanelFixtureHandler

REPO_ROOT = Path(__file__).resolve().parents[1]
TITLE_SYSTEM = "你是一个专业的中英文翻译专家。"
ENHANCE_SYSTEM = (
    "你是一个专业的字幕处理助手。只做标点恢复、分段和明确的同语识别纠错，不做翻译或内容改写。"
)
SUMMARY_SYSTEM = "你是一个专业的视频内容分析师。"
CORRECT_SYSTEM = "你是一个专业的字幕校对编辑。只做同语纠错与整理，不翻译、不改写语种。"
SUMMARY_TEXT = (
    "### 核心主题\n测试主题\n\n"
    "### 关键观点\n- 观点一\n\n"
    "### 重要结论\n结论\n\n"
    "### 可行动点\n- 行动一"
)
ENGINE_FILE_TEMPLATE = """
[engines.local-test]
kind = "openai"
base_url = "http://127.0.0.1:{port}/v1"
model = "local-test-model"
api_key = "sk-local-test"

[capabilities]
enhance = "local-test"
summary = "local-test"
translate = "local-test"
correct = "local-test"
title = "local-test"
"""
PANEL_WATCH_PAGE = (
    '<html><script>var data = {"INNERTUBE_CLIENT_VERSION":"2.20250101.00.00"};</script>'
    "PAmodern_transcript_view</html>"
)


def system_of(payload):
    """Return the system prompt carried by one chat-completions request."""
    return payload["messages"][0]["content"]


def prompt_of(payload):
    """Return the user prompt carried by one chat-completions request."""
    return payload["messages"][1]["content"]


class FakePanelServer:
    """Local transcript panel server returning one transcript cue."""

    def __init__(self, transcript_text):
        body = json.dumps(
            {
                "content": {
                    "transcriptSegmentViewModel": {
                        "timestamp": "0:00",
                        "simpleText": transcript_text,
                    }
                }
            }
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PanelFixtureHandler)
        self.server.watch_page = PANEL_WATCH_PAGE
        self.server.panel_response = body
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        return False


def write_engine_file(directory, port):
    """Write a temporary engines.toml bound to the local fake endpoint."""
    path = Path(directory) / "engines.toml"
    path.write_text(ENGINE_FILE_TEMPLATE.format(port=port), encoding="utf-8")
    return path


def run_with_engines(engines_path, callback):
    """Run one in-process capability call with only the temporary engines file configured."""
    env = {"YOUTUMD_ENGINES_FILE": str(engines_path)}
    with mock.patch.dict(os.environ, env, clear=True):
        with contextlib.redirect_stdout(io.StringIO()):
            return callback()


def write_fake_ytdlp(bin_dir, subtitle_text, video_id):
    """Write an executable fake yt-dlp that lists one English track and writes a VTT."""
    script = f"""#!{sys.executable}
import sys
from pathlib import Path

args = sys.argv[1:]
if '--flat-playlist' in args:
    print('Sample Talk|{video_id}|20260101')
    sys.exit(0)
if '--list-subs' in args:
    print('[info] Available subtitles for {video_id}:')
    print('Language Name Formats')
    print('en English vtt')
    sys.exit(0)
output = args[args.index('-o') + 1]
lang = args[args.index('--sub-langs') + 1]
vtt = 'WEBVTT\\n\\n1\\n00:00:00.000 --> 00:00:05.000\\n{subtitle_text}\\n'
Path(f'{{output}}.{{lang}}.vtt').write_text(vtt, encoding='utf-8')
print('Writing video subtitles to: ' + output)
"""
    path = Path(bin_dir) / "yt-dlp"
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)
    return path


def subprocess_env(bin_dir, engines_path, base_dir, panel_base_url, limiter_path):
    """Build an isolated subprocess environment with local service endpoints."""
    env = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "HOME": str(base_dir),
        "LANG": "en_US.UTF-8",
        "LC_ALL": "en_US.UTF-8",
        "PYTHON_DOTENV_DISABLED": "1",
        "YOUTUMD_ENGINES_FILE": str(engines_path),
        "YTSUBMD_BASE_DIR": str(base_dir),
        "YTSUBMD_YOUTUBE_BASE_URL": panel_base_url,
        "YOUTUMD_LIMITER_STATE": str(limiter_path),
    }
    python_path = os.environ.get("PYTHONPATH", "")
    if python_path:
        env["PYTHONPATH"] = python_path
    return env


def find_single_markdown(directory):
    """Return the only Markdown file written into a subtitle or summary directory."""
    files = sorted(Path(directory).glob("*.md"))
    if len(files) != 1:
        raise AssertionError(f"expected one markdown file in {directory}, found {files}")
    return files[0].read_text(encoding="utf-8")


class RegularPathCliTests(unittest.TestCase):
    def test_cli_regular_path_corrects_within_single_enhance_request(self):
        transcript = (
            "a few years ago i hiked up mount kilamanjaro the highest mountain in africa "
            "and i wrote a 50,000-word novel in 30 days"
        )
        enhanced = (
            "A few years ago, I hiked up Mount Kilimanjaro, the highest mountain in Africa, "
            "and I wrote a 50,000-word novel in 30 days."
        )

        def responder(index, payload):
            system = system_of(payload)
            if system == TITLE_SYSTEM:
                return 200, completion("短讲标题", "stop")
            if system == ENHANCE_SYSTEM:
                return 200, completion(enhanced, "stop")
            if system == SUMMARY_SYSTEM:
                return 200, completion(SUMMARY_TEXT, "stop")
            raise AssertionError(f"unexpected system prompt: {system}")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine, FakePanelServer(transcript) as panel:
                engine_path = write_engine_file(tmpdir, engine.port)
                bin_dir = Path(tmpdir) / "bin"
                bin_dir.mkdir()
                write_fake_ytdlp(bin_dir, "unused", "vid123")
                env = subprocess_env(
                    bin_dir,
                    engine_path,
                    Path(tmpdir) / "out",
                    panel.base_url,
                    Path(tmpdir) / "limiter.json",
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "youtumd.py"),
                        "--channel",
                        "https://www.youtube.com/@Sample/videos",
                        "--limit",
                        "1",
                        "--base-dir",
                        str(Path(tmpdir) / "out"),
                        "--transcript-source",
                        "panel",
                    ],
                    cwd=tmpdir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                subtitle_md = find_single_markdown(
                    Path(tmpdir) / "out" / "01-内容" / "Sample" / "字幕"
                )
                summary_md = find_single_markdown(
                    Path(tmpdir) / "out" / "01-内容" / "Sample" / "摘要"
                )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(engine.requests), 3)
        systems = [system_of(payload) for payload in engine.requests]
        self.assertEqual(systems, [TITLE_SYSTEM, ENHANCE_SYSTEM, SUMMARY_SYSTEM])
        self.assertNotIn(CORRECT_SYSTEM, systems)
        enhance_prompt = prompt_of(engine.requests[1])
        self.assertIn(transcript, enhance_prompt)
        self.assertIn("禁止翻译", enhance_prompt)
        self.assertIn("同音/近音词", enhance_prompt)
        self.assertIn("Mount Kilimanjaro", subtitle_md)
        self.assertIn("### 核心主题", summary_md)


class EnhancePromptAndFallbackTests(unittest.TestCase):
    def test_split_long_line_prefers_sentence_boundaries(self):
        sentences = [
            f"Sentence number {index} carries lecture content for chunk testing."
            for index in range(1, 401)
        ]
        original = " ".join(sentences)
        chunks = tool.split_text_for_model(original, max_chars=ENHANCE_CHUNK_CHARS)

        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), ENHANCE_CHUNK_CHARS)
            self.assertTrue(chunk.endswith("."), chunk[-60:])
        self.assertEqual(" ".join(chunks), original)

    def test_split_preserves_unspaced_sentences_and_decimal_points(self):
        original = ''.join(f'第{index}组测量值是3.14米。' for index in range(1100))
        chunks = tool.split_text_for_model(original, max_chars=ENHANCE_CHUNK_CHARS)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(chunk.endswith('。') for chunk in chunks))
        self.assertEqual(''.join(chunks), original)

    def test_enhance_keeps_mixed_language_proper_nouns_and_casing(self):
        original = (
            "今天我们聊 openai api 和 GitHub Copilot，也提到 mount kilamanjaro "
            "和 self-confidence 这些词"
        )
        enhanced = (
            "今天我们聊 OpenAI API 和 GitHub Copilot，也提到 Mount Kilimanjaro "
            "和 self-confidence 这些词。"
        )

        def responder(index, payload):
            return 200, completion(enhanced, "stop")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.enhance_subtitle_text(
                        "混合语种标题", original, make_app_config(Path(tmpdir))
                    ),
                )

        self.assertEqual(output, enhanced)
        self.assertEqual(len(engine.requests), 1)
        prompt = prompt_of(engine.requests[0])
        self.assertIn(original, prompt)
        self.assertIn("混合语种内容按原样保留各语种", prompt)
        self.assertIn("专名、人名、地名、品牌名、术语", prompt)
        self.assertEqual(system_of(engine.requests[0]), ENHANCE_SYSTEM)

    def test_enhance_rejects_language_switch_and_falls_back(self):
        original = (
            "this english subtitle keeps its language and should never be translated "
            "by the enhancement step even when the model answers in chinese"
        )
        translated = (
            "这段英文字幕必须保持原语言，增强步骤不允许把内容翻译成中文，"
            "即使模型返回了中文译文，也应回退到原始字幕文本。"
        )

        def responder(index, payload):
            return 200, completion(translated, "stop")

        with tempfile.TemporaryDirectory() as tmpdir, FakeEndpoint(responder) as engine:
            engine_path = write_engine_file(tmpdir, engine.port)
            stdout = io.StringIO()
            env = {"YOUTUMD_ENGINES_FILE": str(engine_path)}
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(stdout):
                output = tool.enhance_subtitle_text(
                    "English Title", original, make_app_config(Path(tmpdir))
                )

        self.assertEqual(output, original)
        self.assertEqual(len(engine.requests), 1)
        self.assertIn("增强后语种改变", stdout.getvalue())

    def test_chinese_with_product_name_rejects_full_translation(self):
        original = (
            '今天我们演示如何在 GitHub 上处理项目中的问题，先打开需要检查的仓库，'
            '找到问题列表，再按照日期排序并核对每一条记录。'
        )
        translated = (
            'Today we look at GitHub issues. First, open the repository, '
            'then sort the issues by date and review every entry.'
        )

        def responder(index, payload):
            return 200, completion(translated, 'stop')

        with tempfile.TemporaryDirectory() as tmpdir, FakeEndpoint(responder) as engine:
            config = make_app_config(Path(tmpdir))
            output = run_with_engines(
                write_engine_file(tmpdir, engine.port),
                lambda: tool.enhance_subtitle_text('项目管理', original, config),
            )
        self.assertEqual(output, original)
        self.assertEqual(len(engine.requests), 1)

    def test_enhance_chunks_long_input_and_retries_truncated_chunk_once(self):
        original = " ".join(f"word{index:05d}" for index in range(1800))
        chunks = tool.split_text_for_model(original, max_chars=ENHANCE_CHUNK_CHARS)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(
            all(len(chunk) > ENHANCE_CHUNK_CHARS // 2 for chunk in chunks)
        )

        def responder(index, payload):
            return 200, completion("截断", "length")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.enhance_subtitle_text(
                        "长字幕标题", original, make_app_config(Path(tmpdir))
                    ),
                )

        self.assertEqual(len(engine.requests), len(chunks) * 2)
        self.assertEqual(output.split("\n\n"), [chunk.strip() for chunk in chunks])
        self.assertNotIn("截断", output)


class CorrectionTests(unittest.TestCase):
    def test_correct_keeps_english_proper_nouns_and_language(self):
        original = (
            "last year i hiked up mount kilamanjaro and wrote a 50,000-word novel "
            "with openai api"
        )
        corrected = (
            "Last year I hiked up Mount Kilimanjaro and wrote a 50,000-word novel "
            "with OpenAI API."
        )

        def responder(index, payload):
            return 200, completion(corrected, "stop")

        glossary = Glossary(
            preferred_terms=["Kilimanjaro"],
            alias_map={"kilamanjaro": "Kilimanjaro"},
            keep_original=["OpenAI"],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.correct_asr_text(
                        "ASR Title",
                        original,
                        make_app_config(Path(tmpdir)),
                        glossary,
                    ),
                )

        self.assertEqual(output, corrected)
        self.assertEqual(len(engine.requests), 1)
        prompt = prompt_of(engine.requests[0])
        self.assertIn("严格保留输入文本的语言，禁止翻译或转换语种", prompt)
        self.assertIn("kilamanjaro -> Kilimanjaro", prompt)
        self.assertNotIn("中文字幕正文", prompt)
        self.assertEqual(system_of(engine.requests[0]), CORRECT_SYSTEM)

    def test_correct_keeps_mixed_language_text(self):
        original = (
            "今天我们讨论 openai api 和 GitHub Copilot，last year i hiked "
            "mount kilamanjaro 的问题"
        )
        corrected = (
            "今天我们讨论 OpenAI API 和 GitHub Copilot，last year I hiked "
            "Mount Kilimanjaro 的问题。"
        )

        def responder(index, payload):
            return 200, completion(corrected, "stop")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.correct_asr_text(
                        "混合语种标题", original, make_app_config(Path(tmpdir))
                    ),
                )

        self.assertEqual(output, corrected)
        self.assertEqual(len(engine.requests), 1)
        prompt = prompt_of(engine.requests[0])
        self.assertIn("混合语种内容按原样保留各语种", prompt)
        self.assertIn(original, prompt)

    def test_correct_rejects_translation_even_when_length_passes(self):
        original = (
            "last year i hiked up mount kilamanjaro and wrote a long novel "
            "about computer science and daily habits for thirty days"
        )
        translated = (
            "去年我徒步登上了乞力马扎罗山，并在三十天里写了一本关于计算机科学和日常习惯的长篇小说，"
            "这段中文译文长度足以绕过信息量缩水检查，但语种已经改变，因此必须回退原文。"
            "为了确保长度检查通过，这里再补充一段完全属于中文的说明文字，内容仍然是关于这段字幕的处理规则。"
        )
        self.assertGreaterEqual(len(translated), len(original) * 0.85)

        def responder(index, payload):
            return 200, completion(translated, "stop")

        with tempfile.TemporaryDirectory() as tmpdir, FakeEndpoint(responder) as engine:
            engine_path = write_engine_file(tmpdir, engine.port)
            stdout = io.StringIO()
            env = {"YOUTUMD_ENGINES_FILE": str(engine_path)}
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(stdout):
                output = tool.correct_asr_text(
                    "English Title", original, make_app_config(Path(tmpdir))
                )

        self.assertEqual(output, original)
        self.assertEqual(len(engine.requests), 1)
        self.assertIn("纠错后语种改变", stdout.getvalue())

    def test_correct_chunks_long_input_with_one_request_per_chunk(self):
        original = "\n".join(
            f"[{index:03d}]" + "word" * 180 for index in range(1, 19)
        )
        chunks = tool.split_text_for_model(original, max_chars=CORRECTION_CHUNK_CHARS)
        self.assertGreater(len(chunks), 1)

        def responder(index, payload):
            prompt = prompt_of(payload)
            chunk = prompt.split("ASR 文本：\n", 1)[1].rstrip("\n")
            return 200, completion(chunk, "stop")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.correct_asr_text(
                        "长 ASR 标题", original, make_app_config(Path(tmpdir))
                    ),
                )

        self.assertEqual(len(engine.requests), len(chunks))
        self.assertEqual(output, "\n".join(chunks))


class ExplicitTranslationTests(unittest.TestCase):
    def test_translate_chunks_long_input_with_one_request_per_chunk(self):
        original = " ".join(f"word{index:05d}" for index in range(2200))
        chunks = tool.split_text_for_model(original, max_chars=TRANSLATION_CHUNK_CHARS)
        self.assertGreater(len(chunks), 1)

        def responder(index, payload):
            prompt = prompt_of(payload)
            chunk = prompt.split("字幕内容：\n", 1)[1].rstrip("\n")
            return 200, completion("译" + chunk, "stop")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                output = run_with_engines(
                    engine_path,
                    lambda: tool.translate_subtitle_to_chinese(
                        original, make_app_config(Path(tmpdir))
                    ),
                )

        self.assertEqual(len(engine.requests), len(chunks))
        self.assertEqual(output, "\n".join("译" + chunk for chunk in chunks))
        self.assertIn("翻译成中文", prompt_of(engine.requests[0]))

    def test_subscription_translate_path_translates_then_enhances(self):
        english = (
            "a few years ago i felt stuck in a rut so i tried something new for 30 days"
        )
        translated = (
            "几年前我觉得自己陷入了停滞，于是我尝试连续 30 天做一件新事情，"
            "并把这段经历记录下来提醒自己每天坚持。"
        )
        enhanced = (
            "几年前，我觉得自己陷入了停滞，于是我尝试连续 30 天做一件新事情，"
            "并把这段经历记录下来，提醒自己每天坚持。"
        )

        def responder(index, payload):
            system = system_of(payload)
            prompt = prompt_of(payload)
            if system == TITLE_SYSTEM and "视频标题" in prompt:
                return 200, completion("短讲标题", "stop")
            if system == TITLE_SYSTEM and "英文字幕内容" in prompt:
                return 200, completion(translated, "stop")
            if system == ENHANCE_SYSTEM:
                return 200, completion(enhanced, "stop")
            if system == SUMMARY_SYSTEM:
                return 200, completion(SUMMARY_TEXT, "stop")
            raise AssertionError(f"unexpected request: {system} {prompt[:80]}")

        with tempfile.TemporaryDirectory() as tmpdir:
            with FakeEndpoint(responder) as engine:
                engine_path = write_engine_file(tmpdir, engine.port)
                bin_dir = Path(tmpdir) / "bin"
                bin_dir.mkdir()
                write_fake_ytdlp(bin_dir, english, "vid123")
                subscriptions_path = Path(tmpdir) / "subscriptions.yaml"
                subscriptions_path.write_text(
                    "subscriptions:\n"
                    "  - platform: youtube\n"
                    "    name: Sample\n"
                    "    url: https://www.youtube.com/@Sample/videos\n"
                    "    limit: 1\n"
                    "    subtitle_strategy: translate\n",
                    encoding="utf-8",
                )
                env = subprocess_env(
                    bin_dir,
                    engine_path,
                    Path(tmpdir) / "out",
                    "http://127.0.0.1:9",
                    Path(tmpdir) / "limiter.json",
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "subscription_runner.py"),
                        "--subscriptions-file",
                        str(subscriptions_path),
                        "--all-subscriptions",
                        "--base-dir",
                        str(Path(tmpdir) / "out"),
                        "--status-json",
                        str(Path(tmpdir) / "status.json"),
                        "--status-html",
                        str(Path(tmpdir) / "status.html"),
                    ],
                    cwd=tmpdir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                subtitle_md = find_single_markdown(
                    Path(tmpdir) / "out" / "01-内容" / "Sample" / "字幕"
                )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(engine.requests), 4)
        systems = [system_of(payload) for payload in engine.requests]
        self.assertEqual(
            systems,
            [TITLE_SYSTEM, TITLE_SYSTEM, ENHANCE_SYSTEM, SUMMARY_SYSTEM],
        )
        self.assertNotIn(CORRECT_SYSTEM, systems)
        self.assertIn("英文字幕内容", prompt_of(engine.requests[1]))
        self.assertIn(translated, prompt_of(engine.requests[2]))
        self.assertIn(enhanced, subtitle_md)
        self.assertIn("language: translate-zh", subtitle_md)


def generate_local_summary(replies):
    def responder(index, payload):
        return replies[min(index, len(replies) - 1)]

    with tempfile.TemporaryDirectory() as tmpdir, FakeEndpoint(responder) as engine:
        engine_path = write_engine_file(tmpdir, engine.port)
        config = make_app_config(Path(tmpdir))
        context = tool.build_channel_context(tool.DEFAULT_CHANNEL, config)
        markdown = run_with_engines(
            engine_path,
            lambda: tool.generate_summary(
                "测试标题",
                "video123",
                "write 1667 words a day to finish a 50,000-word novel in 30 days",
                context,
                config,
                {"compact": "20260101", "display": "2026-01-01"},
            ),
        )
    return markdown, engine.requests


class SummaryPromptTests(unittest.TestCase):
    def test_summary_prompt_requires_numeric_unit_and_uncertainty_fidelity(self):
        markdown, requests = generate_local_summary([(200, completion(SUMMARY_TEXT, "stop"))])
        self.assertEqual(len(requests), 1)
        prompt = prompt_of(requests[0])
        self.assertIn("数字与专有名词必须与字幕原文一致", prompt)
        self.assertIn("words 译为“词”", prompt)
        self.assertIn("looked like this", prompt)
        self.assertIn("不得猜测画面内容", prompt)
        self.assertIn("保留原文的不确定性、推测和玩笑语气", prompt)
        self.assertIn("不得把近似描述写成绝对事实", prompt)
        self.assertIn("### 核心主题", markdown)
        self.assertEqual(system_of(requests[0]), SUMMARY_SYSTEM)

    def test_summary_keeps_long_unpunctuated_list_without_retry(self):
        body = SUMMARY_TEXT.replace('测试主题', '讨论实验结果。' * 140)
        body += '\n- 记录观察\n- 分析数据，复核结论'
        response = '<think>草稿</think>\n## 结构化摘要\n' + body
        markdown, requests = generate_local_summary([(200, completion(response, 'stop'))])
        self.assertEqual(len(requests), 1)
        self.assertIn(body, markdown)
        self.assertNotIn('草稿', markdown)

    def test_summary_keeps_quoted_and_formatted_endings(self):
        body = SUMMARY_TEXT.replace('测试主题', '讨论实验结果。' * 140)
        body += '。\n- 记录观察。\n- 整理结果，**问自己「还需要什么？」**'
        markdown, requests = generate_local_summary([(200, completion(body, 'stop'))])
        self.assertEqual(len(requests), 1)
        self.assertIn(body, markdown)

    def test_summary_retries_abrupt_stop_once_and_uses_only_complete_reply(self):
        body = SUMMARY_TEXT.replace('测试主题', '讨论实验结果。' * 140)
        body += '。\n- 记录观察。\n- 汇总实验数据，并逐项分析所有观'
        markdown, requests = generate_local_summary([
            (200, completion(body, 'stop')),
            (200, completion(SUMMARY_TEXT, 'stop')),
        ])
        self.assertEqual(len(requests), 2)
        self.assertIn('请压缩篇幅', prompt_of(requests[1]))
        self.assertIn(SUMMARY_TEXT, markdown)
        self.assertNotIn('汇总实验数据', markdown)

    def test_summary_rejects_length_and_empty_last_section_then_falls_back(self):
        markdown, requests = generate_local_summary([
            (200, completion(SUMMARY_TEXT + '。', 'length')),
            (200, completion(SUMMARY_TEXT.split('- 行动一')[0], 'stop')),
        ])
        self.assertEqual(len(requests), 2)
        self.assertIn('## 内容摘要', markdown)
        self.assertNotIn('测试主题', markdown)

    def test_summary_does_not_retry_failed_http_request(self):
        markdown, requests = generate_local_summary([(503, {'error': 'unavailable'})])
        self.assertEqual(len(requests), 1)
        self.assertIn('## 内容摘要', markdown)


if __name__ == "__main__":
    unittest.main()
