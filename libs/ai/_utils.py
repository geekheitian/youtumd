"""Internal text processing utilities for AI provider integrations."""

import re
from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class Completion:
    """One provider reply with the status signals needed to judge completeness."""

    text: str
    finish_reason: str


# 输出行数低于输入的 60% 视为截断。标点与分段只会把相邻短行合并成段，
# 正常整理不会丢掉四成以上的行；低于该比例通常意味着尾部成段缺失。
TRUNCATION_MIN_LINE_RATIO = 0.6
# 输入少于 3 行时行数比例波动过大（2 行丢 1 行就是 50%），不参与行数判定。
TRUNCATION_MIN_LINE_COUNT = 3
# 输入里有 2 行以上带时间轴/序号标记时，输出必须保留同等数量；单行偶发
# 被改写属于正常编辑，不作为截断证据。
TRUNCATION_MIN_MARKER_LINES = 2
# 小于 800 字符的块拆分后每段不足 400 字符，语义不完整且模型收益低，
# 因此截断后只对超过该长度的块做一次拆小重试。
RETRY_SPLIT_MIN_CHARS = 800
LINE_MARKER_PATTERN = re.compile(
    r'^\s*(?:\[?(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?\]?|\d{1,4}[.、)）])\s*'
)


def strip_reasoning_markup(text: str) -> str:
    """Remove <think>...</think> thinking block markers from model output."""
    return re.sub(r'<think>.*?</think>\s*', '', text, flags=re.DOTALL).strip()


def normalize_text_for_length_check(text: str) -> str:
    """Normalize text for content-length comparison."""
    return re.sub(r'\s+', '', text).strip()


def preserves_enough_content(
    original_text: str,
    enhanced_text: str,
    min_ratio: float = 0.7,
) -> bool:
    """Check whether enhanced text significantly compressed the original content."""
    original_normalized = normalize_text_for_length_check(original_text)
    enhanced_normalized = normalize_text_for_length_check(enhanced_text)
    if not original_normalized:
        return True
    return len(enhanced_normalized) >= len(original_normalized) * min_ratio


def split_text_for_model(text: str, max_chars: int = 1800) -> List[str]:
    """Split long text into chunks suitable for model API calls, keeping line breaks.

    行结构是截断判定的依据：模型只回半截正文时，输出行数会明显少于输入。
    """
    units: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if len(line) <= max_chars:
            units.append(line)
            continue
        units.extend(_pack_words(line.split(), max_chars))

    return _pack_units(units, max_chars, '\n')


def _pack_words(words: List[str], max_chars: int) -> List[str]:
    pieces: List[str] = []
    for word in words:
        if len(word) <= max_chars:
            pieces.append(word)
            continue
        pieces.extend(word[index:index + max_chars] for index in range(0, len(word), max_chars))
    return _pack_units(pieces, max_chars, ' ')


def _pack_units(units: List[str], max_chars: int, separator: str) -> List[str]:
    chunks: List[str] = []
    current_units: List[str] = []
    current_length = 0
    for unit in units:
        extra_length = len(unit) + (1 if current_units else 0)
        if current_units and current_length + extra_length > max_chars:
            chunks.append(separator.join(current_units))
            current_units = []
            current_length = 0
            extra_length = len(unit)
        current_units.append(unit)
        current_length += extra_length
    if current_units:
        chunks.append(separator.join(current_units))
    return chunks


def count_content_lines(text: str) -> int:
    """Count non-empty lines, treating a whitespace-only text as zero lines."""
    return sum(1 for line in text.splitlines() if line.strip())


def count_marker_lines(text: str) -> int:
    """Count lines that start with a timeline stamp or a sequence number."""
    return sum(
        1
        for line in text.splitlines()
        if line.strip() and LINE_MARKER_PATTERN.match(line)
    )


def detect_truncation(
    original_text: str,
    output_text: str,
    finish_reason: str,
) -> Optional[str]:
    """Return a reason when a chunk output is incomplete, else None.

    The checks cover the three ways a chunk loses its body: the provider stops
    at the token limit, the output keeps too few lines, or the timeline /
    sequence markers carried by the input disappear.
    """
    if finish_reason == 'length':
        return 'finish_reason=length'
    original_lines = count_content_lines(original_text)
    output_lines = count_content_lines(output_text)
    if original_lines >= TRUNCATION_MIN_LINE_COUNT:
        if output_lines < original_lines * TRUNCATION_MIN_LINE_RATIO:
            return f'line_count={output_lines}/{original_lines}'
    original_markers = count_marker_lines(original_text)
    if original_markers >= TRUNCATION_MIN_MARKER_LINES:
        output_markers = count_marker_lines(output_text)
        if output_markers < original_markers:
            return f'line_markers={output_markers}/{original_markers}'
    return None


def format_truncation_warning(
    chunk_label: str,
    input_text: str,
    output_text: str,
    finish_reason: str,
) -> str:
    """Build the warning line for a chunk whose output is incomplete."""
    return (
        f"   ⚠️ 片段 {chunk_label} 输出不完整"
        f"（结束原因={finish_reason or 'unknown'}，"
        f"输入行数={count_content_lines(input_text)}，"
        f"输出行数={count_content_lines(output_text)}）"
    )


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
