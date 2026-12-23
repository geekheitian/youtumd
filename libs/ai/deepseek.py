"""DeepSeek AI provider integration (OpenAI-compatible API).

DeepSeek uses the same API format as OpenAI, so this module follows
the standard chat/completions pattern with minimal overhead.
"""

import json
import os
import re
import urllib.error
import urllib.request
from typing import List, Optional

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


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_DEEPSEEK_MODEL = "deepseek-v4-flash"
# 与分块大小 10000 字符匹配；CJK 输出约 1–2 token/字，8000 为下限。
DEEPSEEK_ENHANCE_MAX_TOKENS = 8000
# 10000 字符块约需 10000–20000 输出 token，配合 8000 上限存在截断风险；
# 截断后按一半大小重试，单块输出才有余量完整覆盖输入。
DEEPSEEK_CHUNK_CHARS = 10000


def call_deepseek_result(
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[Completion]:
    """Call DeepSeek chat API and return text plus finish_reason."""
    api_key = os.environ.get('DEEPSEEK_API_KEY', '')
    if not api_key:
        return None

    base_url = os.environ.get('DEEPSEEK_BASE_URL', DEFAULT_DEEPSEEK_BASE_URL).rstrip('/')
    model = os.environ.get('DEEPSEEK_MODEL', DEFAULT_DEEPSEEK_MODEL)

    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': prompt},
        ],
        'max_tokens': max_tokens,
        'temperature': temperature,
    }

    request = urllib.request.Request(
        f"{base_url}/chat/completions",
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
        print(f"   ⚠️ DeepSeek 请求失败 (HTTP {error.code}): {body[:200]}")
        return None
    except urllib.error.URLError as error:
        print(f"   ⚠️ DeepSeek 连接失败: {error.reason}")
        return None
    except TimeoutError:
        print("   ⚠️ DeepSeek 请求超时")
        return None
    except json.JSONDecodeError as error:
        print(f"   ⚠️ DeepSeek 响应解析失败: {error}")
        return None

    error_obj = data.get('error')
    if error_obj:
        print(f"   ⚠️ DeepSeek API 错误: {error_obj.get('message', str(error_obj))}")
        return None

    choices = data.get('choices') or []
    if not choices:
        print("   ⚠️ DeepSeek 未返回内容")
        return None

    choice = choices[0]
    finish_reason = str(choice.get('finish_reason') or '')

    message = choice.get('message') or {}
    result_text = strip_reasoning_markup(message.get('content') or '')
    if not result_text:
        print("   ⚠️ DeepSeek 返回内容为空")
        return None

    return Completion(text=result_text, finish_reason=finish_reason)


def call_deepseek(
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[str]:
    """Call DeepSeek chat API (OpenAI-compatible) and return cleaned text result."""
    result = call_deepseek_result(
        prompt=prompt,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
    )
    if result is None:
        return None
    if result.finish_reason == 'length':
        print("   ⚠️ DeepSeek 输出因 max_tokens 被截断 (finish_reason=length)")
    return result.text


def generate_summary_with_deepseek(
    title: str,
    subtitle_text: str,
) -> Optional[str]:
    """Generate structured summary using DeepSeek."""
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

    summary_text = call_deepseek(
        prompt=prompt,
        system_prompt='你是一个专业的视频内容分析师。',
        # 1200 对偏长中文摘要偏紧（CJK≈1–2 tok/字），易 finish_reason=length 截断
        max_tokens=2200,
        temperature=0.4,
    )
    if not summary_text:
        return None

    summary_text = _sanitize_summary_text(summary_text)
    if not summary_text:
        print("   ⚠️ DeepSeek 返回的摘要清洗后为空")
        return None

    model = os.environ.get('DEEPSEEK_MODEL', DEFAULT_DEEPSEEK_MODEL)
    print(f"   🤖 已使用 {model} 生成摘要")
    return summary_text


def _request_chunk_enhancement(title: str, chunk: str) -> Optional[Completion]:
    """Ask DeepSeek to add punctuation and paragraph breaks to one chunk."""
    prompt = f"""你是 YouTube 视频字幕处理助手。请对以下字幕内容进行两项处理：

1. 添加标点符号（句号、逗号等）—— 原始字幕无标点，需恢复
2. 根据语义分段，在段落之间加空行

要求：
- 严格保留所有原文词汇，不要改写、不要总结、不要删减
- 只加标点和分段，不改变任何文字内容
- 如果原文有明显的分段意图，使用空行分隔
- 输入行首若带时间轴或序号，必须原样保留该标记与行序
- 输出纯处理后的文本，不要加任何说明或标记

视频标题：{title}

字幕内容：
{chunk}
"""
    return call_deepseek_result(
        prompt=prompt,
        system_prompt='你是一个专业的字幕处理助手。只做标点恢复和分段，不做任何内容修改。',
        max_tokens=DEEPSEEK_ENHANCE_MAX_TOKENS,
        temperature=0.1,
    )


def _retry_truncated_chunk(
    title: str,
    chunk: str,
    max_chars: int,
    chunk_label: str,
) -> Optional[List[str]]:
    """Retry a truncated chunk once at half size; None means fall back."""
    smaller_chunks = split_text_for_model(
        chunk,
        max_chars=max(RETRY_SPLIT_MIN_CHARS, max_chars // 2),
    )
    if len(chunk) <= RETRY_SPLIT_MIN_CHARS or len(smaller_chunks) <= 1:
        return None

    print(f"   ↪️ 字幕片段 {chunk_label} 被截断，拆成 {len(smaller_chunks)} 段后重试")
    retried_parts: List[str] = []
    for sub_index, smaller_chunk in enumerate(smaller_chunks, start=1):
        nested_label = f"{chunk_label}.{sub_index}/{len(smaller_chunks)}"
        result = _request_chunk_enhancement(title, smaller_chunk)
        if result is None:
            return None
        reason = detect_truncation(smaller_chunk, result.text, result.finish_reason)
        if reason is not None:
            print(format_truncation_warning(nested_label, smaller_chunk, result.text, result.finish_reason))
            return None
        if not preserves_enough_content(smaller_chunk, result.text):
            print(f"   ⚠️ 字幕片段 {nested_label} 增强后信息量缩水明显，保留原始片段")
            retried_parts.append(smaller_chunk.strip())
            continue
        retried_parts.append(result.text)
    return retried_parts


def _enhance_chunk_with_deepseek(
    title: str,
    chunk: str,
    max_chars: int,
    chunk_label: str,
) -> Optional[List[str]]:
    """Enhance one chunk; truncated output falls back to the original text."""
    result = _request_chunk_enhancement(title, chunk)
    if result is None:
        return None
    reason = detect_truncation(chunk, result.text, result.finish_reason)
    if reason is None and preserves_enough_content(chunk, result.text):
        return [result.text]
    if reason is None:
        print(f"   ⚠️ 字幕片段 {chunk_label} 增强后信息量缩水明显，保留原始片段")
        return [chunk.strip()]

    print(format_truncation_warning(chunk_label, chunk, result.text, result.finish_reason))
    retried_parts = _retry_truncated_chunk(title, chunk, max_chars, chunk_label)
    if retried_parts is None:
        print(f"   ⚠️ 字幕片段 {chunk_label} 重试后仍不完整，回退原文")
        return [chunk.strip()]
    return retried_parts


def enhance_subtitle_text_with_deepseek(
    title: str,
    subtitle_text: str,
) -> Optional[str]:
    """Use DeepSeek to add punctuation and paragraph breaks to subtitle text."""
    if not subtitle_text or len(subtitle_text.strip()) < 50:
        print("   ⚠️ 字幕内容过短，跳过优化")
        return subtitle_text

    chunks = split_text_for_model(subtitle_text, max_chars=DEEPSEEK_CHUNK_CHARS)
    if not chunks:
        return None

    enhanced_parts: list[str] = []
    total = len(chunks)

    for idx, chunk in enumerate(chunks, start=1):
        if total > 1:
            print(f"   ✨ 优化字幕片段 {idx}/{total}")
        else:
            print("   ✨ 优化字幕中...")

        chunk_parts = _enhance_chunk_with_deepseek(title, chunk, DEEPSEEK_CHUNK_CHARS, f"{idx}/{total}")
        if chunk_parts is None:
            print(f"   ⚠️ 字幕片段 {idx}/{total} 优化失败，使用原始文本")
            enhanced_parts.append(chunk)
            continue
        enhanced_parts.extend(chunk_parts)

    if not enhanced_parts:
        return subtitle_text

    model = os.environ.get('DEEPSEEK_MODEL', DEFAULT_DEEPSEEK_MODEL)
    print(f"   ✅ 已使用 {model} 优化字幕标点和分段")
    return '\n\n'.join(enhanced_parts)


def _sanitize_summary_text(summary_text: str) -> str:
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
