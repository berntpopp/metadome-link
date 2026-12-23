"""Off-loop access to the result cache.

A long protein's landscape is tens of megabytes of JSON: reading, copying and
validating it takes seconds, which must not stall every other request.
"""

from __future__ import annotations

import asyncio
from typing import Any

from metadome_link.api.models import validate_cached_landscape
from metadome_link.cache.store import ResultCache


async def read_landscape(cache: ResultCache, transcript_id: str) -> dict[str, Any] | None:
    """Return the validated cached landscape, or ``None`` on a miss."""

    def read() -> dict[str, Any] | None:
        return validate_cached_landscape(cache.get_result(transcript_id), transcript_id)

    return await asyncio.to_thread(read)


async def store_landscape(
    cache: ResultCache, transcript_id: str, landscape: dict[str, Any]
) -> None:
    """Persist a validated landscape."""
    await asyncio.to_thread(cache.put_result, transcript_id, landscape)
