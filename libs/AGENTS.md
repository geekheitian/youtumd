# libs/ - Shared Libraries

**Parent:** `../AGENTS.md`

## OVERVIEW

Core library modules for subtitle extraction and AI summarization. Contains configuration types, transcript processing, and AI provider integrations.

## STRUCTURE

```
libs/
├── config.py           # frozen dataclasses: AppConfig, ChannelContext, SubtitleOption
├── transcript/         # Subtitle download & parsing via yt-dlp
│   ├── download.py     # download_subtitle()
│   ├── parsing.py      # get_available_subtitles(), parse_available_subtitles()
│   ├── cleanup.py      # prepare_subtitle_text()
│   ├── cookie.py       # build_cookie_args()
│   └── _utils.py       # INTERNAL: run_command()
└── ai/                 # AI provider integrations
    ├── minimax.py      # generate_summary_with_minimax()
    ├── dashscope.py    # generate_summary_with_dashscope()
    └── _utils.py       # INTERNAL: strip_reasoning_markup(), split_text_for_model()
```

## WHERE TO LOOK

| Task | Location | Key Function |
|------|----------|--------------|
| Add new AI provider | `ai/minimax.py` | Follow same pattern as minimax.py |
| Modify subtitle parsing | `transcript/parsing.py` | parse_available_subtitles() |
| Change config structure | `config.py` | AppConfig class |
| Add subtitle format | `transcript/cleanup.py` | prepare_subtitle_text() |

## CONVENTIONS

1. **frozen=True for data classes** - `AppConfig`, `ChannelContext`, `SubtitleOption`
2. **Type hints required** - Use `from typing import Optional, List, Dict`
3. **Module docstrings** - Every `.py` starts with `"""description"""`
4. **Silent errors** - `except Exception: return ""` or `return None`
5. **Private modules** - `_utils.py` files are internal, don't import directly
6. **Cross-module shared** - `libs/ai/_utils.py` shared by both minimax.py and dashscope.py

## ANTI-PATTERNS

1. **NO logging** - Use `print("   ⚠️ ...")` not `logging`
2. **NO throwing exceptions** - Return empty values on error
3. **NO direct `_utils` imports** - `from libs.ai._utils import ...` is forbidden
4. **NO new frozen dataclasses** - Only existing config types are frozen
5. **NO hardcoded paths** - Use env vars or AppConfig

## EXPORTED API

```python
# config
from libs.config import AppConfig, ChannelContext, SubtitleOption, load_config, build_channel_context

# transcript
from libs.transcript import download_subtitle, get_available_subtitles, prepare_subtitle_text

# ai
from libs.ai import generate_summary_with_minimax, generate_summary_with_dashscope
```
