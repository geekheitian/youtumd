"""MiniMax AI provider integration."""

import json
import os
import re
import urllib.error
import urllib.request
from typing import Optional

from libs.ai._utils import (
    RETRY_SPLIT_MIN_CHARS,
    Completion,
    detect_truncation,
    format_truncation_warning,
    preserves_enough_content,
    split_text_for_model,
    strip_reasoning_markup,
)
from libs.config import AppConfig


# 10000 字符对应约 16000 输出 token，再大会放大单块被截断的影响面。
TRANSLATION_CHUNK_CHARS = 10000


def sanitize_summary_text(summary_text: str) -> str:
    """Clean model summary output: remove prompt leakage, preambles, extra blank lines."""
    cleaned = strip_reasoning_markup(summary_text).replace('\r\n', '\n').strip()

    first_heading = cleaned.find("### 核心主题")
    if first_heading > 0:
        cleaned = cleaned[first_heading:]

    leaked_line_patterns = (
        r'^(?:、)?推理过程、草稿或中间分析\s*$',
        r'^让我整理笔记内容[:：]?\s*$',
        r'^请生成结构化摘要[:：]?\s*$',
        r'^输出要求[:：]?\s*$',
    )

    kept_lines: list[str] = []
    for line in cleaned.split('\n'):
        stripped = line.strip()
        if stripped == "## 结构化摘要":
            continue
        if any(re.fullmatch(pattern, stripped) for pattern in leaked_line_patterns):
            continue
        kept_lines.append(line.rstrip())

    cleaned = '\n'.join(kept_lines).strip()
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned


def _handle_retriable_error(
    error_code: Optional[int],
    error_detail: str,
    config: AppConfig,
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int,
) -> Optional[Completion]:
    """Handle retriable errors (429, timeout, URLError) with zh-Hans model fallback.

    Bug 5 fix: Previously only 429 had fallback; now timeout and URLError also retry
    with the zh-Hans model before giving up.
    """
    # Only retry with zh-Hans if not already on that model
    if config.minimax_model != 'zh-Hans':
        print(f"   ⚠️ MiniMax 请求失败 (HTTP {error_code}, {error_detail})，尝试降级到 zh-Hans 模型...")
        fallback_config = AppConfig(
            base_dir=config.base_dir,
            content_subdir=config.content_subdir,
            default_channel_url=config.default_channel_url,
            default_channel_name=config.default_channel_name,
            default_limit=config.default_limit,
            minimax_base_url=config.minimax_base_url,
            minimax_model='zh-Hans',
        )
        return call_minimax_result(
            prompt=prompt,
            config=fallback_config,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
        )
    print(f"   ⚠️ MiniMax 请求失败: HTTP {error_code} - {error_detail}")
    return None


