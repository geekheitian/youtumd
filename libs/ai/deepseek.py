"""Compatibility aliases for the generalized OpenAI-compatible client.

DeepSeek was the first OpenAI-compatible profile; capability code now binds
profiles from engines.toml, so this module keeps old import paths working.
"""

from libs.ai.openai_client import call_openai, call_openai_result

call_deepseek = call_openai
call_deepseek_result = call_openai_result
