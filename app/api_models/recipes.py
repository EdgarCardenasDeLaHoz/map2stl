"""Response models of ``/api/recipes/*``."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel


class RecipeImported(ApiModel):
    """``POST /api/recipes/import``: the recipe (region, cut, settings) the client re-creates."""

    recipe: dict[str, Any]

