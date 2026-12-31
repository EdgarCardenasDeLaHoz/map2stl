"""Response models of ``/api/registration/*``: packs, plate registration tasks, the model critic."""

from __future__ import annotations

from typing import Any

from app.api_models.base import ApiModel, Number


class BBoxNSEW(ApiModel):
    north: Number
    south: Number
    east: Number
    west: Number


class RegistrationPack(ApiModel):
    slug: str
    city: str | None = None
    region: str | None = None
    window: BBoxNSEW
    placeable: bool
    scorable: bool
    surveyed: bool
    verdict: str | None = None


class RegistrationPacks(ApiModel):
    """``GET /api/registration/packs``."""

    packs: list[RegistrationPack]


class RegistrationMatch(ApiModel):
    """``GET /api/registration/match``: the pack a mesh-library file depicts, or null."""

    rel_path: str
    slug: str | None = None


class PlateRegistrationTask(ApiModel):
    """A plate-registration task snapshot (start, status, cancel); ``result`` is set once done."""

    task_id: str
    status: str
    stage: str | None = None
    progress: Number
    message: str | None = None
    error: str | None = None
    params: dict[str, Any]
    elapsed_s: Number
    result: Any = None


class CriticReference(ApiModel):
    kind: str
    slug: str | None = None
    city: str
    surveyed: bool
    overlap: Number | None = None


class CriticReferences(ApiModel):
    """``GET /api/registration/critic/references``: overlapping packs, best first, then the nDSM option."""

    references: list[CriticReference]


class CriticScore(ApiModel):
    """``POST /api/registration/critic/score``: the critic's result (reference, model, per-building errors)."""

    reference: Any = None
    model: Any = None
