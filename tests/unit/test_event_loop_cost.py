"""Large landscapes must not stall the event loop, nor change what callers receive."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from metadome_link.api import response as response_module
from metadome_link.api.client import MetaDomeClient
from metadome_link.api.response import parse_json_text
from metadome_link.cache.store import ResultCache
from metadome_link.config import ServerSettings
from metadome_link.exceptions import UpstreamSchemaError, UpstreamUnavailableError
from metadome_link.services import shaping
from metadome_link.services.metadome_service import MetaDomeService

BASE = "https://www.metadome.app/metadome/api"
FX = Path(__file__).parents[1] / "fixtures" / "metadome"
TID = "ENST00000269305.9"


@respx.mock
async def test_landscape_cache_work_runs_off_the_event_loop(tmp_path: Path) -> None:
    respx.get(f"{BASE}/status/GRCh38.p14/{TID}").mock(
        return_value=httpx.Response(200, json={"status": "SUCCESS"})
    )
    respx.get(f"{BASE}/result/GRCh38.p14/{TID}").mock(
        return_value=httpx.Response(200, text=(FX / "result_TP53.json").read_text())
    )
    threads: dict[str, set[int]] = {"get": set(), "put": set()}

    class _Cache(ResultCache):
        def get_result(self, transcript_id: str) -> dict[str, Any] | None:
            threads["get"].add(threading.get_ident())
            return super().get_result(transcript_id)

        def put_result(self, transcript_id: str, landscape: dict[str, Any]) -> None:
            threads["put"].add(threading.get_ident())
            super().put_result(transcript_id, landscape)

    settings = ServerSettings()
    cache = _Cache(db_path=str(tmp_path / "c.sqlite"))
    service = MetaDomeService(MetaDomeClient(settings), cache, settings=settings)
    try:
        await service.get_landscape(TID, limit=1, offset=0, response_mode="compact")
        await service.get_position(TID, 175, response_mode="compact")
    finally:
        await service.aclose()
        cache.close()
    assert threads["get"] and threads["put"]
    assert threading.get_ident() not in threads["get"] | threads["put"]


def test_plain_text_skips_the_per_character_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(_char: str) -> int:
        raise AssertionError("scanned a well-formed string character by character")

    monkeypatch.setattr(response_module, "ord", _fail, raising=False)
    assert parse_json_text('{"a": ["plain", "é😀"]}') == {"a": ["plain", "é😀"]}


@pytest.mark.parametrize("bad", [r'"\ud800"', r'"\udc00"', r'{"\ud800x": 1}'])
def test_lone_surrogates_are_still_rejected(bad: str) -> None:
    with pytest.raises(UpstreamSchemaError):
        parse_json_text(bad)


def _page(rows: int) -> dict[str, Any]:
    row = {"protein_pos": 1, "ClinVar": [{"alt": "é", "type": "missense"}], "note": "x" * 90}
    return {
        "positional_annotation": [{**row, "protein_pos": i} for i in range(rows)],
        "nested": {"other": ["y" * (i % 7) for i in range(rows // 2)]},
        "pagination": {"total": rows * 3, "offset": 0, "limit": rows, "returned": rows},
    }


def _reference_guard(payload: dict[str, Any], max_chars: int) -> dict[str, Any]:
    """The straightforward re-serialise-every-step truncation the guard must equal."""
    result = copy.deepcopy(payload)
    dropped: dict[str, int] = {}
    while len(json.dumps(result)) > max_chars:
        label, container, key = max(
            shaping._guard_list_targets(result), key=lambda t: len(t[1][t[2]])
        )
        step = min(8, len(container[key]))
        container[key] = container[key][:-step]
        dropped[label] = dropped.get(label, 0) + step
        parts = [f"{k}: {n} item(s) dropped" for k, n in sorted(dropped.items())]
        result["dropped_summary"] = "Truncated to fit response budget. " + "; ".join(parts) + "."
    shaping._reconcile_pagination(result)
    return result


@pytest.mark.parametrize("max_chars", [600, 2_000, 9_000, 20_000])
def test_budget_guard_result_is_unchanged(max_chars: int) -> None:
    payload = _page(200)
    assert shaping.char_budget_guard(payload, max_chars=max_chars) == _reference_guard(
        payload, max_chars
    )


def test_budget_guard_does_not_reserialise_the_payload_per_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    whole = 0
    real = json.dumps

    def _dumps(value: Any, **kwargs: Any) -> str:
        nonlocal whole
        whole += isinstance(value, dict) and "pagination" in value
        return real(value, **kwargs)

    monkeypatch.setattr(shaping.json, "dumps", _dumps)
    shaping.char_budget_guard(_page(1000), max_chars=20_000)
    assert whole <= 4


class _NotGzip(httpx.AsyncByteStream):
    async def __aiter__(self):  # type: ignore[no-untyped-def]
        yield b"not gzip"


@respx.mock
async def test_undecodable_body_is_upstream_unavailable() -> None:
    respx.get(f"{BASE}/status/GRCh38.p14/{TID}").mock(
        return_value=httpx.Response(200, headers={"Content-Encoding": "gzip"}, stream=_NotGzip())
    )
    settings = ServerSettings()
    settings.metadome.max_retries = 0
    client = MetaDomeClient(settings)
    try:
        with pytest.raises(UpstreamUnavailableError):
            await client.get_status(TID)
    finally:
        await client.aclose()
