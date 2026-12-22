"""Package version helpers (single source: pyproject.toml)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def get_package_version() -> str:
    """Read [project].version from pyproject.toml next to the repo root."""
    root = Path(__file__).resolve().parent.parent
    pyproject = root / "pyproject.toml"
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        import tomli as tomllib  # type: ignore

    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version")
    if not version:
        raise RuntimeError(f"version missing in {pyproject}")
    return str(version)
