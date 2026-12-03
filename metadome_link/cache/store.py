"""On-disk SQLite result cache and in-memory TTL/LRU cache for metadome-link.

Two cache layers are provided:

* ``TTLCache`` — a generic, synchronous, key→value in-memory cache with a
  per-entry TTL and LRU eviction.  An injectable *clock* function lets tests
  simulate time without real sleeps, and ``ttl=0`` acts as an immediate-miss
  sentinel.

* ``ResultCache`` — an SQLite-backed store for completed MetaDome tolerance
  landscapes, with a ``TTLCache`` LRU layer in front.  Keying is by
  ``(transcript_id, data_version)`` so a different ``data_version`` always
  misses, allowing safe schema bumps.

CLI entry point ``main()`` (the ``metadome-link-cache`` script) exposes
``status``, ``clear``, and an operational, bounded ``warm`` command.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import sqlite3
import threading
import time as _time_module
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import typer

from metadome_link import provenance
from metadome_link.api.response import parse_json_text
from metadome_link.config import ServerSettings, settings
from metadome_link.constants import METADOME_DATA_VERSION, data_profile
from metadome_link.exceptions import MetaDomeError, UpstreamSchemaError

# ---------------------------------------------------------------------------
# TTLCache
# ---------------------------------------------------------------------------


class TTLCache[K, V]:
    """A generic in-memory LRU cache with per-entry TTL expiry.

    Args:
        maxsize: Maximum number of entries.  ``0`` disables the cache entirely
            (every ``set`` is a no-op; every ``get`` returns ``None``).
        ttl: Time-to-live in seconds.  ``0`` (or any non-positive value) means
            entries expire immediately — every ``get`` returns ``None``.  This
            enables deterministic testing without real sleeps.
        clock: Optional callable returning the current time as a float
            (monotonic seconds).  Defaults to ``time.monotonic``; inject a
            controllable function in tests.
    """

    def __init__(
        self,
        *,
        maxsize: int,
        ttl: float,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Initialise the TTL + LRU cache."""
        self._maxsize = maxsize
        self._ttl = ttl
        self._clock: Callable[[], float] = clock if clock is not None else _time_module.monotonic
        # OrderedDict preserves insertion/access order for LRU semantics.
        # Values are (expires_at, payload) tuples.
        self._store: OrderedDict[Any, tuple[float, Any]] = OrderedDict()

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get(self, key: K) -> V | None:
        """Return the stored value for *key*, or ``None`` on miss or expiry."""
        if self._maxsize <= 0 or self._ttl <= 0:
            return None
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self._clock() >= expires_at:
            del self._store[key]
            return None
        # Move to most-recently-used end
        self._store.move_to_end(key)
        result: V = value
        return result

    def set(self, key: K, value: V) -> None:
        """Store *value* under *key*, evicting the LRU entry if the cache is full."""
        if self._maxsize <= 0 or self._ttl <= 0:
            return
        expires_at = self._clock() + self._ttl
        self._store[key] = (expires_at, value)
        self._store.move_to_end(key)
        # Evict until within capacity
        while len(self._store) > self._maxsize:
            self._store.popitem(last=False)

    def clear(self) -> None:
        """Remove all entries from the cache."""
        self._store.clear()

    @property
    def size(self) -> int:
        """Current number of entries (including potentially-expired ones)."""
        return len(self._store)


