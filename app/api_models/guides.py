"""Response models of ``/api/guides/*`` (the user guides)."""

from __future__ import annotations

from app.api_models.base import ApiModel


class GuideSummary(ApiModel):
    slug: str
    title: str
    summary: str | None = None


class GuideTocEntry(ApiModel):
    id: str | None = None
    text: str
    level: int


class Guide(ApiModel):
    """``GET /api/guides/{slug}``: the guide rendered to HTML with its table of contents."""

    slug: str
    title: str
    html: str
    toc: list[GuideTocEntry]