def call_minimax_result(
    prompt: str,
    config: AppConfig,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[Completion]:
    """Call MiniMax chat API and return text plus finish_reason."""
    api_key = os.environ.get('MINIMAX_API_KEY', '')
    if not api_key:
        return None

    payload = {
        'model': config.minimax_model,
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': prompt},
        ],
        'max_tokens': max_tokens,
        'temperature': temperature,
    }

    request = urllib.request.Request(
        f"{config.minimax_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode('utf-8'),
        method='POST',
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        body = error.read().decode('utf-8', errors='replace')
        return _handle_retriable_error(error.code, body, config, prompt, system_prompt, max_tokens, temperature, timeout)
    except urllib.error.URLError as error:
        print(f"   ⚠️ MiniMax 连接失败: {error.reason}")
        return _handle_retriable_error(None, error.reason, config, prompt, system_prompt, max_tokens, temperature, timeout)
    except TimeoutError:
        print("   ⚠️ MiniMax 请求超时")
        return _handle_retriable_error(None, 'timeout', config, prompt, system_prompt, max_tokens, temperature, timeout)
    except json.JSONDecodeError as error:
        print(f"   ⚠️ MiniMax 响应解析失败: {error}")
        return None

    base_resp = data.get('base_resp') or {}
    status_code = base_resp.get('status_code', 0)
    if status_code not in (0, None):
        print(f"   ⚠️ MiniMax 调用失败: {base_resp.get('status_msg', 'unknown error')}")
        return None

    choices = data.get('choices') or []
    if not choices:
        print("   ⚠️ MiniMax 未返回内容")
        return None

    message = choices[0].get('message') or {}
    result_text = strip_reasoning_markup(message.get('content') or '')
    if not result_text:
        print("   ⚠️ MiniMax 返回内容为空")
        return None

    return Completion(text=result_text, finish_reason=str(choices[0].get('finish_reason') or ''))


def call_minimax(
    prompt: str,
    config: AppConfig,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[str]:
    """Call MiniMax chat API and return cleaned text result."""
    result = call_minimax_result(
        prompt=prompt,
        config=config,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
    )
    if result is None:
        return None
    return result.text


def _request_translation(chunk: str, config: AppConfig, label: str) -> Optional[Completion]:
    """Translate one chunk and keep finish_reason for completeness checks."""
    api_key = os.environ.get('MINIMAX_API_KEY', '')
    if not api_key:
        return None

    prompt = f"""请将以下英文字幕内容翻译成中文。

要求：
1. 严格保留原意，不要总结、不要删减关键事实、不要新增信息。
2. 保持原有叙述顺序和分段结构。
3. 输入行首若带时间轴或序号，必须原样保留该标记与行序。
4. 输出纯翻译结果，不要说明、不要  thinking、不要前言或结尾。

字幕内容：
{chunk}
"""

    payload = {
        'model': config.minimax_model,
        'messages': [
            {'role': 'system', 'content': '你是一个专业的中英文翻译专家。'},
            {'role': 'user', 'content': prompt},
        ],
        # Bug 4: 加大 max_tokens 匹配 10000-char chunk
        'max_tokens': 16000,
        'temperature': 0.1,
    }

    request = urllib.request.Request(
        f"{config.minimax_base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode('utf-8'),
        method='POST',
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode('utf-8'))
    except Exception as e:
        print(f"   ⚠️ 翻译片段 {label} 失败: {e}")
        return None

    base_resp = data.get('base_resp') or {}
    status_code = base_resp.get('status_code', 0)
    if status_code not in (0, None):
        print(f"   ⚠️ 翻译片段 {label} 失败: {base_resp.get('status_msg', 'unknown error')}")
        return None

    choices = data.get('choices') or []
    if not choices:
        print(f"   ⚠️ 翻译片段 {label} 无返回内容")
        return None

    # 直接从 API 返回 content，不过 strip_reasoning_markup
    #（该函数会把  thinking...</think> 内的实际内容也移除，导致翻译返回空）
    message = choices[0].get('message') or {}
    raw_content = message.get('content') or ''
    # 清洗掉  thinking...</think> 推理标签，避免混入字幕正文
    chunk_translated = strip_reasoning_markup(raw_content).strip()
    if not chunk_translated:
        print(f"   ⚠️ 翻译片段 {label} 返回为空")
        return None
    return Completion(text=chunk_translated, finish_reason=str(choices[0].get('finish_reason') or ''))


def _translate_chunk_with_retry(chunk: str, config: AppConfig, label: str) -> Optional[str]:
    """Translate a chunk, retrying once at half size when the output is cut off."""
    result = _request_translation(chunk, config, label)
    if result is None:
        return None
    if detect_truncation(chunk, result.text, result.finish_reason) is None:
        return result.text

    print(format_truncation_warning(label, chunk, result.text, result.finish_reason))
    smaller_chunks = split_text_for_model(
        chunk,
        max_chars=max(RETRY_SPLIT_MIN_CHARS, len(chunk) // 2),
    )
    if len(chunk) <= RETRY_SPLIT_MIN_CHARS or len(smaller_chunks) <= 1:
        print(f"   ⚠️ 翻译片段 {label} 无法拆小重试，回退原文")
        return chunk.strip()

    print(f"   ↪️ 翻译片段 {label} 被截断，拆成 {len(smaller_chunks)} 段后重试")
    retried_parts: list[str] = []
    for sub_index, smaller_chunk in enumerate(smaller_chunks, start=1):
        nested_label = f"{label}.{sub_index}/{len(smaller_chunks)}"
        sub_result = _request_translation(smaller_chunk, config, nested_label)
        if sub_result is None:
            print(f"   ⚠️ 翻译片段 {label} 重试失败，回退原文")
            return chunk.strip()
        sub_reason = detect_truncation(smaller_chunk, sub_result.text, sub_result.finish_reason)
        if sub_reason is not None:
            print(format_truncation_warning(nested_label, smaller_chunk, sub_result.text, sub_result.finish_reason))
            print(f"   ⚠️ 翻译片段 {label} 重试后仍不完整，回退原文")
            return chunk.strip()
        retried_parts.append(sub_result.text)
    return '\n'.join(retried_parts)


def translate_subtitle_to_chinese(subtitle_text: str, config: AppConfig) -> Optional[str]:
    """将英文字幕文本翻译为中文，直接调 API 绕过 strip_reasoning_markup（Bug 4）。"""
    api_key = os.environ.get('MINIMAX_API_KEY', '')
    if not api_key:
        return None

    chunks = split_text_for_model(subtitle_text, max_chars=TRANSLATION_CHUNK_CHARS)
    if not chunks:
        return None

    translated_parts: list[str] = []
    total = len(chunks)

    for idx, chunk in enumerate(chunks, start=1):
        if total > 1:
            print(f"   🌏 翻译字幕片段 {idx}/{total}...")
        else:
            print("   🌏 翻译字幕中...")

        chunk_translated = _translate_chunk_with_retry(chunk, config, f"{idx}/{total}")
        if chunk_translated is None:
            return None
        translated_parts.append(chunk_translated)

    print(f"   ✅ 字幕翻译完成（共 {total} 片段）")
    return '\n'.join(translated_parts)


def generate_summary_with_minimax(
    title: str,
    subtitle_text: str,
    config: AppConfig,
) -> Optional[str]:
    """Generate structured summary using MiniMax."""
    prompt = f"""请根据以下 YouTube 视频字幕生成一份适合保存到 Obsidian 的结构化中文笔记。

输出要求：
1. 总长度控制在 500-900 字
2. 使用 Markdown，严格包含以下四个三级标题：
   - ### 核心主题
   - ### 关键观点
   - ### 重要结论
   - ### 可行动点
3. "关键观点"使用 3-5 条 bullet points
4. "可行动点"使用 2-4 条 bullet points
5. 内容要去除口语重复和冗余表达，保留真正有信息量的观点
6. 不要输出 YAML、不要重复视频标题、不要写额外前言或结尾说明
7. 不要输出 <think>、推理过程、草稿或中间分析

视频标题：{title}

字幕内容：
{subtitle_text[:120000]}
"""

    summary_text = call_minimax(
        prompt=prompt,
        config=config,
        system_prompt='你是一个专业的视频内容分析师。',
        max_tokens=2200,
        temperature=0.4,
    )
    if not summary_text:
        return None

    summary_text = sanitize_summary_text(summary_text)
    if not summary_text:
        print("   ⚠️ MiniMax 返回的摘要清洗后为空")
        return None

    print(f"   🤖 已使用 {config.minimax_model} 生成摘要")
    return summary_text
