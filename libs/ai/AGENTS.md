# libs/ai/ - AI Capability Integrations

**Parent:** `../../AGENTS.md`

## OVERVIEW

Profile-driven AI integration for video text capabilities. Five text capabilities (`enhance`, `summary`, `translate`, `correct`, `title`) route through the OpenAI-compatible `/chat/completions` client; DashScope/Alibaba Qwen remains the summary fallback.

## FILES

| File | Role | Key Function |
|------|------|--------------|
| `openai_client.py` | OpenAI-compatible HTTP client | `call_openai_result()` |
| `capabilities.py` | Text capability pipelines | `enhance_subtitle_text_with_profile()`, `generate_summary_with_profile()`, `translate_subtitle_with_profile()` |
| `dashscope.py` | Alibaba Qwen summary fallback | `generate_summary_with_dashscope()` |
| `_utils.py` | Shared truncation and sanitizing helpers | `detect_truncation()`, `split_text_for_model()`, `sanitize_summary_text()` |

## SUMMARY FORMAT

All summary providers output structured Markdown with fixed sections:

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

1. **profile-driven** - Client reads `base_url`, `model`, `api_key` from `EngineProfile`; capability entry points receive the profile explicitly
2. **prompt templates** - Chinese instructions, `{title}` and `{subtitle_text}` placeholders
3. **max_tokens** - Enhance 8000, summary 2200, translation 16000, DashScope 2000
4. **temperature** - 0.1 for editing/translation/correction, 0.4 for summaries
5. **truncation safety** - `detect_truncation()` and `preserves_enough_content()` decide when to retry split chunks or fall back to the original text
6. **sanitization** - Strip reasoning markup and leaked prompt lines from model output

## ANTI-PATTERNS

1. **NO logging** - Use `print("   🤖 AI operation")`
2. **NO throwing exceptions** - Return empty values on API failure so capability fallbacks run
3. **NO hardcoded provider keys** - Never print or default `api_key` inside AI modules
4. **String concatenation in prompts** - Use f-string templates (avoid `+ subtitle_text +`)

## ENVIRONMENT

| Variable | Purpose |
|----------|---------|
| `YOUTUMD_ENGINES_FILE` | Optional path to engines.toml (default: repo root `engines.toml`) |
| `YOUTUMD_ENGINE_<PROFILE>_API_KEY` / `_BASE_URL` / `_MODEL` | Override profile fields (`-` in profile name becomes `_`) |
| `YOUTUMD_CAPABILITY_<CAPABILITY>` | Override capability binding |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | Legacy overrides for the `deepseek` profile |
| `DASHSCOPE_API_KEY` | DashScope summary fallback |
