# libs/ai/ - AI Provider Integrations

**Parent:** `../../AGENTS.md`

## OVERVIEW

Multi-provider AI integration for video summary generation. Supports MiniMax (primary) and DashScope/Alibaba Qwen (fallback).

## FILES

| File | Provider | Key Function |
|------|----------|--------------|
| `minimax.py` | MiniMax | `generate_summary_with_minimax()` |
| `dashscope.py` | Alibaba Qwen | `generate_summary_with_dashscope()` |
| `_utils.py` | Shared | `strip_reasoning_markup()`, `split_text_for_model()` |

## SUMMARY FORMAT

Both providers output structured Markdown with fixed sections:

```markdown
### 核心主题
[1-2 sentence summary]

### 关键观点
- bullet point 1
- bullet point 2

### 重要结论
[concise conclusions]

### 可行动点
- actionable item 1
- actionable item 2
```

## CONVENTIONS

1. **prompt templates** - Chinese instructions, `{title}` and `{subtitle_text}` placeholders
2. **max_tokens** - MiniMax 2200, DashScope 1200
3. **temperature** - 0.1 (low for deterministic output)
4. **sanitization** - Strip `<think>`, `</summary>`, XML tags from output
5. **text splitting** - `split_text_for_model()` chunks text to fit model context

## ANTI-PATTERNS

1. **NO logging** - Use `print("   🤖 AI operation")`
2. **NO throwing exceptions** - Return empty string on API failure
3. **String concatenation in prompts** - `dashscope.py:39` uses `+ subtitle_text +` (avoid)

## ENVIRONMENT

| Variable | Provider | Purpose |
|----------|----------|---------|
| `MINIMAX_API_KEY` | MiniMax | Primary AI summarization |
| `MINIMAX_BASE_URL` | MiniMax | API endpoint |
| `MINIMAX_MODEL` | MiniMax | Model name |
| `DASHSCOPE_API_KEY` | DashScope | Fallback AI |
