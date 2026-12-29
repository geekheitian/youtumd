"""Engine registry configuration parsing and override tests."""

import tempfile
import unittest
from pathlib import Path

from libs.engines import (
    ALL_CAPABILITIES,
    format_engine_bindings,
    load_engines,
    resolve_capability,
)


OPENAI_PROFILE = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = "sk-file"
"""

LOCAL_PROFILE = """
[engines.local]
kind = "local_asr"
python = "/usr/bin/python3"
model = "small"
browser_executable = "/usr/bin/chrome"
playwright_require = "playwright-core"
work_dir = ""
probe_url = "https://www.youtube.com/robots.txt"
capture_seconds = 45
warmup_seconds = 3
max_seconds = 1800
navigation_timeout_seconds = 60
capture_retries = 2
network_timeout_seconds = 15
"""


def write_engines(directory: Path, content: str) -> Path:
    path = directory / "engines.toml"
    path.write_text(content, encoding="utf-8")
    return path


class EngineConfigTests(unittest.TestCase):
    def test_file_parses_profiles_and_capability_bindings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            content = (
                OPENAI_PROFILE
                + LOCAL_PROFILE
                + """
[capabilities]
enhance = "deepseek"
summary = "deepseek"
translate = "deepseek"
correct = "deepseek"
title = "deepseek"
transcribe = "local"
"""
            )
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)

        self.assertEqual(registry.source_path, path)
        self.assertEqual(set(registry.profiles), {"deepseek", "local"})
        deepseek = registry.get_profile("deepseek")
        self.assertEqual(deepseek.kind, "openai")
        self.assertEqual(deepseek.text("base_url"), "https://api.deepseek.example/v1")
        self.assertEqual(deepseek.text("model"), "deepseek-model")
        self.assertEqual(deepseek.text("api_key"), "sk-file")
        local = registry.get_profile("local")
        self.assertEqual(local.kind, "local_asr")
        self.assertEqual(local.text("python"), "/usr/bin/python3")
        self.assertEqual(local.number("capture_seconds"), 45)
        self.assertEqual(local.number("network_timeout_seconds"), 15)
        self.assertEqual(registry.profile_for("enhance").name, "deepseek")
        self.assertEqual(registry.profile_for("transcribe").name, "local")

    def test_env_overrides_profile_fields_and_capability_binding(self):
        content = (
            OPENAI_PROFILE
            + """
[engines.deepseek-alt]
kind = "openai"
base_url = "https://alt-file.example/v1"
model = "alt-file-model"
api_key = "sk-alt-file"
"""
            + LOCAL_PROFILE
            + """
[capabilities]
enhance = "deepseek"
summary = "deepseek"
translate = "deepseek"
correct = "deepseek"
title = "deepseek"
transcribe = "local"
"""
        )
        env = {
            "DEEPSEEK_API_KEY": "sk-legacy-env",
            "DEEPSEEK_BASE_URL": "https://legacy.example/v1",
            "DEEPSEEK_MODEL": "legacy-model",
            "YOUTUMD_ENGINE_DEEPSEEK_MODEL": "generic-model",
            "YOUTUMD_ENGINE_DEEPSEEK_ALT_API_KEY": "sk-alt-env",
            "YOUTUMD_ENGINE_DEEPSEEK_ALT_BASE_URL": "https://alt-env.example/v1",
            "YOUTUMD_ENGINE_DEEPSEEK_ALT_MODEL": "alt-env-model",
            "YOUTUMD_CAPABILITY_TRANSLATE": "deepseek-alt",
            "YTSUBMD_ASR_MODEL": "medium",
            "YTSUBMD_ASR_CAPTURE_SECONDS": "90",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env=env, path=path)

        deepseek = registry.get_profile("deepseek")
        self.assertEqual(deepseek.text("api_key"), "sk-legacy-env")
        self.assertEqual(deepseek.text("base_url"), "https://legacy.example/v1")
        self.assertEqual(deepseek.text("model"), "generic-model")
        alt = registry.get_profile("deepseek-alt")
        self.assertEqual(alt.text("api_key"), "sk-alt-env")
        self.assertEqual(alt.text("base_url"), "https://alt-env.example/v1")
        self.assertEqual(alt.text("model"), "alt-env-model")
        self.assertEqual(registry.capabilities["translate"], "deepseek-alt")
        self.assertEqual(registry.profile_for("translate").name, "deepseek-alt")
        local = registry.get_profile("local")
        self.assertEqual(local.text("model"), "medium")
        self.assertEqual(local.number("capture_seconds"), 90)

    def test_missing_profile_field_reports_profile_and_field(self):
        content = """
[engines.deepseek]
kind = "openai"
model = "deepseek-model"
api_key = "sk-file"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("deepseek", message)
        self.assertIn("base_url", message)

    def test_missing_local_asr_field_reports_profile_and_field(self):
        content = """
[engines.local]
kind = "local_asr"
python = "/usr/bin/python3"
model = "small"
browser_executable = "/usr/bin/chrome"
playwright_require = "playwright-core"
work_dir = ""
probe_url = "https://www.youtube.com/robots.txt"
warmup_seconds = 3
max_seconds = 1800
navigation_timeout_seconds = 60
capture_retries = 2
network_timeout_seconds = 15

[capabilities]
transcribe = "local"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("local", message)
        self.assertIn("capture_seconds", message)

    def test_missing_engines_file_leaves_all_capabilities_unconfigured(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "missing.toml"
            registry = load_engines(env={}, path=missing)
            self.assertEqual(registry.profiles, {})
            for capability in ALL_CAPABILITIES:
                self.assertIsNone(registry.profile_for(capability))
                self.assertIsNone(resolve_capability(capability, env={}, path=missing))

    def test_capability_bound_to_missing_profile_is_unavailable(self):
        content = OPENAI_PROFILE + """
