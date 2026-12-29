"""AI provider integrations: OpenAI-compatible capabilities plus DashScope fallback."""

from libs.ai._utils import (
    RETRY_SPLIT_MIN_CHARS,
    Completion,
    count_content_lines,
    count_marker_lines,
    detect_truncation,
    format_truncation_warning,
    preserves_enough_content,
    sanitize_summary_text,
    split_text_for_model,
    strip_reasoning_markup,
    SUMMARY_FIDELITY_RULES,
    summary_is_complete,
    switches_language_script,
)
from libs.ai.openai_client import call_openai, call_openai_result
from libs.ai.capabilities import (
    CORRECTION_CHUNK_CHARS,
    CORRECTION_MAX_TOKENS,
    enhance_subtitle_chunk_with_profile,
    enhance_subtitle_text_with_profile,
    generate_summary_with_profile,
    translate_subtitle_with_profile,
)
from libs.ai.dashscope import generate_summary_with_dashscope
