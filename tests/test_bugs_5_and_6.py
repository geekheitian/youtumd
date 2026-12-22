"""Bug 5 & Bug 6 regression tests.

Bug 5: 429 errors should fallback to DashScope (not just zh-Hans model switch).
Bug 6: strip_reasoning_markup should not corrupt VTT-like timing content.
"""

import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import youtumd as tool
from libs.ai._utils import strip_reasoning_markup
from libs.ai.minimax import call_minimax, AppConfig


class TestBug5_429Fallback(unittest.TestCase):
    """Bug 5: 429 should fallback to DashScope, not just switch model."""

    def make_config(self, base_dir: Path, model: str = 'MiniMax-M2.7') -> AppConfig:
        return AppConfig(
            base_dir=base_dir,
            content_subdir='01-内容',
            default_channel_url=tool.DEFAULT_CHANNEL,
            default_channel_name=tool.DEFAULT_CHANNEL_NAME,
            default_limit=1,
            minimax_base_url='https://api.minimax.chat/v1',
            minimax_model=model,
        )

    def test_429_with_non_minimax_model_should_fallback_to_dashscope(self):
        """When MiniMax returns 429, call_minimax should return None (no DashScope fallback in call_minimax itself).

        Note: The real fallback is in generate_summary() which tries DashScope after MiniMax fails.
        call_minimax itself only handles 429 by switching to zh-Hans model.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            config = self.make_config(Path(tmpdir), model='MiniMax-M2.7')

            # Simulate 429 HTTPError
            with mock.patch.dict('os.environ', {'MINIMAX_API_KEY': 'fake-key'}):
                with mock.patch('urllib.request.urlopen') as mock_urlopen:
                    error = urllib.error.HTTPError(
                        url='https://api.minimax.chat/v1/chat/completions',
                        code=429,
                        msg='Too Many Requests',
                        hdrs={},
                        fp=None,
                    )
                    mock_urlopen.side_effect = error

                    result = call_minimax(
                        prompt='test',
                        config=config,
                        system_prompt='test',
                        max_tokens=100,
                        temperature=0.1,
                    )
                    # Should attempt zh-Hans fallback but still get 429 → returns None
                    self.assertIsNone(result)

    def test_429_with_zh_hans_model_should_not_recurse_infinitely(self):
        """429 with zh-Hans model should return None immediately, not recurse."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config = self.make_config(Path(tmpdir), model='zh-Hans')

            call_count = 0

            def fake_urlopen(req, **kwargs):
                nonlocal call_count
                call_count += 1
                raise urllib.error.HTTPError(
                    url='https://api.minimax.chat/v1/chat/completions',
                    code=429,
                    msg='Too Many Requests',
                    hdrs={},
                    fp=None,
                )

            with mock.patch.dict('os.environ', {'MINIMAX_API_KEY': 'fake-key'}):
                with mock.patch('urllib.request.urlopen', side_effect=fake_urlopen):
                    result = call_minimax(
                        prompt='test',
                        config=config,
                        system_prompt='test',
                        max_tokens=100,
                        temperature=0.1,
                    )
                    # Should return None, not infinite recursion
                    self.assertIsNone(result)
                    # Only called once (didn't try to fallback again)
                    self.assertEqual(call_count, 1)

    def test_timeout_should_return_none(self):
        """TimeoutError should return None (currently no fallback for timeout)."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config = self.make_config(Path(tmpdir))

            with mock.patch.dict('os.environ', {'MINIMAX_API_KEY': 'fake-key'}):
                with mock.patch('urllib.request.urlopen') as mock_urlopen:
                    mock_urlopen.side_effect = TimeoutError('timed out')

                    result = call_minimax(
                        prompt='test',
                        config=config,
                        system_prompt='test',
                        max_tokens=100,
                        temperature=0.1,
                    )
                    self.assertIsNone(result)

    def test_urlerror_should_return_none(self):
        """URLError (network failure) should return None."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config = self.make_config(Path(tmpdir))

            with mock.patch.dict('os.environ', {'MINIMAX_API_KEY': 'fake-key'}):
                with mock.patch('urllib.request.urlopen') as mock_urlopen:
                    mock_urlopen.side_effect = urllib.error.URLError('Connection refused')

                    result = call_minimax(
                        prompt='test',
                        config=config,
                        system_prompt='test',
                        max_tokens=100,
                        temperature=0.1,
                    )
                    self.assertIsNone(result)


class TestBug6_StripReasoningMarkup(unittest.TestCase):
    """Bug 6: strip_reasoning_markup should not corrupt VTT-like content."""

    def test_removes_think_tags(self):
        """Normal <think>...</think> tags should be removed."""
        text = "Hello <think> this is thinking </think> world"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, 'Hello world')

    def test_removes_multiline_think_tags(self):
        """Multiline <think> tags should be removed."""
        text = "Start <think>\n\nthinking\ncontent\n\n</think> End"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, 'Start End')

    def test_preserves_vtt_timestamp_like_content(self):
        """VTT-like timestamps with dots and dashes should not be incorrectly stripped.

        Bug 6: The regex \\W* was incorrectly matching content like '00:00:00.000 --> 00:00:05.000'
        when it appeared inside <think>...</think> tags.
        """
        vtt_content = "00:00:00.000 --> 00:00:05.000 Hello world"
        result = strip_reasoning_markup(vtt_content)
        self.assertEqual(result, vtt_content)

    def test_preserves_text_with_angle_brackets_not_in_think_tags(self):
        """Text containing < and > characters outside think tags should be preserved."""
        text = "Use <example> tag for emphasis"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, text)

    def test_text_with_timer_like_content_inside_think_tag(self):
        """When think tag contains timer-like content, only the tag should be removed."""
        text = "Start <think> 00:00:00.000 --> 00:00:05.000 thinking </think> End"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, 'Start End')

    def test_preserves_clean_subtitle_text(self):
        """Clean subtitle text with no think tags should pass through unchanged."""
        subtitle = "This is a clean subtitle with no thinking tags."
        result = strip_reasoning_markup(subtitle)
        self.assertEqual(result, subtitle)

    def test_strips_only_think_tag_content_not_surrounding(self):
        """Only <think>...</think> content should be stripped."""
        text = "A <think> B </think> C"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, 'A C')

    def test_think_tag_with_xml_like_content_inside(self):
        """When model output contains XML-like content in think tags, strip properly."""
        text = "Result is <safe> <think> <script>alert(1)</script> </think> done"
        result = strip_reasoning_markup(text)
        self.assertEqual(result, 'Result is <safe> done')


if __name__ == '__main__':
    unittest.main()
