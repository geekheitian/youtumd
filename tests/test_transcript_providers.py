"""Tests for the subtitle provider chain and egress limiter."""

import os
import subprocess
import sys
from pathlib import Path

from libs.config import ChannelContext, SubtitleOption
from libs.transcript.limiter import EgressLimiter
from libs.transcript.providers import (
    FetchStatus,
    candidate_options,
    classify_output,
    fetch_subtitle_text,
    original_auto_language,
)


def test_original_auto_language_distinguishes_translations():
    assert original_auto_language("zh-Hans-zh-Hans") == "zh-Hans"
    assert original_auto_language("en-zh-Hans") is None


def test_candidate_options_prefers_manual_then_original_auto():
    options = [
        SubtitleOption("en-zh-Hans", True),
        SubtitleOption("zh-Hans-zh-Hans", True),
        SubtitleOption("zh-Hans", False),
    ]

    codes = [(o.code, o.is_auto) for o in candidate_options(options, ["zh-Hans", "en"])]

    assert codes == [("zh-Hans", False), ("zh-Hans-zh-Hans", True)]


def test_classify_output_maps_failures():
    assert classify_output(0, "Writing video subtitles to: x.vtt") == FetchStatus.OK
    assert classify_output(1, "ERROR: HTTP Error 429: Too Many Requests") == FetchStatus.RATE_LIMITED
    assert classify_output(1, "Sign in to confirm you're not a bot") == FetchStatus.BLOCKED
    assert classify_output(1, "There are no subtitles for the requested languages") == FetchStatus.NO_CAPTIONS
    assert classify_output(1, "network unreachable") == FetchStatus.TRANSIENT


def test_limiter_backs_off_and_resets(tmp_path):
    limiter = EgressLimiter(
        state_path=tmp_path / "limiter.json",
        egress_key="test",
        base_delay=60,
        max_delay=3600,
    )

    assert limiter.wait_seconds(now=1000) == 0
    assert limiter.record_rate_limit(now=1000) == 60
    assert limiter.wait_seconds(now=1030) == 30
    assert limiter.wait_seconds(now=1059.9) == 1
    assert limiter.record_rate_limit(now=1030) == 120

    limiter.record_success()

    assert limiter.wait_seconds(now=1030) == 0


def test_fetch_reports_rate_limit_without_retrying(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "yt-dlp"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "args = ' '.join(sys.argv[1:])\n"
        "if '--write-subs' in args and '--write-auto-subs' not in args:\n"
        "    print(\"ERROR: Unable to download video subtitles for 'zh-Hans': "
        "HTTP Error 429: Too Many Requests\", file=sys.stderr)\n"
        "    sys.exit(1)\n"
        "print('Writing video subtitles to: ok.vtt')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    context = ChannelContext(url="u", name="channel", content_root=tmp_path)
    limiter = EgressLimiter(state_path=tmp_path / "limiter.json", egress_key="test")
    options = [SubtitleOption("zh-Hans", False), SubtitleOption("zh-Hans-zh-Hans", True)]

    result = fetch_subtitle_text(
        "video", context, options, ["zh-Hans"], limiter, now=1000,
    )

    assert result.status == FetchStatus.RATE_LIMITED
    assert result.retry_after == 60
    assert limiter.wait_seconds(now=1000) == 60


def test_cli_pauses_egress_across_runs(tmp_path, monkeypatch):
    executable = tmp_path / "yt-dlp"
    executable.write_text(
        f"#!{sys.executable}\n"
        """import sys
from pathlib import Path
with Path('calls').open('a') as log:
    if '--flat-playlist' in sys.argv:
        print('channel', file=log)
        print('one|abcdefghijk|20260101')
        print('two|lmnopqrstuv|20260102')
    elif '--list-subs' in sys.argv and not Path('limit-list').exists():
        print('list', file=log)
        print('[info] Available subtitles for abcdefghijk:\\nLanguage Name Formats\\nzh-Hans Chinese vtt')
    else:
        print('list' if '--list-subs' in sys.argv else 'download', file=log)
        print('HTTP Error 429: Too Many Requests', file=sys.stderr)
        sys.exit(1)
""",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("YOUTUMD_LIMITER_STATE", str(tmp_path / "state.json"))
    engines = tmp_path / "engines.toml"
    engines.write_text("[engines]\n[capabilities]\n")
    monkeypatch.setenv("YOUTUMD_ENGINES_FILE", str(engines))
    cli = Path(__file__).resolve().parents[1] / "youtumd.py"
    cmd = [sys.executable, str(cli), "--base-dir", str(tmp_path), "--transcript-source", "ytdlp",
           "--channel", "https://www.youtube.com/@Example/videos", "--limit", "2"]
    calls = tmp_path / "calls"
    for key in ("first", "first", "second"):
        monkeypatch.setenv("YOUTUMD_EGRESS_KEY", key)
        result = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stderr
        assert "429" in result.stdout
        assert EgressLimiter(state_path=tmp_path / "state.json", egress_key=key).wait_seconds() > 0
        (tmp_path / "limit-list").touch()
    assert calls.read_text().splitlines() == ["channel", "list", "download", "channel", "list"]
