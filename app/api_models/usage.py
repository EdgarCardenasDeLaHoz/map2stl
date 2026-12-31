"""Response models of ``/api/usage/*`` (the local usage log and the provider budgets)."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel


class UsageWritten(ApiModel):
    """``POST /api/usage``."""

    written: int
    enabled: bool


class UsageFile(ApiModel):
    name: str
    bytes: int


class UsageStatus(ApiModel):
    """``GET /api/usage/status``."""

    enabled: bool
    dir: str
    files: list[UsageFile]


class GoogleUsage(ApiModel):
    """``GET /api/usage/google``: per request kind, the month's count, its cap and a label."""

    month: str
    kinds: dict[str, dict[str, Any]]


class NetUsage(ApiModel):
    """``GET /api/usage/net``: calls per host in the last 24 h, budget warnings, offline switch."""

    hosts: Any
    warnings: Any
    offline: bool
