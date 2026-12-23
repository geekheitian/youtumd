# libs/ - Shared Libraries

**Parent:** `../AGENTS.md`

## OVERVIEW

Core library modules for subtitle extraction and AI summarization. Contains configuration types, engine profile registry, transcript processing, and AI capability integrations.

## STRUCTURE

```
libs/
├── config.py           # frozen dataclasses: AppConfig, ChannelContext, SubtitleOption
├── engines.py          # EngineProfile / EngineRegistry, engines.toml parsing + env overrides
├── transcript/         # Subtitle download & parsing via yt-dlp
│   ├── download.py     # download_subtitle()
│   ├── parsing.py      # get_available_subtitles(), parse_available_subtitles()
│   ├── cleanup.py      # prepare_subtitle_text()
│   ├── cookie.py       # build_cookie_args()
│   └── _utils.py       # INTERNAL: run_command()
└── ai/                 # AI provider integrations
    ├── openai_client.py # OpenAI-compatible /chat/completions client
    ├── capabilities.py  # enhance/summary/translate pipelines over profiles
    ├── dashscope.py     # generate_summary_with_dashscope()
    └── _utils.py        # INTERNAL: truncation checks, text split, summary sanitizing
```

## WHERE TO LOOK

| Task | Location | Key Function |
|------|----------|--------------|
| Add new AI capability | `ai/capabilities.py` | Reuse profile-driven `openai_client` |
| Change engine config format | `engines.py` | `load_engines()`, `resolve_capability()` |
| Add new AI provider kind | `ai/openai_client.py` | Follow profile-driven client pattern |
| Modify subtitle parsing | `transcript/parsing.py` | parse_available_subtitles() |
| Change config structure | `config.py` | AppConfig class |
| Add subtitle format | `transcript/cleanup.py` | prepare_subtitle_text() |

## CONVENTIONS

1. **frozen=True for data classes** - `AppConfig`, `ChannelContext`, `SubtitleOption`, `EngineProfile`, `EngineRegistry`
2. **Type hints required** - Use `from typing import Optional, List, Dict`
3. **Module docstrings** - Every `.py` starts with `"""description"""`
4. **Silent errors** - `except Exception: return ""` or `return None`
5. **Private modules** - `_utils.py` files are internal, don't import directly
6. **Cross-module shared** - `libs/ai/_utils.py` shared by openai_client, capabilities, dashscope, services

## ANTI-PATTERNS

1. **NO logging** - Use `print("   ⚠️ ...")` not `logging`
2. **NO throwing exceptions** - Return empty values on error
3. **NO direct `_utils` imports** - `from libs.ai._utils import ...` is forbidden (new code should use `libs.ai` exports)
4. **NO new frozen dataclasses** - Only existing config types are frozen
5. **NO hardcoded paths** - Use env vars or AppConfig

## EXPORTED API

```python
# config
from libs.config import AppConfig, ChannelContext, SubtitleOption, load_config, build_channel_context

# engines
from libs.engines import EngineProfile, load_engines, resolve_capability

# transcript
from libs.transcript import download_subtitle, get_available_subtitles, prepare_subtitle_text

# ai
from libs.ai import enhance_subtitle_text_with_profile, generate_summary_with_profile, generate_summary_with_dashscope
```
