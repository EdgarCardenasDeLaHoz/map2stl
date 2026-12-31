"""Domain-error hierarchy: one base, one HTTP status per kind (F-ERRORS).

Library code raises these; ``app/server/core/errors.py`` maps them to responses. Existing error
classes are re-parented by *adding* a kind next to their old base, so ``except ValueError`` and
friends keep working. Every re-parented class writes its own ``http_status``: the status is never
left to resolve through the MRO.
"""
from __future__ import annotations


class Map2stlError(Exception):
    """Base of every domain error; ``http_status`` is what the server answers."""

    http_status: int = 500


class InputError(Map2stlError):
    """The request cannot be served as asked."""

    http_status = 400


class NotFoundError(Map2stlError):
    http_status = 404


class ConflictError(Map2stlError):
    """The request is fine but the current state cannot serve it (a precondition is missing)."""

    http_status = 409


class GoneError(Map2stlError):
    """Something that existed (a stored DEM, a session) is no longer there."""

    http_status = 410


class TooLargeError(Map2stlError):
    http_status = 413


class UpstreamError(Map2stlError):
    """A remote service failed or answered nonsense."""

    http_status = 502


class UnavailableError(Map2stlError):
    """A capability or resource is not available right now."""

    http_status = 503


class CancelledByUser(Map2stlError):
    """The user cancelled; named so it does not shadow ``asyncio.CancelledError``."""

    http_status = 499
