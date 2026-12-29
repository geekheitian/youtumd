"""Keep local credentials out of test collection and CLI subprocesses."""

import os

import pytest


def pytest_configure(config: pytest.Config) -> None:
    environment = pytest.MonkeyPatch()
    environment.setenv("PYTHON_DOTENV_DISABLED", "1")
    environment.setenv("YOUTUMD_ENGINES_FILE", os.devnull)
    config.add_cleanup(environment.undo)
