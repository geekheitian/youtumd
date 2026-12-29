"""Tests for the subtitle provider chain and egress limiter."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from libs.config import ChannelContext, SubtitleOption
from libs.transcript.limiter import EgressLimiter
from libs.transcript.providers import (
    FetchStatus,
    candidate_options,
    classify_output,
    discover_tracks,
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


def install_track_listing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, output: str
) -> None:
    executable = tmp_path / "yt-dlp"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if '--flat-playlist' in sys.argv:\n"
        "    print('one|abcdefghijk|20260101')\n"
        "    sys.exit(0)\n"
        "assert '--list-subs' in sys.argv\n"
        f"print({output!r}, file=sys.stderr if {code} else sys.stdout)\n"
        f"sys.exit({code})\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize(
    "code,output,expected",
    [
        (1, "Sign in to confirm you’re not a bot", FetchStatus.BLOCKED),
        (1, "Cookies required", FetchStatus.BLOCKED),
        (1, "Use --cookies-from-browser or --cookies for authentication", FetchStatus.BLOCKED),
        (1, "HTTP Error 429: Cookies required", FetchStatus.RATE_LIMITED),
        (1, "Network unreachable", FetchStatus.TRANSIENT),
        (1, "There are no subtitles for this video", FetchStatus.NO_CAPTIONS),
        (0, "[info] No subtitles available", FetchStatus.NO_CAPTIONS),
    ],
)
def test_discover_tracks_preserves_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, output: str, expected: FetchStatus
) -> None:
    install_track_listing(tmp_path, monkeypatch, code, output)
    limiter = EgressLimiter(state_path=tmp_path / "state.json")
    assert discover_tracks("abcdefghijk", limiter, None, None) == (expected, [])
    assert (limiter.wait_seconds() > 0) == (expected == FetchStatus.RATE_LIMITED)


def test_listing_with_warning_keeps_available_tracks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = (
        "WARNING: some formats require a PO Token\n"
        "[info] Available subtitles for abcdefghijk:\nLanguage Name Formats\nen English vtt"
    )
    install_track_listing(tmp_path, monkeypatch, 0, output)
    limiter = EgressLimiter(state_path=tmp_path / "state.json")
    status, options = discover_tracks("abcdefghijk", limiter, None, None)
    assert status == FetchStatus.OK
    assert options == [SubtitleOption("en", False)]


@pytest.mark.parametrize("blocked", [True, False])
def test_cli_distinguishes_blocked_listing_from_missing_captions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: bool
) -> None:
    output = "Sign in to confirm you're not a bot: private-detail" if blocked else "No subtitles"
    install_track_listing(tmp_path, monkeypatch, int(blocked), output)
    monkeypatch.setenv("YOUTUMD_LIMITER_STATE", str(tmp_path / "state.json"))
    cli = Path(__file__).resolve().parents[1] / "youtumd.py"
    result = subprocess.run(
        [sys.executable, str(cli), "--base-dir", str(tmp_path), "--transcript-source", "ytdlp",
         "--channel", "https://www.youtube.com/@Example/videos", "--limit", "1"],
        cwd=tmp_path, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert ("需要登录" in result.stdout) == blocked
    assert ("--cookies-from-browser" in result.stdout) == blocked
    assert ("无可用字幕" in result.stdout) == (not blocked)
    assert "private-detail" not in result.stdout + result.stderr
    assert "429" not in result.stdout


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
