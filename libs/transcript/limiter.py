"""Per-egress rate limiting for subtitle downloads.

YouTube throttles by egress, not by video, so the backoff state is keyed by an
explicit egress name (for example the proxy node) and shared by every task
that uses it.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

DEFAULT_STATE_PATH = Path(
    os.environ.get("YOUTUMD_LIMITER_STATE", "~/.cache/youtumd/limiter.json")
).expanduser()
DEFAULT_BASE_DELAY = 60
DEFAULT_MAX_DELAY = 3600


@dataclass
class EgressLimiter:
    """Exponential backoff shared by every task using the same egress."""

    state_path: Path = DEFAULT_STATE_PATH
    egress_key: str = "default"
    base_delay: int = DEFAULT_BASE_DELAY
    max_delay: int = DEFAULT_MAX_DELAY

    def wait_seconds(self, now: Optional[float] = None) -> int:
        """Seconds the egress is still blocked; 0 when it may be used."""
        entry = self._entry(self._load())
        current = now if now is not None else time.time()
        remaining = float(entry.get("blocked_until", 0.0)) - current
        return max(0, math.ceil(remaining))

    def record_rate_limit(self, now: Optional[float] = None) -> int:
        """Record a 429 and return the delay applied to this egress."""
        state = self._load()
        entry = self._entry(state)
        failures = int(entry.get("failures", 0)) + 1
        delay = min(self.max_delay, self.base_delay * (2 ** (failures - 1)))
        entry["failures"] = failures
        entry["blocked_until"] = (now if now is not None else time.time()) + delay
        state[self.egress_key] = entry
        self._save(state)
        return delay

    def record_success(self) -> None:
        """Clear the backoff after a successful download."""
        state = self._load()
        state.pop(self.egress_key, None)
        self._save(state)

    def _entry(self, state: Dict[str, Dict[str, float]]) -> Dict[str, float]:
        return state.get(self.egress_key, {})

    def _load(self) -> Dict[str, Dict[str, float]]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, state: Dict[str, Dict[str, float]]) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass
