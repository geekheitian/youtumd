"""Text capability pipelines built on the OpenAI-compatible client."""

from __future__ import annotations

from typing import List, Optional

from libs.ai import (
    RETRY_SPLIT_MIN_CHARS,
    SUMMARY_FIDELITY_RULES,
    Completion,
    openai_client,
    detect_truncation,
    format_truncation_warning,
    preserves_enough_content,
    sanitize_summary_text,
    split_text_for_model,
    summary_is_complete,
    switches_language_script,
)
from libs.engines import EngineProfile

# 10000 字符块约需 10000–20000 输出 token，配合 8000 上限存在截断风险；
# 截断后按一半大小重试，单块输出才有余量完整覆盖输入。
ENHANCE_CHUNK_CHARS = 10000
ENHANCE_MAX_TOKENS = 8000
TRANSLATION_CHUNK_CHARS = 10000
TRANSLATION_MAX_TOKENS = 16000
SUMMARY_MAX_TOKENS = 2200
# 纠错按长度分块：整段请求在开启推理的档案上会用满 max_tokens 并因
# finish_reason=length 整段回退，分块后单块截断只损失该块。
CORRECTION_CHUNK_CHARS = 10000
CORRECTION_MAX_TOKENS = 12000


def generate_summary_with_profile(
    profile: EngineProfile,
    title: str,
    subtitle_text: str,
    source_label: str,
) -> Optional[str]:
    """Generate a structured summary with the supplied openai profile."""
    prompt = f"""请根据以下 {source_label} 视频字幕生成一份适合保存到 Obsidian 的结构化中文笔记。

输出要求：
1. 总长度控制在 500-900 字
2. 使用 Markdown，严格包含以下四个三级标题：
   - ### 核心主题
   - ### 关键观点
   - ### 重要结论
   - ### 可行动点
3. “关键观点”使用 3-5 条 bullet points
4. “可行动点”使用 2-4 条 bullet points
5. 内容要去除口语重复和冗余表达，保留真正有信息量的观点
6. 不要输出 YAML、不要重复视频标题、不要写额外前言或结尾说明
7. 不要输出 <think>、推理过程、草稿或中间分析
{SUMMARY_FIDELITY_RULES}

视频标题：{title}

字幕内容：
{subtitle_text[:120000]}
"""
    for attempt in range(2):
        result = openai_client.call_openai_result(
            profile=profile,
            prompt=prompt,
            system_prompt="你是一个专业的视频内容分析师。",
            max_tokens=SUMMARY_MAX_TOKENS,
            temperature=0.4,
        )
        if result is None:
            return None
        cleaned = sanitize_summary_text(result.text)
        if summary_is_complete(cleaned, result.finish_reason):
            print(f"   🤖 已使用 {profile.name} / {profile.text('model')} 生成摘要")
            return cleaned
        if attempt == 0:
            print(f"   ⚠️ {profile.name} 摘要疑似截断，重试一次")
            prompt += "\n请压缩篇幅，确保四节完整，每条可行动点写成完整句子并以句号结束。"
    print(f"   ⚠️ {profile.name} 重试后摘要仍不完整，放弃使用")
    return None


def enhance_subtitle_text_with_profile(
    profile: EngineProfile,
    title: str,
    subtitle_text: str,
) -> Optional[str]:
    """Add punctuation and paragraph breaks to subtitle text via an engine profile."""
    if not subtitle_text or len(subtitle_text.strip()) < 50:
        print("   ⚠️ 字幕内容过短，跳过优化")
        return subtitle_text

    chunks = split_text_for_model(subtitle_text, max_chars=ENHANCE_CHUNK_CHARS)
    if not chunks:
        return None

    enhanced_parts: List[str] = []
    total = len(chunks)
    for index, chunk in enumerate(chunks, start=1):
        label = f"{index}/{total}"
        if total > 1:
            print(f"   ✨ 优化字幕片段 {label}")
        else:
            print("   ✨ 优化字幕中...")
        chunk_parts = enhance_subtitle_chunk_with_profile(
            profile=profile,
            title=title,
            chunk=chunk,
            chunk_label=label,
            max_chars=ENHANCE_CHUNK_CHARS,
        )
        if chunk_parts is None:
            print(f"   ⚠️ 字幕片段 {label} 优化失败，使用原始文本")
            enhanced_parts.append(chunk)
            continue
        enhanced_parts.extend(chunk_parts)

    if not enhanced_parts:
        return subtitle_text
    print(f"   ✅ 已使用 {profile.name} / {profile.text('model')} 优化字幕标点和分段")
    return "\n\n".join(enhanced_parts)


def enhance_subtitle_chunk_with_profile(
    profile: EngineProfile,
    title: str,
    chunk: str,
    chunk_label: str,
    max_chars: int,
) -> Optional[List[str]]:
    """Enhance one chunk; truncated output retries once then falls back to the original."""
    result = _request_chunk_enhancement(profile, title, chunk)
    if result is None:
        return None

    reason = detect_truncation(chunk, result.text, result.finish_reason)
    if reason is None and switches_language_script(chunk, result.text):
        print(f"   ⚠️ 字幕片段 {chunk_label} 增强后语种改变，保留原始片段")
        return [chunk.strip()]
    if reason is None and preserves_enough_content(chunk, result.text):
        return [result.text]
    if reason is None:
        print(f"   ⚠️ 字幕片段 {chunk_label} 增强后信息量缩水明显，保留原始片段")
        return [chunk.strip()]

    print(format_truncation_warning(chunk_label, chunk, result.text, result.finish_reason))
    retried_parts = _retry_truncated_chunk(profile, title, chunk, max_chars, chunk_label)
    if retried_parts is None:
        print(f"   ⚠️ 字幕片段 {chunk_label} 重试后仍不完整，回退原文")
        return [chunk.strip()]
    return retried_parts