[capabilities]
enhance = "ghost"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)
        self.assertIsNone(registry.profile_for("enhance"))

    def test_transcribe_bound_to_non_local_profile_raises(self):
        content = OPENAI_PROFILE + """
[capabilities]
transcribe = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("transcribe", message)
        self.assertIn("deepseek", message)

    def test_empty_api_key_profile_still_resolves_for_unavailable_fallback(self):
        content = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = ""

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)
        profile = registry.profile_for("summary")
        self.assertIsNotNone(profile)
        self.assertEqual(profile.text("api_key"), "")

    def test_missing_api_key_field_reports_profile_and_field(self):
        content = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("deepseek", message)
        self.assertIn("api_key", message)

    def test_unbound_profiles_are_ignored_even_when_invalid(self):
        content = """
[engines]
unused_scalar = "not-a-table"

[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = "sk-file"

[engines.unused_missing]
kind = "openai"
model = "missing-base-url"

[engines.unused_kind]
kind = "not-a-real-kind"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)
        self.assertEqual(set(registry.profiles), {"deepseek"})
        self.assertEqual(registry.profile_for("summary").name, "deepseek")

    def test_env_capability_binding_still_validates_target_profile(self):
        content = """
[engines.deepseek]
kind = "openai"
base_url = "https://api.deepseek.example/v1"
model = "deepseek-model"
api_key = "sk-file"

[engines.alt]
kind = "openai"
model = "alt-model"
api_key = "sk-alt"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)
            self.assertNotIn("alt", registry.profiles)
            with self.assertRaises(ValueError) as ctx:
                load_engines(
                    env={"YOUTUMD_CAPABILITY_SUMMARY": "alt"},
                    path=path,
                )
        message = str(ctx.exception)
        self.assertIn("alt", message)
        self.assertIn("base_url", message)

    def test_bound_profile_wrong_field_type_reports_profile_and_field(self):
        content = """
[engines.deepseek]
kind = "openai"
base_url = 123
model = "deepseek-model"
api_key = "sk-file"

[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("deepseek", message)
        self.assertIn("base_url", message)

    def test_invalid_toml_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), "[engines.deepseek\nkind = ")
            with self.assertRaises(ValueError) as ctx:
                load_engines(env={}, path=path)
        message = str(ctx.exception)
        self.assertIn("解析失败", message)
        self.assertIn(str(path), message)

    def test_binding_print_contains_profile_and_model_without_key(self):
        content = OPENAI_PROFILE + """
[capabilities]
summary = "deepseek"
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(env={}, path=path)
        rendered = format_engine_bindings(registry)
        self.assertIn("summary", rendered)
        self.assertIn("deepseek", rendered)
        self.assertIn("deepseek-model", rendered)
        self.assertNotIn("sk-file", rendered)

    def test_capability_fallback_chain_parsing_env_override_and_formatting(self):
        content = (
            OPENAI_PROFILE
            + """
[engines.backup]
kind = "openai"
base_url = "https://backup.example/v1"
model = "backup-model"
api_key = "sk-backup"

[capabilities]
summary = ["deepseek", "backup", "deepseek"]
title = "deepseek"
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = write_engines(Path(tmpdir), content)
            registry = load_engines(
                env={"YOUTUMD_CAPABILITY_TITLE": "backup, deepseek"},
                path=path,
            )
        self.assertEqual(registry.capabilities["summary"], "deepseek")
        self.assertEqual(registry.capability_chains["summary"], ("deepseek", "backup"))
        summary_profile = registry.profile_for("summary")
        self.assertIsNotNone(summary_profile)
        self.assertEqual(summary_profile.name, "deepseek")
        self.assertEqual([fb.name for fb in summary_profile.fallbacks], ["backup"])

        title_profile = registry.profile_for("title")
        self.assertIsNotNone(title_profile)
        self.assertEqual(title_profile.name, "backup")
        self.assertEqual([fb.name for fb in title_profile.fallbacks], ["deepseek"])

        rendered = format_engine_bindings(registry)
        self.assertIn("备选: backup / backup-model", rendered)
        self.assertNotIn("sk-backup", rendered)

    def test_fallback_chain_rejects_invalid_kind_or_empty_entry(self):
        bad_kind = (
            OPENAI_PROFILE
            + LOCAL_PROFILE
            + """
[capabilities]
summary = ["deepseek", "local"]
"""
        )
        bad_entry = (
            OPENAI_PROFILE
            + """
[capabilities]
summary = ["deepseek", ""]
"""
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path_kind = write_engines(Path(tmpdir), bad_kind)
            with self.assertRaises(ValueError):
                load_engines(env={}, path=path_kind)
            path_entry = write_engines(Path(tmpdir), bad_entry)
            with self.assertRaises(ValueError):
                load_engines(env={}, path=path_entry)


if __name__ == "__main__":
    unittest.main()
