"""Regression tests for truncated subtitle chunk output.

A chunk whose model reply stops at the token limit used to be written back as
if complete, so the saved subtitle lost its tail. These tests cover the pure
truncation detector, the per-chunk fallback in the OpenAI-compatible client,
and the translation path.
"""

import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

import youtumd as tool
from libs.ai import (
    Completion,
    enhance_subtitle_chunk_with_profile,
    enhance_subtitle_text_with_profile,
    translate_subtitle_with_profile,
)
from libs.ai import _utils
from libs.engines import EngineProfile


MARKED_LINES = '\n'.join(
    f'[00:00:{index:02d}] 第{index}行字幕内容' for index in range(1, 9)
)


def make_config() -> tool.AppConfig:
    return tool.AppConfig(
        base_dir=Path('/tmp'),
        content_subdir='01-内容',
        default_channel_url=tool.DEFAULT_CHANNEL,
        default_channel_name=tool.DEFAULT_CHANNEL_NAME,
        default_limit=1,
    )


def make_profile() -> EngineProfile:
    return EngineProfile(
        name='deepseek',
        kind='openai',
        settings={
            'base_url': 'https://api.example.test/v1',
            'model': 'test-model',
            'api_key': 'test-key',
        },
    )


class DetectTruncationTests(unittest.TestCase):
    def test_finish_reason_length_is_truncation(self):
        reason = _utils.detect_truncation('原始字幕', '原始字幕', 'length')
        self.assertEqual(reason, 'finish_reason=length')

    def test_line_count_collapse_is_truncation(self):
        original = '\n'.join(f'第{index}行内容' for index in range(10))
        output = '第1行内容\n第2行内容'
        reason = _utils.detect_truncation(original, output, 'stop')
        self.assertIn('line_count=2/10', reason)

    def test_missing_timeline_markers_is_truncation(self):
        output = '\n'.join(f'整理后的第{index}行' for index in range(1, 9))
        reason = _utils.detect_truncation(MARKED_LINES, output, 'stop')
        self.assertIn('line_markers=0/8', reason)

    def test_complete_output_has_no_reason(self):
        self.assertIsNone(_utils.detect_truncation(MARKED_LINES, MARKED_LINES, 'stop'))

    def test_warning_contains_block_and_line_counts(self):
        warning = _utils.format_truncation_warning(
            '3/7',
            MARKED_LINES,
            '[00:00:01] 第1行字幕内容',
            'length',
        )
        self.assertIn('3/7', warning)
        self.assertIn('输入行数=8', warning)
        self.assertIn('输出行数=1', warning)
        self.assertIn('结束原因=length', warning)


class ChunkFallbackTests(unittest.TestCase):
    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_truncated_chunk_falls_back_to_original(self, mock_call):
        mock_call.return_value = Completion(text='前两行\n第三行', finish_reason='length')
        result = enhance_subtitle_chunk_with_profile(
            profile=make_profile(),
            title='测试标题',
            chunk=MARKED_LINES,
            chunk_label='1/2',
            max_chars=1800,
        )
        self.assertEqual(result, [MARKED_LINES.strip()])

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_retry_still_truncated_logs_and_falls_back(self, mock_call):
        chunk = '\n'.join('[00:00:01] ' + '字幕内容' * 30 for _ in range(8))
        truncated = '[00:00:01] 前两行\n第二行'
        mock_call.return_value = Completion(text=truncated, finish_reason='length')

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = enhance_subtitle_chunk_with_profile(
                profile=make_profile(),
                title='测试标题',
                chunk=chunk,
                chunk_label='2/3',
                max_chars=1800,
            )

        self.assertEqual(result, [chunk.strip()])
        logs = output.getvalue()
        self.assertIn('片段 2/3', logs)
        self.assertIn('输入行数=8', logs)
        self.assertIn('输出行数=2', logs)
        self.assertIn('结束原因=length', logs)

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_complete_chunk_output_is_used_unchanged(self, mock_call):
        chunk = '原始字幕内容，需要补充标点。'
        mock_call.return_value = Completion(text='原始字幕内容，需要补充标点。', finish_reason='stop')
        result = enhance_subtitle_chunk_with_profile(
            profile=make_profile(),
            title='测试标题',
            chunk=chunk,
            chunk_label='1/1',
            max_chars=1800,
        )
        self.assertEqual(result, ['原始字幕内容，需要补充标点。'])


class WholeSubtitleFallbackTests(unittest.TestCase):
    def build_two_chunks(self):
        first = '被截断的片段 ' + '甲' * 6000 + ' [00:00:01]'
        second = '乙' * 6000 + ' [00:05:00]'
        return first, second, f'{first} {second}'

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_truncated_chunk_keeps_lines_and_timeline_while_other_chunk_enhances(self, mock_call):
        first, _second, subtitle_text = self.build_two_chunks()
        enhanced_second = '乙' * 5980 + '。 [00:05:00]'

        def fake_call(**kwargs):
            if '乙' in kwargs['prompt']:
                return Completion(text=enhanced_second, finish_reason='stop')
            return Completion(text='只保留第一句。', finish_reason='length')

        mock_call.side_effect = fake_call
        output = enhance_subtitle_text_with_profile(
            profile=make_profile(),
            title='测试标题',
            subtitle_text=subtitle_text,
        )

        blocks = output.split('\n\n')
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0], first.strip())
        self.assertEqual(blocks[1], enhanced_second)
        self.assertEqual(
            output.count('[00:'),
            subtitle_text.count('[00:'),
        )

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_retry_success_replaces_truncated_output(self, mock_call):
        chunk = '被截断的片段 ' + '甲' * 6000
        retried = '甲' * 5000 + '。'
        calls = {'count': 0}

        def fake_call(**kwargs):
            calls['count'] += 1
            if calls['count'] == 1:
                return Completion(text='只保留第一句。', finish_reason='length')
            return Completion(text=retried, finish_reason='stop')

        mock_call.side_effect = fake_call
        output = enhance_subtitle_text_with_profile(
            profile=make_profile(),
            title='测试标题',
            subtitle_text=chunk,
        )
        self.assertIn(retried, output)
        self.assertNotEqual(output.strip(), chunk.strip())


