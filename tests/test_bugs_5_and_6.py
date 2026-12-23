"""OpenAI-compatible client error tests and strip_reasoning_markup regression tests.

The old provider-specific 429 model switch is gone; the generic client reports
HTTP errors as None so callers keep their existing fallbacks. strip_reasoning_markup
must not corrupt VTT-like timing content.
"""

import unittest
import urllib.error
from unittest import mock

from libs.ai._utils import strip_reasoning_markup
from libs.ai.openai_client import call_openai_result
from libs.engines import EngineProfile


def make_profile(api_key: str = 'fake-key') -> EngineProfile:
    return EngineProfile(
        name='deepseek',
        kind='openai',
        settings={
            'base_url': 'https://api.example.test/v1',
            'model': 'test-model',
            'api_key': api_key,
        },
    )


class OpenAIClientErrorTests(unittest.TestCase):
    """HTTP failures should return None once so capability fallbacks run."""

    def test_429_returns_none_without_model_switch(self):
        error = urllib.error.HTTPError(
            url='https://api.example.test/v1/chat/completions',
            code=429,
            msg='Too Many Requests',
            hdrs={},
            fp=None,
        )
        with mock.patch('urllib.request.urlopen', side_effect=error) as mock_urlopen:
            result = call_openai_result(
                profile=make_profile(),
                prompt='test',
                system_prompt='test',
                max_tokens=100,
                temperature=0.1,
            )
        self.assertIsNone(result)
        self.assertEqual(mock_urlopen.call_count, 1)

    def test_timeout_returns_none(self):
        with mock.patch('urllib.request.urlopen', side_effect=TimeoutError('timed out')):
            result = call_openai_result(
                profile=make_profile(),
                prompt='test',
                system_prompt='test',
                max_tokens=100,
                temperature=0.1,
            )
        self.assertIsNone(result)

    def test_urlerror_returns_none(self):
        with mock.patch('urllib.request.urlopen', side_effect=urllib.error.URLError('Connection refused')):
            result = call_openai_result(
                profile=make_profile(),
                prompt='test',
                system_prompt='test',
                max_tokens=100,
                temperature=0.1,
            )
        self.assertIsNone(result)

    def test_missing_api_key_skips_network_call(self):
        with mock.patch('urllib.request.urlopen') as mock_urlopen:
            result = call_openai_result(
                profile=make_profile(api_key=''),
                prompt='test',
                system_prompt='test',
                max_tokens=100,
                temperature=0.1,
            )
        self.assertIsNone(result)
        mock_urlopen.assert_not_called()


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
