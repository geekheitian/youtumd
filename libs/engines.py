"""Engine profile registry loaded from engines.toml with environment overrides."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple, Union

OPENAI_KIND = "openai"
LOCAL_ASR_KIND = "local_asr"

CAPABILITY_ENHANCE = "enhance"
CAPABILITY_SUMMARY = "summary"
CAPABILITY_TRANSLATE = "translate"
CAPABILITY_CORRECT = "correct"
CAPABILITY_TITLE = "title"
CAPABILITY_TRANSCRIBE = "transcribe"

TEXT_CAPABILITIES: Tuple[str, ...] = (
    CAPABILITY_ENHANCE,
    CAPABILITY_SUMMARY,
    CAPABILITY_TRANSLATE,
    CAPABILITY_CORRECT,
    CAPABILITY_TITLE,
)
ALL_CAPABILITIES: Tuple[str, ...] = TEXT_CAPABILITIES + (CAPABILITY_TRANSCRIBE,)

OPENAI_STRING_FIELDS: Tuple[str, ...] = ("base_url", "model", "api_key")
# reasoning_effort 是可选开关：缺省为空时请求体不带该键，
# 这样严格校验未知字段的端点不会因为多一个键而拒绝请求。
OPENAI_OPTIONAL_STRING_FIELDS: Tuple[str, ...] = ("reasoning_effort",)
OPENAI_REQUIRED_FIELDS: Tuple[str, ...] = ("base_url", "model")

LOCAL_ASR_STRING_FIELDS: Tuple[str, ...] = (
    "python",
    "model",
    "browser_executable",
    "playwright_require",
    "work_dir",
    "probe_url",
)
LOCAL_ASR_INT_FIELDS: Tuple[str, ...] = (
    "capture_seconds",
    "warmup_seconds",
    "max_seconds",
    "navigation_timeout_seconds",
    "capture_retries",
    "network_timeout_seconds",
)
LOCAL_ASR_FIELDS: Tuple[str, ...] = LOCAL_ASR_STRING_FIELDS + LOCAL_ASR_INT_FIELDS
LOCAL_ASR_OPTIONAL_EMPTY_FIELDS = frozenset({"work_dir"})

DEEPSEEK_PROFILE_NAME = "deepseek"
DEEPSEEK_ENV_FIELDS: Dict[str, str] = {
    "DEEPSEEK_API_KEY": "api_key",
    "DEEPSEEK_BASE_URL": "base_url",
    "DEEPSEEK_MODEL": "model",
}
LOCAL_ASR_ENV_FIELDS: Dict[str, str] = {
    "YTSUBMD_ASR_PYTHON": "python",
    "YTSUBMD_ASR_MODEL": "model",
    "YTSUBMD_BROWSER_EXECUTABLE": "browser_executable",
    "YTSUBMD_PLAYWRIGHT_REQUIRE": "playwright_require",
    "YTSUBMD_ASR_WORK_DIR": "work_dir",
    "YTSUBMD_ASR_PROBE_URL": "probe_url",
    "YTSUBMD_ASR_CAPTURE_SECONDS": "capture_seconds",
    "YTSUBMD_ASR_WARMUP_SECONDS": "warmup_seconds",
    "YTSUBMD_ASR_MAX_SECONDS": "max_seconds",
    "YTSUBMD_ASR_NAVIGATION_TIMEOUT_SECONDS": "navigation_timeout_seconds",
    "YTSUBMD_ASR_CAPTURE_RETRIES": "capture_retries",
    "YTSUBMD_ASR_NETWORK_TIMEOUT_SECONDS": "network_timeout_seconds",
}
LOCAL_ASR_FIELD_ENV_VARS: Dict[str, str] = {
    field_name: env_name for env_name, field_name in LOCAL_ASR_ENV_FIELDS.items()
}

ENGINES_FILE_ENV_NAME = "YOUTUMD_ENGINES_FILE"
DEFAULT_ENGINES_FILE = Path(__file__).resolve().parent.parent / "engines.toml"


@dataclass(frozen=True)
class EngineProfile:
    """One configured engine profile with validated settings."""

    name: str
    kind: str
    settings: Dict[str, object]
    fallbacks: Tuple["EngineProfile", ...] = ()

    def has_text(self, field_name: str) -> bool:
        return bool(self.text(field_name).strip())

    def text(self, field_name: str) -> str:
        return str(self.settings.get(field_name, "") or "")

    def number(self, field_name: str) -> int:
        return int(self.settings[field_name])


@dataclass(frozen=True)
class EngineRegistry:
    """Profiles plus capability bindings parsed from one config file."""

    profiles: Dict[str, EngineProfile]
    capabilities: Dict[str, str]
    source_path: Path
    capability_chains: Dict[str, Tuple[str, ...]] = field(default_factory=dict)

    def get_profile(self, profile_name: str) -> Optional[EngineProfile]:
        return self.profiles.get(profile_name)

    def profiles_for(self, capability: str) -> Tuple[EngineProfile, ...]:
        chain = self.capability_chains.get(capability)
        if chain is None:
            profile_name = self.capabilities.get(capability, "").strip()
            chain = (profile_name,) if profile_name else ()
        resolved: List[EngineProfile] = []
        for profile_name in chain:
            profile = self.profiles.get(profile_name)
            if profile is not None:
                resolved.append(profile)
        return tuple(resolved)

    def profile_for(self, capability: str) -> Optional[EngineProfile]:
        resolved = self.profiles_for(capability)
        if not resolved:
            return None
        primary = resolved[0]
        if len(resolved) == 1:
            return primary
        return EngineProfile(
            name=primary.name,
            kind=primary.kind,
            settings=primary.settings,
            fallbacks=resolved[1:],
        )


def resolve_engines_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """Return the engines file path from env override or the repository root."""
    active_env = os.environ if env is None else env
    raw_path = str(active_env.get(ENGINES_FILE_ENV_NAME, "")).strip()
    if raw_path:
        return Path(raw_path).expanduser()
    return DEFAULT_ENGINES_FILE


def load_engines(
    env: Optional[Mapping[str, str]] = None,
    path: Optional[Union[str, Path]] = None,
) -> EngineRegistry:
    """Parse engines.toml, apply environment overrides, and validate bindings."""
    active_env = os.environ if env is None else env
    engines_path = Path(path).expanduser() if path is not None else resolve_engines_path(active_env)
    if not engines_path.is_file():
        return EngineRegistry(profiles={}, capabilities={}, source_path=engines_path)

    data = _read_toml(engines_path)
    raw_profiles = _require_table(data, "engines", str(engines_path))
    raw_capabilities = data.get("capabilities", {})
    if not isinstance(raw_capabilities, dict):
        raise ValueError(f"引擎配置 {engines_path} 的 [capabilities] 必须是表")

    capability_chains = _parse_capabilities(raw_capabilities, active_env)
    capabilities = {
        capability: (chain[0] if chain else "")
        for capability, chain in capability_chains.items()
    }
    bound_profile_names = {
        profile_name
        for chain in capability_chains.values()
        for profile_name in chain
        if profile_name
    }
    # 未绑定的档案不参与加载：它们缺字段或类型错误不应阻塞无关能力。
    profiles = {
        name: _parse_profile(name, raw_profile, active_env)
        for name, raw_profile in raw_profiles.items()
        if name in bound_profile_names
    }
    _validate_bindings(capability_chains, profiles)
    return EngineRegistry(
        profiles=profiles,
        capabilities=capabilities,
        source_path=engines_path,
        capability_chains=capability_chains,
    )


def resolve_capability(
    capability: str,
    env: Optional[Mapping[str, str]] = None,
    path: Optional[Union[str, Path]] = None,
) -> Optional[EngineProfile]:
    """Resolve one capability to its profile; unconfigured returns None."""
    registry = load_engines(env=env, path=path)
    return registry.profile_for(capability)


def format_engine_bindings(registry: Optional[EngineRegistry] = None) -> str:
    """Render one human-readable line per capability without exposing secrets."""
    active_registry = load_engines() if registry is None else registry
    lines: List[str] = []
    for capability in ALL_CAPABILITIES:
        profile = active_registry.profile_for(capability)
        if profile is None:
            lines.append(f"   ⚙️ 能力 {capability}: 未配置")
            continue
        line = f"   ⚙️ 能力 {capability}: 档案 {profile.name} / 模型 {profile.text('model')}"
        if profile.fallbacks:
            fallback_desc = ", ".join(
                f"{fb.name} / {fb.text('model')}" for fb in profile.fallbacks
            )
            line += f" (备选: {fallback_desc})"
        lines.append(line)
    return "\n".join(lines)


def print_engine_bindings(registry: Optional[EngineRegistry] = None) -> None:
    """Print capability bindings once at CLI startup; API keys stay private."""
    print(format_engine_bindings(registry))


def format_engine_config_error(engines_path: Path, error: ValueError) -> str:
    """Build the single-line startup error without leaking any secret values."""
    reason = str(error)
    if reason.startswith(f"引擎配置 {engines_path}"):
        return f"   ❌ {reason}"
    return f"   ❌ 引擎配置 {engines_path} 有误：{reason}"


def load_engine_registry_or_exit(env: Optional[Mapping[str, str]] = None) -> EngineRegistry:
    """Load engines for a CLI entry point, printing one error line and exiting 1 on failure."""
    engines_path = resolve_engines_path(env)
    try:
        return load_engines(env=env, path=engines_path)
    except ValueError as error:
        print(format_engine_config_error(engines_path, error))
        raise SystemExit(1) from None


def _read_toml(path: Path) -> Dict[str, object]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"引擎配置 {path} 解析失败: {error}") from error
    except OSError as error:
        raise ValueError(f"引擎配置 {path} 读取失败: {error}") from error


def _require_table(data: Mapping[str, object], key: str, path_label: str) -> Dict[str, object]:
    value = data.get(key)
    if value is None:
        raise ValueError(f"引擎配置 {path_label} 缺少 [{key}] 表")
    if not isinstance(value, dict):
        raise ValueError(f"引擎配置 {path_label} 的 [{key}] 必须是表")
    return value


def _parse_profile(
    name: str,
    raw_profile: object,
    env: Mapping[str, str],
) -> EngineProfile:
    if not isinstance(raw_profile, dict):
        raise ValueError(f"档案 {name} 的配置必须是表")
    kind = raw_profile.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError(f"档案 {name} 缺少字段 kind")
    if kind == OPENAI_KIND:
        settings = _parse_openai_settings(name, raw_profile, env)
    elif kind == LOCAL_ASR_KIND:
        settings = _parse_local_asr_settings(name, raw_profile, env)
    else:
        raise ValueError(f"档案 {name} 的 kind 不支持: {kind}")
    return EngineProfile(name=name, kind=kind, settings=settings)


def _parse_openai_settings(
    name: str,
    raw_profile: Mapping[str, object],
    env: Mapping[str, str],
) -> Dict[str, object]:
    settings: Dict[str, object] = {}
    for field_name in OPENAI_STRING_FIELDS:
        raw_value = raw_profile.get(field_name, "")
        if not isinstance(raw_value, str):
            raise ValueError(f"档案 {name} 字段 {field_name} 必须是字符串")
        settings[field_name] = raw_value.strip()
    for field_name in OPENAI_OPTIONAL_STRING_FIELDS:
        raw_value = raw_profile.get(field_name, "")
        if not isinstance(raw_value, str):
            raise ValueError(f"档案 {name} 字段 {field_name} 必须是字符串")
        settings[field_name] = raw_value.strip()

    if name == DEEPSEEK_PROFILE_NAME:
        _apply_env_string_fields(settings, DEEPSEEK_ENV_FIELDS, env)

    env_prefix = f"YOUTUMD_ENGINE_{_normalize_profile_name(name)}_"
    generic_env_fields = {
        f"{env_prefix}API_KEY": "api_key",
        f"{env_prefix}BASE_URL": "base_url",
        f"{env_prefix}MODEL": "model",
        f"{env_prefix}REASONING_EFFORT": "reasoning_effort",
    }
    _apply_env_string_fields(settings, generic_env_fields, env)
    _validate_openai_settings(name, raw_profile, settings, env)
    return settings


def _validate_openai_settings(
    name: str,
    raw_profile: Mapping[str, object],
    settings: Mapping[str, object],
    env: Mapping[str, str],
) -> None:
    for field_name in OPENAI_STRING_FIELDS:
        if field_name not in raw_profile and not _has_env_override(name, field_name, env):
            raise ValueError(f"档案 {name} 缺少字段 {field_name}")
    for field_name in OPENAI_REQUIRED_FIELDS:
        if not str(settings.get(field_name, "")).strip():
            raise ValueError(f"档案 {name} 字段 {field_name} 不能为空")
    # api_key present but empty is allowed: the capability is simply unavailable.


def _has_env_override(name: str, field_name: str, env: Mapping[str, str]) -> bool:
    env_prefix = f"YOUTUMD_ENGINE_{_normalize_profile_name(name)}_"
    generic_env_name = f"{env_prefix}{field_name.upper()}"
    if env.get(generic_env_name, "").strip():
        return True
    if name == DEEPSEEK_PROFILE_NAME:
        legacy_env_name = next(
            (env_name for env_name, field in DEEPSEEK_ENV_FIELDS.items() if field == field_name),
            "",
        )
        return bool(env.get(legacy_env_name, "").strip())
    return False


def _parse_local_asr_settings(
    name: str,
    raw_profile: Mapping[str, object],
    env: Mapping[str, str],
) -> Dict[str, object]:
    settings: Dict[str, object] = {}
    for field_name in LOCAL_ASR_STRING_FIELDS:
        raw_value = _require_local_asr_string(name, raw_profile, field_name)
        settings[field_name] = raw_value
    for field_name in LOCAL_ASR_INT_FIELDS:
        raw_value = _require_local_asr_int(name, raw_profile, field_name)
        settings[field_name] = raw_value
    _apply_local_asr_env_overrides(name, settings, env)
    return settings


def _require_local_asr_string(
    name: str,
    raw_profile: Mapping[str, object],
    field_name: str,
) -> str:
    if field_name not in raw_profile:
        raise ValueError(f"档案 {name} 缺少字段 {field_name}")
    raw_value = raw_profile[field_name]
    if not isinstance(raw_value, str):
        raise ValueError(f"档案 {name} 字段 {field_name} 必须是字符串")
    if field_name in LOCAL_ASR_OPTIONAL_EMPTY_FIELDS:
        return raw_value.strip()
    if not raw_value.strip():
        raise ValueError(f"档案 {name} 字段 {field_name} 不能为空")
    return raw_value.strip()


def _require_local_asr_int(
    name: str,
    raw_profile: Mapping[str, object],
    field_name: str,
) -> int:
    if field_name not in raw_profile:
        raise ValueError(f"档案 {name} 缺少字段 {field_name}")
    raw_value = raw_profile[field_name]
    if isinstance(raw_value, bool) or not isinstance(raw_value, int):
        raise ValueError(f"档案 {name} 字段 {field_name} 必须是整数")
    return raw_value


def _apply_local_asr_env_overrides(
    name: str,
    settings: Dict[str, object],
    env: Mapping[str, str],
) -> None:
    for env_name, field_name in LOCAL_ASR_ENV_FIELDS.items():
        raw_value = str(env.get(env_name, "")).strip()
        if not raw_value:
            continue
        if field_name not in LOCAL_ASR_INT_FIELDS:
            settings[field_name] = raw_value
            continue
        try:
            settings[field_name] = int(raw_value)
        except ValueError as error:
            raise ValueError(
                f"档案 {name} 字段 {field_name} 的环境变量 {env_name} 不是整数: {raw_value}"
            ) from error


def _parse_capability_chain(capability: str, raw_value: object) -> Tuple[str, ...]:
    if isinstance(raw_value, str):
        cleaned = raw_value.strip()
        return (cleaned,) if cleaned else ()
    if isinstance(raw_value, list):
        chain: List[str] = []
        for item in raw_value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"能力 {capability} 的绑定列表元素必须是非空档案名字符串")
            name = item.strip()
            if name not in chain:
                chain.append(name)
        return tuple(chain)
    raise ValueError(f"能力 {capability} 的绑定必须是档案名字符串或档案名列表")


def _parse_capabilities(
    raw_capabilities: Mapping[str, object],
    env: Mapping[str, str],
) -> Dict[str, Tuple[str, ...]]:
    capabilities: Dict[str, Tuple[str, ...]] = {}
    for capability, profile_value in raw_capabilities.items():
        if capability not in ALL_CAPABILITIES:
            continue
        capabilities[capability] = _parse_capability_chain(capability, profile_value)
    for capability in ALL_CAPABILITIES:
        env_name = f"YOUTUMD_CAPABILITY_{capability.upper()}"
        env_profile = str(env.get(env_name, "")).strip()
        if env_profile:
            parts = [part.strip() for part in env_profile.split(",") if part.strip()]
            deduped: List[str] = []
            for part in parts:
                if part not in deduped:
                    deduped.append(part)
            capabilities[capability] = tuple(deduped)
    return capabilities


def _validate_bindings(
    capability_chains: Mapping[str, Tuple[str, ...]],
    profiles: Mapping[str, EngineProfile],
) -> None:
    for capability, chain in capability_chains.items():
        expected_kind = LOCAL_ASR_KIND if capability == CAPABILITY_TRANSCRIBE else OPENAI_KIND
        for profile_name in chain:
            profile = profiles.get(profile_name)
            if profile is None:
                continue
            if profile.kind != expected_kind:
                raise ValueError(
                    f"能力 {capability} 绑定的档案 {profile_name} 类型为 {profile.kind}，应为 {expected_kind}"
                )


def _apply_env_string_fields(
    settings: Dict[str, object],
    env_fields: Mapping[str, str],
    env: Mapping[str, str],
) -> None:
    for env_name, field_name in env_fields.items():
        raw_value = str(env.get(env_name, "")).strip()
        if raw_value:
            settings[field_name] = raw_value


def _normalize_profile_name(name: str) -> str:
    return name.replace("-", "_").upper()
