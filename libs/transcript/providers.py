"""Ordered subtitle acquisition with typed failures and egress backoff.

The chain tries manual subtitles first, then original-language automatic
captions. Auto-translated tracks are skipped because YouTube rate limits them
most aggressively. A 429 stops the chain and records the egress backoff.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from enum import Enum
from typing import Callable, List, Optional, Sequence, Tuple

from libs.config import ChannelContext, SubtitleOption
from libs.transcript.cookie import build_cookie_args
from libs.transcript.limiter import EgressLimiter
from libs.transcript.parsing import parse_available_subtitles


class FetchStatus(str, Enum):
    """Outcome of one text-acquisition attempt."""

    OK = "ok"
    NO_CAPTIONS = "no_captions"
    RATE_LIMITED = "rate_limited"
    BLOCKED = "blocked"
    TRANSIENT = "transient"


@dataclass(frozen=True)
class FetchResult:
    """Result of the provider chain for one video."""

    status: FetchStatus
    provider: str = ""
    text_path: Optional[str] = None
    retry_after: int = 0
    message: str = ""


Runner = Callable[[List[str]], Tuple[int, str]]
AUTH_REQUIRED_MARKERS = (
    "sign in to confirm", "sign in to verify", "please sign in", "please log in",
    "login required", "authentication required", "po token",
    "cookies required", "cookies are required", "requires cookies", "use --cookies",
)


def _run(cmd: List[str]) -> Tuple[int, str]:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        return result.returncode, f"{result.stdout}\n{result.stderr}"
    except subprocess.TimeoutExpired:
        return 1, "timeout"
    except Exception as error:
        return 1, str(error)


def classify_output(returncode: int, output: str) -> FetchStatus:
    """Map a yt-dlp invocation to a typed failure instead of a bare None."""
    lowered = output.lower()
    if "http error 429" in lowered or "too many requests" in lowered:
        return FetchStatus.RATE_LIMITED
    if any(marker in lowered for marker in AUTH_REQUIRED_MARKERS):
        return FetchStatus.BLOCKED
    if "no subtitles" in lowered:
        return FetchStatus.NO_CAPTIONS
    if returncode == 0 and ("writing video subtitles" in lowered or "writing subtitles to:" in lowered):
        return FetchStatus.OK
    return FetchStatus.TRANSIENT


def discover_tracks(
    video_id: str,
    limiter: EgressLimiter,
    cookies_file: Optional[str],
    cookies_from_browser: Optional[str],
) -> Tuple[FetchStatus, List[SubtitleOption]]:
    if limiter.wait_seconds():
        return FetchStatus.RATE_LIMITED, []
    code, output = _run([
        "yt-dlp", *build_cookie_args(cookies_file, cookies_from_browser),
        "--list-subs", "--extractor-retries", "0",
        f"https://www.youtube.com/watch?v={video_id}",
    ])
    status = classify_output(code, output)
    if status == FetchStatus.RATE_LIMITED:
        limiter.record_rate_limit()
        return status, []
    if code != 0:
        return status, []
    options = parse_available_subtitles(output)
    return (FetchStatus.OK if options else FetchStatus.NO_CAPTIONS), options


def original_auto_language(code: str) -> Optional[str]:
    """Return the language of an original auto caption such as zh-Hans-zh-Hans.

    Automatic caption codes are ``output-original``; when both sides match the
    track is the source language rather than a translation.
    """
    for index, char in enumerate(code):
        if char == "-" and code[:index] == code[index + 1:]:
            return code[:index]
    return None


def candidate_options(
    options: Sequence[SubtitleOption],
    preferred: Sequence[str],
) -> List[SubtitleOption]:
    """Order candidates: manual tracks first, then original auto captions."""
    ordered: List[SubtitleOption] = []
    for lang in preferred:
        ordered.extend(o for o in options if not o.is_auto and o.code == lang)
    for lang in preferred:
        ordered.extend(
            o for o in options
            if o.is_auto and original_auto_language(o.code) == lang
        )

    seen = set()
    unique: List[SubtitleOption] = []
    for option in ordered:
        key = (option.code, option.is_auto)
        if key not in seen:
            seen.add(key)
            unique.append(option)
    return unique


def build_download_command(
    video_id: str,
    context: ChannelContext,
    option: SubtitleOption,
    cookies_file: Optional[str],
    cookies_from_browser: Optional[str],
    impersonate: Optional[str],
) -> List[str]:
    """Build the yt-dlp command for one subtitle option."""
    cmd = [
        "yt-dlp",
        *build_cookie_args(cookies_file, cookies_from_browser),
        "--write-auto-subs" if option.is_auto else "--write-subs",
        "--sub-langs", option.code, "--sub-format", "vtt",
        "--retries", "0", "--extractor-retries", "0",
        "--skip-download",
        "--remote-components", "ejs:github",
    ]
    if impersonate:
        cmd += ["--impersonate", impersonate]
    cmd += [
        "-o", str(context.subtitles_dir / video_id),
        f"https://www.youtube.com/watch?v={video_id}",
    ]
    return cmd


def fetch_subtitle_text(
    video_id: str,
    context: ChannelContext,
    options: Sequence[SubtitleOption],
    preferred: Sequence[str],
    limiter: EgressLimiter,
    cookies_file: Optional[str] = None,
    cookies_from_browser: Optional[str] = None,
    impersonate: Optional[str] = None,
    runner: Optional[Runner] = None,
    now: Optional[float] = None,
) -> FetchResult:
    """Try the ordered providers and return the first usable text.

    Rate limits are reported with ``retry_after`` instead of being retried in
    place: the caller requeues the job for later on the same egress.
    """
    run = runner or _run
    wait = limiter.wait_seconds(now)
    if wait > 0:
        return FetchResult(
            FetchStatus.RATE_LIMITED,
            retry_after=wait,
            message=f"egress throttled for {wait}s",
        )

    candidates = candidate_options(options, preferred)
    if not candidates:
        return FetchResult(FetchStatus.NO_CAPTIONS, message="no matching subtitle languages")

    context.subtitles_dir.mkdir(parents=True, exist_ok=True)
    last = FetchResult(FetchStatus.NO_CAPTIONS)
    for option in candidates:
        cmd = build_download_command(
            video_id, context, option, cookies_file, cookies_from_browser, impersonate,
        )
        returncode, output = run(cmd)
        status = classify_output(returncode, output)

        if status == FetchStatus.OK:
            limiter.record_success()
            return FetchResult(
                FetchStatus.OK,
                provider=option.code,
                text_path=str(context.subtitles_dir / f"{video_id}.{option.code}.vtt"),
            )
        if status == FetchStatus.RATE_LIMITED:
            delay = limiter.record_rate_limit(now)
            return FetchResult(
                FetchStatus.RATE_LIMITED,
                provider=option.code,
                retry_after=delay,
                message="YouTube rate limit",
            )
        if status == FetchStatus.BLOCKED:
            return FetchResult(
                FetchStatus.BLOCKED,
                provider=option.code,
                message=output.strip()[-300:],
            )
        last = FetchResult(status, provider=option.code, message=output.strip()[-300:])

    return last
