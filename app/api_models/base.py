"""The base class every response model derives from."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

#: A number the route returns as is (``3`` stays ``3``, ``3.0`` stays ``3.0``).
Number = int | float


class ApiModel(BaseModel):
    """``extra="allow"`` keeps every field a route returns today; tighten a group to ``forbid`` only
    once a test shows the route emits nothing else."""

    model_config = ConfigDict(extra="allow")
