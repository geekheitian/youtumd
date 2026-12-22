# libs/transcript/ - Subtitle Processing

**Parent:** `../../AGENTS.md`

## OVERVIEW

 yt-dlp-based subtitle download and parsing for YouTube videos. Handles cookie authentication, VTT parsing, and subtitle text cleanup.

## FILES

| File | Purpose | Key Function |
|------|---------|--------------|
| `download.py` | Download subtitles via yt-dlp | `download_subtitle()` |
| `parsing.py` | Parse available subtitle list | `get_available_subtitles()`, `parse_available_subtitles()` |
| `cleanup.py` | Parse and clean VTT files | `prepare_subtitle_text()` |
| `cookie.py` | Build yt-dlp cookie args | `build_cookie_args()` |
| `_utils.py` | Internal shell command runner | `run_command()` |

## KEY FUNCTIONS

### download_subtitle(video_id, context, chosen_option, ...)
Downloads subtitle to temp file, returns Path or None on error.

### get_available_subtitles(video_id, cookies_file, cookies_from_browser)
Returns `List[SubtitleOption]` sorted by priority: zh-Hans > zh-Hant > en.

### prepare_subtitle_text(subtitle_path, max_chars=500000)
Reads VTT file, extracts text lines, returns cleaned string.

## SUBTITLE PRIORITY

```python
# From libs/config.py:214-226
preferred = ("zh-Hans", "zh-Hant", "en")
# Non-auto preferred over auto-generated
```

## ANTI-PATTERNS

1. **NO logging** - Already using `print()` in parent libs
2. **Bare `except Exception`** - Present in `_utils.py:run_command()`
3. **Hardcoded timeout** - `run_command(timeout=120)` not configurable

## NOTES

- Cookies required for age-restricted/private videos
- yt-dlp auto-downloads JS challenge solver via `--remote-components ejs:github`
- VTT format: timestamp lines (`00:00:00.000 --> 00:00:05.000`) are skipped
