"""Transcript retrieval through the player's transcript panel endpoint."""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx

from libs.transcript.limiter import EgressLimiter

TRANSCRIPT_PANEL_ID = "PAmodern_transcript_view"
TRANSCRIPT_SEGMENT_KEY = "transcriptSegmentViewModel"
PANEL_HTTP_TIMEOUT_SECONDS = 30
CJK_LANGUAGE_RATIO_THRESHOLD = 0.3
DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
PANEL_CLIENT_NAME = "WEB"
PANEL_LANGUAGE = "zh-CN"
PANEL_REGION = "US"

CLIENT_VERSION_PATTERN = re.compile(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"')
BRACKET_PLACEHOLDER_PATTERN = re.compile(r"\[[^\]]*\]|【[^】]*】")
CJK_PATTERN = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]"
)


@dataclass(frozen=True)
class TranscriptCue:
    """A single transcript line with its player timestamp."""

    timestamp: str
    text: str


def _varint(value: int) -> bytes:
    encoded = bytearray()
    while True:
        chunk = value & 0x7F
        value >>= 7
        encoded.append(chunk | (0x80 if value else 0))
        if not value:
            return bytes(encoded)


def encode_panel_params(video_id: str) -> str:
    """Encode the get_panel params protobuf for a video id."""
    video_bytes = video_id.encode()
    inner = b"\x0a" + _varint(len(video_bytes)) + video_bytes + b"\x18\x01"
    return base64.b64encode(b"\xaa\x09" + _varint(len(inner)) + inner).decode()


def extract_client_version(html: str) -> Optional[str]:
    """Read the InnerTube client version embedded in a watch page."""
    match = CLIENT_VERSION_PATTERN.search(html)
    return match.group(1) if match else None


def has_transcript_panel(html: str) -> bool:
    """Check whether the watch page exposes the transcript panel."""
    return TRANSCRIPT_PANEL_ID in html


def _collect_cues(node: object, cues: List[TranscriptCue]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == TRANSCRIPT_SEGMENT_KEY and isinstance(value, dict):
                text = str(value.get("simpleText", "")).strip()
                if text:
                    cues.append(TranscriptCue(timestamp=str(value.get("timestamp", "")), text=text))
                continue
            _collect_cues(value, cues)
        return
    if isinstance(node, list):
        for item in node:
            _collect_cues(item, cues)


def collect_cues(payload: object) -> List[TranscriptCue]:
    """Collect every transcript segment from a panel response, skipping chapters."""
    cues: List[TranscriptCue] = []
    _collect_cues(payload, cues)
    return cues


def detect_language(text: str) -> str:
    """Classify transcript text as zh-Hans or en from its CJK letter ratio."""
    without_placeholders = BRACKET_PLACEHOLDER_PATTERN.sub(" ", text)
    letters = [character for character in without_placeholders if character.isalpha()]
    if not letters:
        return "en"
    cjk_letters = sum(1 for character in letters if CJK_PATTERN.match(character))
    if cjk_letters / len(letters) >= CJK_LANGUAGE_RATIO_THRESHOLD:
        return "zh-Hans"
    return "en"


def _build_panel_request(video_id: str, client_version: str) -> Dict[str, object]:
    return {
        "context": {
            "client": {
                "clientName": PANEL_CLIENT_NAME,
                "clientVersion": client_version,
                "hl": PANEL_LANGUAGE,
                "gl": PANEL_REGION,
            }
        },
        "panelId": TRANSCRIPT_PANEL_ID,
        "params": encode_panel_params(video_id),
    }


def fetch_panel_transcript(
    video_id: str,
    base_url: str,
    client: httpx.Client,
    limiter: Optional[EgressLimiter] = None,
) -> Optional[str]:
    """Fetch the default transcript through get_panel, or None when unavailable."""
    root = base_url.rstrip("/")
    try:
        page = client.get(
            f"{root}/watch",
            params={"v": video_id},
            headers={"User-Agent": DESKTOP_USER_AGENT},
        )
        page.raise_for_status()
    except httpx.HTTPStatusError as error:
        if limiter and error.response.status_code == 429:
            limiter.record_rate_limit()
        return None
    except httpx.HTTPError:
        return None

    html = page.text
    if not has_transcript_panel(html):
        return None
    client_version = extract_client_version(html)
    if not client_version:
        return None

    try:
        response = client.post(
            f"{root}/youtubei/v1/get_panel",
            params={"prettyPrint": "false"},
            json=_build_panel_request(video_id, client_version),
            headers={"Content-Type": "application/json"},
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPStatusError as error:
        if limiter and error.response.status_code == 429:
            limiter.record_rate_limit()
        return None
    except (httpx.HTTPError, ValueError):
        return None

    cues = collect_cues(payload)
    if not cues:
        return None
    return " ".join(cue.text for cue in cues)
