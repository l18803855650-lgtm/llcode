"""Usage aggregation facade."""
from __future__ import annotations

from typing import Any

from llcode.usage import aggregate


class UsageService:
    def aggregate(self, *, context_tokens: int = 0, context_window: int = 0) -> dict[str, Any]:
        data = aggregate()
        data["context_tokens"] = int(context_tokens or 0)
        data["context_window"] = int(context_window or 0)
        return data
