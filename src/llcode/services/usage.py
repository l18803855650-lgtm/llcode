"""Usage aggregation facade."""
from __future__ import annotations

from llcode.usage import aggregate


class UsageService:
    def aggregate(self) -> dict:
        return aggregate()