# ---------------------------------------------------------------------------
# ResultCache
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    transcript_id TEXT NOT NULL,
    data_version  TEXT NOT NULL,
    fetched_at    TEXT NOT NULL,
    json          TEXT NOT NULL,
    PRIMARY KEY (transcript_id, data_version)
);
"""


class ResultCache:
    """SQLite-backed store for completed MetaDome tolerance landscapes.

    An in-memory LRU front-cache (``TTLCache``) sits in front of the SQLite
    database.  Cache keys are ``(transcript_id, data_version)`` — a change in
    ``data_version`` always causes a miss, enabling safe schema bumps.

    The parent directory of ``db_path`` is created automatically.

    Args:
        db_path: Path to the SQLite database file.  Defaults to
            ``settings.cache.db_path``.
        data_version: Pinned data-version string used as the secondary key.
            Defaults to ``METADOME_DATA_VERSION``.
        lru_maxsize: In-memory LRU capacity.  Defaults to
            ``settings.cache.lru_results``.  Pass ``0`` to disable the LRU.
    """

    def __init__(
        self,
        db_path: str | None = None,
        data_version: str | None = None,
        lru_maxsize: int | None = None,
    ) -> None:
        """Open (or create) the SQLite database and the in-memory LRU layer."""
        self._db_path = db_path if db_path is not None else settings.cache.db_path
        self._data_version = data_version if data_version is not None else METADOME_DATA_VERSION
        _maxsize = lru_maxsize if lru_maxsize is not None else settings.cache.lru_results
        # LRU entries live indefinitely (no TTL on disk entries — disk is the
        # authoritative source; LRU is purely an acceleration layer).
        # Each entry keeps its upstream fetch time (Response-Envelope v1.2).
        self._lru: TTLCache[str, tuple[dict[str, Any], str | None]] = TTLCache(
            maxsize=_maxsize, ttl=float("inf")
        )
        self._lock = threading.RLock()
        self._closed = False

        # Ensure parent directory exists
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)

        # Open SQLite in autocommit mode so write methods own explicit
        # BEGIN IMMEDIATE / COMMIT / ROLLBACK transactions under self._lock.
        self._conn = sqlite3.connect(
            self._db_path,
            check_same_thread=False,
            isolation_level=None,
        )
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.execute(_SCHEMA)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @property
    def data_version(self) -> str:
        """Return the pinned profile identity used by this cache."""
        return self._data_version

    def get_result(self, transcript_id: str) -> dict[str, Any] | None:
        """Return the cached landscape for *transcript_id*, or ``None`` on miss.

        Checks the in-memory LRU first; falls back to SQLite.
        """
        with self._lock:
            cached = self._lru.get(transcript_id)
            if cached is not None:
                provenance.fetched(cached[1])
                return copy.deepcopy(cached[0])

            row = self._conn.execute(
                "SELECT json, fetched_at FROM results WHERE transcript_id = ? AND data_version = ?",
                (transcript_id, self._data_version),
            ).fetchone()
            if row is None:
                return None
            decoded = parse_json_text(row[0], field="cache_body")
            if not isinstance(decoded, dict):
                raise UpstreamSchemaError(
                    "MetaDome cache contains a non-object JSON value.", field="cache_body"
                )
            value: dict[str, Any] = decoded
            try:
                fetched_at: str | None = provenance.utc(row[1])
            except ValueError:  # unreadable stamp: the envelope reports this request instead
                fetched_at = None
            provenance.fetched(fetched_at)
            # Warm the LRU with an isolated copy
            self._lru.set(transcript_id, (copy.deepcopy(value), fetched_at))
            return value

    def put_result(self, transcript_id: str, landscape: dict[str, Any]) -> None:
        """Store *landscape* for *transcript_id*, replacing any existing entry."""
        fetched_at = provenance.utc()
        blob = json.dumps(landscape, ensure_ascii=False)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO results (transcript_id, data_version, fetched_at, json)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT (transcript_id, data_version) DO UPDATE
                        SET fetched_at = excluded.fetched_at,
                            json       = excluded.json
                    """,
                    (transcript_id, self._data_version, fetched_at, blob),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            self._lru.set(transcript_id, (copy.deepcopy(landscape), fetched_at))

    def cached_transcript_ids(self) -> list[str]:
        """Return all transcript ids stored for the current data_version."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT transcript_id FROM results WHERE data_version = ? ORDER BY transcript_id",
                (self._data_version,),
            ).fetchall()
            return [r[0] for r in rows]

    def stats(self) -> dict[str, Any]:
        """Return a summary of cache state.

        Keys:
            ``on_disk``: number of entries in SQLite for the current version.
            ``lru_size``: number of entries in the in-memory LRU.
            ``data_version``: the pinned data version string.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM results WHERE data_version = ?",
                (self._data_version,),
            ).fetchone()
            on_disk: int = row[0] if row else 0
            return {
                "on_disk": on_disk,
                "lru_size": self._lru.size,
                "data_version": self._data_version,
            }

    def clear(self) -> int:
        """Delete all entries for the current data_version.

        Returns the number of deleted rows.
        """
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    "DELETE FROM results WHERE data_version = ?",
                    (self._data_version,),
                )
                deleted = cur.rowcount
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise
            self._lru.clear()
            return deleted

    def close(self) -> None:
        """Close the SQLite connection.  Idempotent — safe to call multiple times."""
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


# ---------------------------------------------------------------------------
# CLI (metadome-link-cache)
# ---------------------------------------------------------------------------

MAX_WARM_GENES = 32
MAX_WARM_CONCURRENCY = 4
_WARM_GENE_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,63}$")


@dataclass(frozen=True)
class WarmResult:
    """Outcome for one normalized gene supplied to the cache warmer."""

    gene: str
    transcript_id: str | None = None
    error: str | None = None