class RealSplitFallbackTests(unittest.TestCase):
    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_real_split_keeps_lines_and_half_body_falls_back(self, mock_call):
        subtitle_text = '\n'.join(
            f'[00:00:{index:02d}] 字' for index in range(1, 61)
        )
        chunks = tool.split_text_for_model(subtitle_text)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].count('\n'), 59)

        half_body = '\n'.join(
            f'[00:00:{index:02d}] 字' for index in range(1, 31)
        )
        self.assertEqual(
            _utils.detect_truncation(chunks[0], half_body, 'stop'),
            'line_count=30/60',
        )

        mock_call.return_value = Completion(text=half_body, finish_reason='stop')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = enhance_subtitle_text_with_profile(
                profile=make_profile(),
                title='测试标题',
                subtitle_text=subtitle_text,
            )

        self.assertEqual(result, subtitle_text.strip())
        self.assertEqual(result.count('\n') + 1, 60)
        self.assertEqual(mock_call.call_count, 1)
        logs = output.getvalue()
        self.assertIn('输入行数=60', logs)
        self.assertIn('输出行数=30', logs)
        self.assertIn('结束原因=stop', logs)


class OpenAIChunkFallbackTests(unittest.TestCase):
    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_truncated_chunk_falls_back_to_original(self, mock_call):
        chunk = '原始字幕' * 80
        mock_call.return_value = Completion(text='只输出前半段', finish_reason='length')
        output = enhance_subtitle_text_with_profile(make_profile(), '测试标题', chunk)
        self.assertEqual(output, chunk)

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_retry_shrunk_subchunk_falls_back_to_original(self, mock_call):
        chunk = '甲' * 6000
        calls = {'count': 0}

        def fake_call(**kwargs):
            calls['count'] += 1
            if calls['count'] == 1:
                return Completion(text='只保留前半段', finish_reason='length')
            return Completion(text='缩水内容', finish_reason='stop')

        mock_call.side_effect = fake_call
        output = enhance_subtitle_text_with_profile(make_profile(), '测试标题', chunk)
        self.assertNotIn('缩水内容', output)
        self.assertEqual(output.replace('\n\n', ''), chunk)

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_single_line_half_body_with_stop_finish_reason_falls_back(self, mock_call):
        lines = [
            f'这是第{index}句话字幕内容需要整理并补充标点'
            for index in range(1, 61)
        ]
        subtitle_text = tool.build_subtitle_text(lines)
        self.assertNotIn('\n', subtitle_text)
        self.assertGreater(len(subtitle_text), 1000)

        mock_call.return_value = Completion(
            text=subtitle_text[:len(subtitle_text) // 2],
            finish_reason='stop',
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = enhance_subtitle_text_with_profile(make_profile(), '测试标题', subtitle_text)

        self.assertEqual(result, subtitle_text)
        self.assertIn('增强后信息量缩水明显', output.getvalue())

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_single_line_complete_output_is_used_unchanged(self, mock_call):
        lines = [
            f'这是第{index}句话字幕内容需要整理并补充标点'
            for index in range(1, 61)
        ]
        subtitle_text = tool.build_subtitle_text(lines)
        enhanced = subtitle_text.replace('内容', '内容，')
        mock_call.return_value = Completion(text=enhanced, finish_reason='stop')

        result = enhance_subtitle_text_with_profile(make_profile(), '测试标题', subtitle_text)
        self.assertEqual(result, enhanced)

    @mock.patch('libs.ai.openai_client.call_openai_result')
    def test_complete_output_is_used_unchanged(self, mock_call):
        chunk = '原始字幕内容需要整理，' * 8
        mock_call.return_value = Completion(text=chunk, finish_reason='stop')
        output = enhance_subtitle_text_with_profile(make_profile(), '测试标题', chunk)
        self.assertEqual(output, chunk)


class TranslationFallbackTests(unittest.TestCase):
    def test_truncated_translation_falls_back_to_original_chunk(self):
        payload = {
            'choices': [
                {
                    'message': {'content': '只翻译了前半句'},
                    'finish_reason': 'length',
                }
            ],
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(payload).encode('utf-8')

        text = 'hello world this is the subtitle body'
        with mock.patch('libs.ai.openai_client.urllib.request.urlopen', return_value=FakeResponse()):
            output = translate_subtitle_with_profile(make_profile(), text)
        self.assertEqual(output, text)


if __name__ == '__main__':
    unittest.main()
