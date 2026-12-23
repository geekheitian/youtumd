# PROJECT KNOWLEDGE BASE

**Generated:** 2026-04-08
**Commit:** 7ed8511
**Branch:** main

## OVERVIEW

Multi-platform video subtitle extraction and AI summary generation toolchain for Obsidian 第二大脑. Processes YouTube/Bilibili channels, extracts subtitles, generates structured AI summaries as Markdown notes.

## STRUCTURE

```
youtumd/
├── youtumd.py              # YouTube CLI (main)
├── bilibili_tool.py        # Bilibili CLI
├── subscription_runner.py   # Unified multi-platform CLI
├── platform_adapters.py    # Platform abstraction (YouTube/Bilibili/Douyin)
├── libs/                   # Shared libraries
│   ├── config.py           # AppConfig, ChannelContext, SubtitleOption
│   ├── transcript/         # Subtitle download & parsing (yt-dlp)
│   └── ai/                 # OpenAI-compatible client, capabilities, DashScope fallback
├── api/                    # FastAPI application
├── services/               # Service layer wrappers
├── workers/                # Celery background tasks
├── storage/                # Database models
├── config/                 # Runtime configuration
└── tests/                  # Test suite
```

## WHERE TO LOOK

| Task | Location | Notes |
|------|----------|-------|
| Add new YouTube feature | `youtumd.py` | Main CLI, imports from `libs/` |
| Add new AI provider | `libs/ai/` | Follow openai_client.py/capabilities.py or dashscope.py pattern |
| Modify subtitle download | `libs/transcript/` | yt-dlp integration |
| API routes | `api/routes/` | FastAPI endpoints |
| Celery tasks | `workers/tasks_impl.py` | Task implementations |
| Config types | `libs/config.py` | frozen dataclasses |
| Engine profiles / capability bindings | `libs/engines.py` | `engines.toml` (gitignored), `engines.example.toml` |

## CODE MAP

| Symbol | Type | Location | Role |
|--------|------|----------|------|
| `AppConfig` | Class | `libs/config.py:46` | App-level config (frozen) |
| `ChannelContext` | Class | `libs/config.py:63` | Channel paths/metadata (frozen) |
| `SubtitleOption` | Class | `libs/config.py:94` | Downloadable subtitle (frozen) |
| `YouTubeTranscriptService` | Class | `services/transcript.py` | Service wrapper |
| `YouTubeSummaryService` | Class | `services/summary.py` | Service wrapper |
| `process_transcript` | Function | `workers/tasks_impl.py` | Celery task |
| `process_summary` | Function | `workers/tasks_impl.py` | Celery task |
| `Job` | Model | `storage/models.py` | SQLAlchemy model |
| `ApiKey` | Model | `storage/models.py` | API key model |

## CONVENTIONS

1. **frozen dataclass** - All config/data classes use `@dataclass(frozen=True)`
2. **Type hints** - Full annotations, `from typing import Optional, List, Dict`
3. **Module docstrings** - Every `.py` file starts with `"""description"""`
4. **Emoji status output** - `print("   ⚠️ warning")`, `print("   🤖 AI operation")`
5. **Silent exception handling** - Return `None` or `""` on error, no logging
6. **Constants** - `UPPER_SNAKE_CASE` for all constants
7. **Relative imports** - Use `from libs.xxx` pattern

## ANTI-PATTERNS (THIS PROJECT)

1. **NO logging** - Use `print()` not `logging` module
2. **NO throwing exceptions** - Return empty values on error
3. **NO frozen dataclass for new types** - Only config types are frozen
4. **NO direct `_utils` imports** - Private internal modules
5. **NO bare `except Exception`** - Should be specific but existing code does this
6. **NO hardcoded paths** - Use env vars or AppConfig (existing violations in config.py)

## UNIQUE STYLES

- **AI Summary Format** - Fixed sections: `### 核心主题`, `### 关键观点`, `### 重要结论`, `### 可行动点`
- **Subtitle Priority** - zh-Hans > zh-Hant > en (non-auto preferred)
- **ASR Fallback** - Browser audio capture + faster-whisper when no subtitles
- **Multi-platform abstraction** - `PlatformAdapter` protocol in `platform_adapters.py`

## COMMANDS

```bash
# Install
pip install -e .

# YouTube CLI
python3 youtumd.py --channel "URL" --limit 5
python3 youtumd.py --all-channels --force

# Bilibili CLI
python3 bilibili_tool.py --space-url "URL"

# API (Docker)
docker-compose up -d api worker

# Tests
pytest tests/ -v
```

## NOTES

- `CLAUDE.md` exists at root - comprehensive project overview (173 lines)
- Python 3.11+ required (`tomllib` reads engine config)
- Engine profiles live in gitignored `engines.toml`; `engines.example.toml` is the template
- `YOUTUMD_ENGINES_FILE`, `YOUTUMD_ENGINE_<PROFILE>_*`, `YOUTUMD_CAPABILITY_<CAPABILITY>` override profile config
- obsidian output: `第二大脑/01-内容/{channel}/摘要/`
- cookies required for age-restricted YouTube videos
- ASR requires: faster-whisper, playwright-core, Chrome