def _normalize_warm_genes(genes: list[str]) -> list[str]:
    """Validate, normalize, de-duplicate, and bound a warm request."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in genes:
        gene = raw.strip().upper()
        if not _WARM_GENE_RE.fullmatch(gene):
            raise ValueError(
                "Each gene must be 1-64 letters/digits and may contain only '.' or '-'."
            )
        if gene not in seen:
            normalized.append(gene)
            seen.add(gene)
    if len(normalized) > MAX_WARM_GENES:
        raise ValueError(f"At most {MAX_WARM_GENES} unique genes may be warmed at once.")
    return normalized


async def _warm_cache(genes: list[str], *, config: ServerSettings = settings) -> list[WarmResult]:
    """Warm through the production path with a fixed, cancellation-safe worker pool."""
    # Local imports avoid the api.client -> cache package -> store cycle.
    from metadome_link.api.client import MetaDomeClient
    from metadome_link.services.metadome_service import MetaDomeService

    normalized = _normalize_warm_genes(genes)
    if not normalized:
        return []
    profile = data_profile(config.metadome.genome_build)
    client = MetaDomeClient(config)
    cache = ResultCache(
        db_path=config.cache.db_path,
        data_version=profile.data_version,
        lru_maxsize=config.cache.lru_results,
    )
    service = MetaDomeService(client, cache, settings=config)
    outcomes: list[WarmResult | None] = [None] * len(normalized)
    work: asyncio.Queue[tuple[int, str]] = asyncio.Queue()
    for item in enumerate(normalized):
        work.put_nowait(item)

    async def warm_one(gene: str) -> WarmResult:
        try:
            resolution = await service.resolve_transcript(gene, response_mode="minimal")
            transcript_id = resolution.get("canonical_transcript_id")
            if not isinstance(transcript_id, str):
                raise ValueError("No analyzable canonical transcript was resolved.")
            landscape = await service.get_landscape(
                transcript_id,
                limit=1,
                offset=0,
                response_mode="minimal",
            )
            if landscape.get("status") == "processing" or cache.get_result(transcript_id) is None:
                raise ValueError("Landscape is still processing and was not cached.")
            return WarmResult(gene=gene, transcript_id=transcript_id)
        except MetaDomeError as exc:
            return WarmResult(gene=gene, error=exc.message)
        except ValueError as exc:
            return WarmResult(gene=gene, error=str(exc))
        except Exception as exc:  # pragma: no cover - defensive CLI boundary
            return WarmResult(gene=gene, error=f"Unexpected internal error ({type(exc).__name__}).")

    async def worker() -> None:
        while True:
            try:
                index, gene = work.get_nowait()
            except asyncio.QueueEmpty:
                return
            try:
                outcomes[index] = await warm_one(gene)
            finally:
                work.task_done()

    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(min(MAX_WARM_CONCURRENCY, len(normalized))):
                group.create_task(worker())
    finally:
        await service.aclose()
        cache.close()
    return [
        outcome
        if outcome is not None
        else WarmResult(gene=normalized[index], error="Unexpected internal worker failure.")
        for index, outcome in enumerate(outcomes)
    ]


app = typer.Typer(
    name="metadome-link-cache",
    help="Manage the MetaDome result cache.",
    add_completion=False,
)


@app.command()
def status() -> None:
    """Print cache statistics (on-disk count, LRU size, data version)."""
    profile = data_profile(settings.metadome.genome_build)
    cache = ResultCache(data_version=profile.data_version)
    try:
        s = cache.stats()
    finally:
        cache.close()
    typer.echo(f"data_version : {s['data_version']}")
    typer.echo(f"on_disk      : {s['on_disk']}")
    typer.echo(f"lru_size     : {s['lru_size']}")


@app.command()
def clear(
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
) -> None:
    """Clear all cached results for the current data version."""
    if not yes:
        typer.confirm("This will delete all cached results. Continue?", abort=True)
    profile = data_profile(settings.metadome.genome_build)
    cache = ResultCache(data_version=profile.data_version)
    try:
        count = cache.clear()
    finally:
        cache.close()
    typer.echo(f"Cleared {count} cached result(s).")


@app.command()
def warm(
    genes: list[str] = typer.Argument(..., help="Gene symbol(s) to pre-warm."),
) -> None:
    """Resolve genes and cache their completed landscapes for the configured profile."""
    try:
        normalized = _normalize_warm_genes(genes)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="GENES") from exc
    profile = data_profile(settings.metadome.genome_build)
    typer.echo(f"profile: {profile.genome_build} ({profile.data_version})")
    outcomes = asyncio.run(_warm_cache(normalized, config=settings))
    failed = False
    for outcome in outcomes:
        if outcome.error is None:
            typer.echo(f"warmed {outcome.gene} -> {outcome.transcript_id}")
        else:
            failed = True
            typer.echo(f"failed {outcome.gene}: {outcome.error}", err=True)
    if failed:
        raise typer.Exit(code=1)


def main() -> None:
    """Entry point for the ``metadome-link-cache`` console script."""
    app()
