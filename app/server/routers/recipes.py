"""
routers/recipes.py - POST /api/recipes/import (F-CUT).

Takes a recipe ``.json`` or a ``.3mf`` that embeds one (multipart ``file``) and returns
``{"recipe": {...}}``, or 400 ``{"error": message}``. The client then recreates the region,
cut and settings. See core/export/recipe.py.
"""

from __future__ import annotations

from fastapi import APIRouter, UploadFile
from fastapi.responses import JSONResponse

from app.api_models.errors import ApiError
from app.api_models.recipes import RecipeImported
from app.server.core.export.recipe import load_recipe

router = APIRouter(tags=["recipes"])

MAX_BYTES = 512 * 1024 * 1024   # a 3MF of a big city model; the recipe is a few KB inside


@router.post("/api/recipes/import", responses={200: {"model": RecipeImported}, 400: {"model": ApiError}})
async def import_recipe(file: UploadFile):
    """Import a recipe file and apply it to a region."""
    content = await file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        return JSONResponse({"error": "The file is too large."}, status_code=400)
    try:
        return {"recipe": load_recipe(content, file.filename or "")}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