def _request_chunk_enhancement(
    profile: EngineProfile,
    title: str,
    chunk: str,
) -> Optional[Completion]:
    """Ask the profile model to add punctuation and paragraph breaks to one chunk."""
    prompt = f"""你是 YouTube 视频字幕处理助手。请对以下字幕内容进行三项处理：

1. 添加标点符号（句号、逗号等）—— 原始字幕无标点，需恢复
2. 根据语义分段，在段落之间加空行
3. 修正上下文中能明确判断的识别错误（如同音/近音词、专名拼写、大小写）

要求：
- 严格保留原文语言，禁止翻译或转换语种；混合语种内容按原样保留各语种
- 根据上下文检查同音误字和固定搭配，保留原文字形（简体或繁体）和数字单位
- 除明确的识别错误外，保留原文词汇，不要改写、不要总结、不要删减
- 专名、人名、地名、品牌名、术语按常见或上下文确定的写法修正，无法确定时保留原词
- 只做标点、分段和明确的同语纠错，不新增原文没有的信息
- 如果原文有明显的分段意图，使用空行分隔
- 输入行首若带时间轴或序号，必须原样保留该标记与行序
- 输出纯处理后的文本，不要加任何说明或标记

视频标题：{title}

字幕内容：
{chunk}
"""
    return openai_client.call_openai_result(
        profile=profile,
        prompt=prompt,
        system_prompt="你是一个专业的字幕处理助手。只做标点恢复、分段和明确的同语识别纠错，不做翻译或内容改写。",
        max_tokens=ENHANCE_MAX_TOKENS,
        temperature=0.1,
    )


def _retry_truncated_chunk(
    profile: EngineProfile,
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
        result = _request_chunk_enhancement(profile, title, smaller_chunk)
        if result is None:
            return None
        reason = detect_truncation(smaller_chunk, result.text, result.finish_reason)
        if reason is not None:
            print(
                format_truncation_warning(
                    nested_label, smaller_chunk, result.text, result.finish_reason
                )
            )
            return None
        if switches_language_script(smaller_chunk, result.text):
            print(f"   ⚠️ 字幕片段 {nested_label} 增强后语种改变，保留原始片段")
            retried_parts.append(smaller_chunk.strip())
            continue
        if not preserves_enough_content(smaller_chunk, result.text):
            print(f"   ⚠️ 字幕片段 {nested_label} 增强后信息量缩水明显，保留原始片段")
            retried_parts.append(smaller_chunk.strip())
            continue
        retried_parts.append(result.text)
    return retried_parts


def translate_subtitle_with_profile(
    profile: EngineProfile,
    subtitle_text: str,
) -> Optional[str]:
    """Translate subtitle text chunk by chunk with truncation fallback to the original chunk."""
    chunks = split_text_for_model(subtitle_text, max_chars=TRANSLATION_CHUNK_CHARS)
    if not chunks:
        return None

    translated_parts: List[str] = []
    total = len(chunks)
    for index, chunk in enumerate(chunks, start=1):
        if total > 1:
            print(f"   🌏 翻译字幕片段 {index}/{total}...")
        else:
            print("   🌏 翻译字幕中...")
        chunk_translated = _translate_chunk_with_retry(profile, chunk, f"{index}/{total}")
        if chunk_translated is None:
            return None
        translated_parts.append(chunk_translated)

    print(f"   ✅ 字幕翻译完成（共 {total} 片段）")
    return "\n".join(translated_parts)


def _request_translation(
    profile: EngineProfile,
    chunk: str,
    label: str,
) -> Optional[Completion]:
    """Translate one chunk and keep finish_reason for completeness checks."""
    prompt = f"""请将以下英文字幕内容翻译成中文。

要求：
1. 严格保留原意，不要总结、不要删减关键事实、不要新增信息。
2. 保持原有叙述顺序和分段结构。
3. 输入行首若带时间轴或序号，必须原样保留该标记与行序。
4. 输出纯翻译结果，不要说明、不要 <think>、不要前言或结尾。

字幕内容：
{chunk}
"""
    result = openai_client.call_openai_result(
        profile=profile,
        prompt=prompt,
        system_prompt="你是一个专业的中英文翻译专家。",
        max_tokens=TRANSLATION_MAX_TOKENS,
        temperature=0.1,
    )
    if result is None:
        print(f"   ⚠️ 翻译片段 {label} 失败")
        return None
    return result


def _translate_chunk_with_retry(
    profile: EngineProfile,
    chunk: str,
    label: str,
) -> Optional[str]:
    """Translate a chunk, retrying once at half size when the output is cut off."""
    result = _request_translation(profile, chunk, label)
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
    retried_parts: List[str] = []
    for sub_index, smaller_chunk in enumerate(smaller_chunks, start=1):
        nested_label = f"{label}.{sub_index}/{len(smaller_chunks)}"
        sub_result = _request_translation(profile, smaller_chunk, nested_label)
        if sub_result is None:
            print(f"   ⚠️ 翻译片段 {label} 重试失败，回退原文")
            return chunk.strip()
        sub_reason = detect_truncation(
            smaller_chunk, sub_result.text, sub_result.finish_reason
        )
        if sub_reason is not None:
            print(
                format_truncation_warning(
                    nested_label, smaller_chunk, sub_result.text, sub_result.finish_reason
                )
            )
            print(f"   ⚠️ 翻译片段 {label} 重试后仍不完整，回退原文")
            return chunk.strip()
        retried_parts.append(sub_result.text)
    return "\n".join(retried_parts)
