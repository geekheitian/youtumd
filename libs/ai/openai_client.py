"""OpenAI-compatible chat completions client driven by an engine profile."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Optional

from libs.ai._utils import Completion, strip_reasoning_markup
from libs.engines import EngineProfile


def _call_single_profile(
    profile: EngineProfile,
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int,
) -> Optional[Completion]:
    api_key = profile.text("api_key")
    if not api_key:
        return None
    base_url = profile.text("base_url").rstrip("/")
    model = profile.text("model")

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    # 只发 reasoning_effort 这一种写法，且仅在档案显式配置时下发。
    reasoning_effort = profile.text("reasoning_effort")
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    data = _read_response(profile, request, timeout)
    if data is None:
        return None
    return _parse_chat_completion(profile, data)


def call_openai_result(
    profile: EngineProfile,
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[Completion]:
    """Call an OpenAI-compatible /chat/completions endpoint with optional fallback profiles."""
    candidates = (profile, *profile.fallbacks)
    previous_name: Optional[str] = None
    for candidate in candidates:
        if previous_name is not None:
            print(
                f"   ↪️ {previous_name} 不可用，切换备选档案 {candidate.name} / {candidate.text('model')}"
            )
        result = _call_single_profile(
            profile=candidate,
            prompt=prompt,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
        )
        if result is not None:
            return result
        previous_name = candidate.name
    return None


def call_openai(
    profile: EngineProfile,
    prompt: str,
    system_prompt: str,
    max_tokens: int,
    temperature: float,
    timeout: int = 120,
) -> Optional[str]:
    """Call the compatible endpoint and return cleaned text only."""
    result = call_openai_result(
        profile=profile,
        prompt=prompt,
        system_prompt=system_prompt,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout,
    )
    if result is None:
        return None
    if result.finish_reason == "length":
        print(
            f"   ⚠️ {profile.name} 输出因 max_tokens 被截断 (finish_reason=length)"
        )
    return result.text


def _read_response(
    profile: EngineProfile,
    request: urllib.request.Request,
    timeout: int,
) -> Optional[dict]:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        print(f"   ⚠️ {profile.name} 请求失败 (HTTP {error.code}): {body[:200]}")
        return None
    except urllib.error.URLError as error:
        print(f"   ⚠️ {profile.name} 连接失败: {error.reason}")
        return None
    except (
        http.client.RemoteDisconnected,
        http.client.IncompleteRead,
        ConnectionResetError,
        ConnectionAbortedError,
        BrokenPipeError,
    ) as error:
        # 远端在响应头或响应体中途断连属于单次请求失败，不是配置错误；
        # 按失败返回 None，让上层按块回退原文，避免整段纠错被一块拖垮。
        print(f"   ⚠️ {profile.name} 连接中断: {error}")
        return None
    except TimeoutError:
        print(f"   ⚠️ {profile.name} 请求超时")
        return None
    except json.JSONDecodeError as error:
        print(f"   ⚠️ {profile.name} 响应解析失败: {error}")
        return None


def _parse_chat_completion(
    profile: EngineProfile,
    data: dict,
) -> Optional[Completion]:
    error_obj = data.get("error")
    if error_obj:
        print(f"   ⚠️ {profile.name} API 错误: {error_obj.get('message', str(error_obj))}")
        return None

    choices = data.get("choices") or []
    if not choices:
        print(f"   ⚠️ {profile.name} 未返回内容")
        return None

    choice = choices[0]
    message = choice.get("message") or {}
    result_text = strip_reasoning_markup(message.get("content") or "")
    if not result_text:
        print(f"   ⚠️ {profile.name} 返回内容为空")
        return None

    return Completion(
        text=result_text,
        finish_reason=str(choice.get("finish_reason") or ""),
    )
