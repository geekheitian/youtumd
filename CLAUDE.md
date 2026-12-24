# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**youtube-submd** is a multi-platform video subtitle extraction and AI summary generation toolchain for the 第二大脑 (Second Brain) Obsidian system. It processes YouTube and Bilibili channels, extracts subtitles, and generates structured AI summaries stored as Markdown notes.

## Architecture

```
youtumd.py / bilibili_tool.py    # CLI entry points
         ↓
   libs/                         # Shared libraries (platform-agnostic)
         ├── config.py            # AppConfig, ChannelContext, SubtitleOption
         ├── transcript/          # Subtitle download & parsing (yt-dlp)
         └── ai/                  # OpenAI-compatible client, capabilities, DashScope fallback
         ↓
   services/                     # Service layer (API use)
         ├── transcript.py        # YouTubeTranscriptService
         └── summary.py           # YouTubeSummaryService
         ↓
   platform_adapters.py           # Platform abstraction (YouTube, Bilibili, Douyin)
         ↓
subscription_runner.py            # Unified multi-platform CLI
```

**Note:** CLI tools (`youtumd.py`, `bilibili_tool.py`) import directly from `libs/`. The API service uses `services/` which wraps `libs/`. `subscription_runner.py` uses `platform_adapters.py` which delegates to the CLI tools.

## CLI Tools

### youtumd.py - YouTube Tool
```bash
python3 youtumd.py --channel "https://www.youtube.com/@Channel/videos" --limit 5
python3 youtumd.py --all-channels        # Process all from subscriptions.yaml
python3 youtumd.py --dry-run              # Preview mode
python3 youtumd.py --force               # Reprocess existing
```

### bilibili_tool.py - Bilibili Tool
```bash
python3 bilibili_tool.py --space-url "https://space.bilibili.com/50247550/video"
python3 bilibili_tool.py --cookies-from-browser chrome
```

### subscription_runner.py - Unified Entry
```bash
python3 subscription_runner.py --all-subscriptions
python3 subscription_runner.py --platform youtube --name "BestPartners"
```

## Configuration Files

| File | Purpose |
|------|---------|
| `subscriptions.yaml` | Multi-platform subscription list (YouTube/Bilibili/Douyin) |
| `channels.yaml` | Legacy YouTube-only subscription list |
| `engines.toml` | Local engine profiles + capability bindings (gitignored, contains keys) |
| `engines.example.toml` | Template for engine profiles and capability bindings |
| `.env` | Runtime secrets (database URL, Redis URL, legacy API key overrides) |

## Key Environment Variables

| Variable | Purpose |
|----------|---------|
| `YOUTUMD_ENGINES_FILE` | Optional path to engines.toml (default: repo root) |
| `YOUTUMD_ENGINE_<PROFILE>_API_KEY` / `_BASE_URL` / `_MODEL` / `_REASONING_EFFORT` | Override engine profile fields |
| `YOUTUMD_CAPABILITY_<CAPABILITY>` | Override capability-to-profile binding |
| `DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL` / `DEEPSEEK_MODEL` | Legacy overrides for the `deepseek` profile |
| `DASHSCOPE_API_KEY` | Fallback AI for summary generation |
| `YTSUBMD_ASR_*` | Legacy overrides for the `local_asr` profile |
| `YTSUBMD_BASE_DIR` | Obsidian vault root (default: 第二大脑) |
| `YTSUBMD_CONTENT_SUBDIR` | Content subdirectory (default: 01-内容) |
| `DATABASE_URL` | PostgreSQL connection (API workers) |
| `REDIS_URL` | Redis connection (Celery broker) |

## Core Types

**`AppConfig`** (`libs/config.py`) - Application-level config (base_dir, content_subdir, default_channel_url, default_channel_name, default_limit)

**`EngineProfile` / `EngineRegistry`** (`libs/engines.py`) - Engine profiles parsed from engines.toml with env overrides and capability bindings

**`ChannelContext`** (`libs/config.py`) - Channel-level paths and metadata (url, name, content_root, subtitles_dir, summaries_dir)

**`SubtitleOption`** (`libs/config.py`) - Represents a downloadable subtitle (code, is_auto)

**`Subscription`** (`subscriptions.py`) - A subscription entry (platform, name, url, limit, subtitle_strategy, glossary)

**`Glossary`** (`subscriptions.py`) - Channel-specific term preferences for ASR correction

## Platform Adapters

`platform_adapters.py` provides a `PlatformAdapter` protocol with implementations:
- `YoutubeAdapter` - delegates to `youtumd.py` functions
- `BilibiliAdapter` - delegates to `bilibili_tool.py` functions
- `DouyinAdapter` - stub (not implemented)

## Subtitle Strategy

1. **native** - Download YouTube subtitles via yt-dlp (priority: zh-Hans > zh-Hant > en)
2. **asr_fallback** - When no subtitles available, use browser audio capture + faster-whisper ASR

ASR requires: Playwright (`playwright-core`), faster-whisper model, Chrome/Chromium browser

### YouTube Subtitle Download Notes

YouTube requires JS challenge solving for subtitle downloads. The `libs/transcript/download.py` includes `--remote-components ejs:github` to automatically fetch the challenge solver. Keep `yt-dlp` updated:

```bash
pip install -U yt-dlp
```

## AI Summary Format

Structured Markdown with fixed sections:
- `### 核心主题`
- `### 关键观点` (bullet points)
- `### 重要结论`
- `### 可行动点` (bullet points)

## API Service (FastAPI)

```bash
scripts/start-api.sh        # Start uvicorn server
scripts/start-worker.sh     # Start Celery worker
scripts/generate-api-key.sh # Generate API key
```

Routes:
- `GET /health` - Health check
- `GET /docs` - Swagger UI

Requires: `DATABASE_URL`, `REDIS_URL` environment variables.

## Dependencies

```
yt-dlp              # Video/subtitle downloading
faster-whisper      # ASR transcription (optional)
playwright-core     # Browser automation for ASR (optional)
celery              # Background task queue
fastapi             # REST API
psycopg             # PostgreSQL driver
redis               # Celery broker
dashscope           # Alibaba AI (optional fallback)
```

## Directory Structure

```
├── youtumd.py              # YouTube CLI tool
├── bilibili_tool.py        # Bilibili CLI tool
├── subscription_runner.py  # Unified multi-platform CLI
├── platform_adapters.py    # Platform abstraction layer
├── subscriptions.py        # Subscription/Glossary models
├── libs/                   # Shared libraries
│   ├── config.py           # Config types & helpers
│   ├── transcript/         # Subtitle processing
│   └── ai/                 # AI provider integrations
├── services/               # Service layer (API)
│   ├── transcript.py       # YouTubeTranscriptService
│   └── summary.py          # YouTubeSummaryService
├── api/                    # FastAPI application
│   ├── app.py
│   ├── routes/
│   ├── models/
│   ├── errors/
│   └── auth/
├── workers/                # Celery background tasks
│   ├── celery_app.py
│   └── tasks_impl.py
├── storage/                # Database models
│   ├── models.py           # Job, APIKey
│   ├── session.py          # DB session factory
│   └── jobs.py             # Job status helpers
├── config/                 # Runtime config
│   ├── __init__.py
│   └── runtime.py          # RuntimeConfig, load_runtime_config
├── scripts/                # Shell helpers
└── tests/                  # Test suite
```
