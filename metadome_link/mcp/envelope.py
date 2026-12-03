"""MCP envelope boundary: success/_meta injection and structured errors.

Tools return a plain dict; :func:`run_mcp_tool` injects ``success`` and ``_meta``
on success, and converts any exception into a structured error dict (returned,
never raised) so the LLM sees a typed failure rather than an opaque masked
message.

Every ``_meta`` (success AND error) carries ``data_versions = DATA_VERSIONS`` --
the universal pinned-data/data-currency invariant -- and ``unsafe_for_clinical_use =
True``, the fleet-standard per-call research-use disclaimer (2026-07-03
standardization: every tool response, every ``response_mode``, success and
error paths alike). The per-call ``_meta`` is otherwise kept lean and tiered
by ``response_mode`` (see :func:`_shape_meta`), but these two keys are never
stripped, not even at ``minimal``.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastmcp.tools import ToolResult
from pydantic import ValidationError as PydanticValidationError

from metadome_link import provenance
from metadome_link.constants import (
    DATA_VERSIONS,
    DEFAULT_RESPONSE_MODE,
    MAX_RESPONSE_CHARS,
)
from metadome_link.exceptions import (
    AmbiguousQueryError,
    MetaDomeError,
)
from metadome_link.mcp import metrics
from metadome_link.mcp._sanitize import sanitize_message
from metadome_link.mcp.next_commands import cmd, default_error_next_commands
from metadome_link.mcp.payload import canonical_meta_pagination, nest_payload
from metadome_link.services.shaping import char_budget_guard

logger = logging.getLogger(__name__)

# Per-call _meta is kept lean: static provenance (citation, the MetaDome release)
# lives ONLY in get_server_capabilities. Per-call _meta carries data_versions and
# unsafe_for_clinical_use (always) plus the dynamic fields: tool, request_id,
# elapsed_ms, on a successful data result the v1.2 provenance (source, data_version,
# retrieved_at), and [next_commands, capabilities_version] -- the last two tiered by
# response_mode (see _shape_meta).
_RETRYABLE = {"rate_limited", "upstream_unavailable"}

#: The fleet's closed six-value error taxonomy (Response-Envelope Standard v1).
#: The default/catch-all code is ``internal``; ``MetaDomeError`` subclasses each
#: pin one. No path may emit a code outside this set.
_TAXONOMY = frozenset(
    {
        "invalid_input",
        "not_found",
        "ambiguous_query",
        "upstream_unavailable",
        "rate_limited",
        "internal",
    }
)

#: Map any legacy/off-enum code onto the closed six-value enum. Applied at the
#: single classification chokepoint so no path -- typed exception, McpToolError,
#: or fallback -- can surface a code outside :data:`_TAXONOMY`. ``data_unavailable``
#: (a MetaDome landscape the upstream could not deliver) folds into
#: ``upstream_unavailable``; ``internal_error`` into ``internal``.
_CANON: dict[str, str] = {
    "data_unavailable": "upstream_unavailable",
    "internal_error": "internal",
}


def _canonical_code(code: str) -> str:
    """Return the canonical fleet error code (map legacy, then validate)."""
    canon = _CANON.get(code, code)
    return canon if canon in _TAXONOMY else "internal"


#: Structured error fields lifted from ``MetaDomeError.extra`` onto the envelope.
_EXTRA_FIELDS = ("field", "hint", "allowed_values", "candidates")

#: A tool body returns either a plain success dict (``success``/``_meta`` injected
#: here) or, on error, a :class:`ToolResult` flagged ``is_error=True`` that carries
#: the structured error envelope. The ``is_error`` flag is REQUIRED by
#: Response-Envelope Standard v1 so a client that branches on MCP ``isError`` sees
#: the failure (a plain error dict is ``isError=false`` -- a silent success).
type ToolReturn = dict[str, Any] | ToolResult


@dataclass
class McpErrorContext:
    """Per-call context so envelopes can name the failing tool and recovery."""

    tool_name: str
    fallback: dict[str, Any] | None = field(default=None)
    arguments: dict[str, Any] = field(default_factory=dict)
    #: The caller's verbosity, used to tier _meta (see :func:`_shape_meta`).
    response_mode: str = DEFAULT_RESPONSE_MODE


class McpToolError(Exception):
    """Raised inside a tool body to emit a specific error code/message."""

    def __init__(self, error_code: str, message: str, **extra: object) -> None:
        """Store an error code, client-safe message, and structured extras."""
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.extra: dict[str, object] = dict(extra)


def _request_id() -> str:
    return uuid.uuid4().hex[:12]


def _capabilities_version() -> str | None:
    """Cached discovery-contract hash for the ``_meta`` echo (never raises).

    ``metadome_link.mcp.capabilities`` is built in a later task; guard the import
    so the envelope still works (omitting the field) before it exists.
    """
    try:
        from metadome_link.mcp.capabilities import (  # type: ignore[import-untyped, import-not-found, unused-ignore]
            capabilities_version,
        )

        version: object = capabilities_version()
    except Exception:  # pragma: no cover - the _meta echo must never break a tool
        return None
    return str(version) if version else None


def _runtime_data_versions() -> dict[str, str]:
    """Return the registered service provenance, or the default before startup."""
    try:
        from metadome_link.mcp.service_adapters import get_metadome_service

        return get_metadome_service().data_versions
    except Exception:
        return dict(DATA_VERSIONS)


#: Map a pydantic error ``type`` to a FIXED reason so no caller-supplied input
#: value (which the pydantic ``msg`` can echo) reaches the caller-visible frame.
_PYDANTIC_REASONS: dict[str, str] = {
    "missing": "the argument is required",
    "int_parsing": "expected an integer",
    "int_type": "expected an integer",
    "float_parsing": "expected a number",
    "string_type": "expected a string",
    "bool_parsing": "expected a boolean",
    "list_type": "expected a list",
    "greater_than": "the value is below the allowed minimum",
    "greater_than_equal": "the value is below the allowed minimum",
    "less_than": "the value is above the allowed maximum",
    "less_than_equal": "the value is above the allowed maximum",
    "enum": "the value is not one of the allowed options",
    "extra_forbidden": "the argument is not recognized",
}


def _safe_message(exc: BaseException) -> str:
    # Strip forbidden control/zero-width/bidi/NUL code points from every
    # caller-visible message (upstream bodies are severed at the API client, so
    # the text here is server/developer-authored; this is the defensive backstop).
    return sanitize_message(str(exc) or exc.__class__.__name__)


def _classify(exc: BaseException) -> tuple[str, str]:
    """Return ``(error_code, client_safe_message)`` for an exception.

    Any :class:`MetaDomeError` subclass maps to its declared ``error_code`` (and
    surfaces its own message). ``McpToolError`` carries an explicit code. Pydantic
    binding errors become ``invalid_input``; anything else is ``internal``.
    """
    if isinstance(exc, McpToolError):
        return _canonical_code(exc.error_code), exc.message
    if isinstance(exc, MetaDomeError):
        code = _canonical_code(getattr(exc, "error_code", "internal"))
        if code in ("rate_limited", "upstream_unavailable"):
            # Don't leak upstream detail; give a stable, actionable message.
            generic = {
                "rate_limited": "Upstream rate limit hit. Retry shortly.",
                "upstream_unavailable": "MetaDome is temporarily unavailable.",
            }[code]
            return code, exc.message or generic
        return code, _safe_message(exc)
    if isinstance(exc, PydanticValidationError):
        first = exc.errors()[0]
        # The pydantic ``msg`` can echo the caller's input value; use a FIXED reason
        # keyed on the error ``type`` instead. The ``loc`` (argument name) is
        # caller-controlled, so code-point-strip it before echoing.
        loc = sanitize_message(".".join(str(p) for p in first["loc"]) or "input")
        reason = _PYDANTIC_REASONS.get(str(first.get("type", "")), "the value is not valid")
        return "invalid_input", sanitize_message(f"Invalid input -- `{loc}`: {reason}.")
    return "internal", "An internal error occurred. The request was not completed."


def classify_exception(exc: BaseException) -> tuple[str, str]:
    """Public per-item classifier: ``(error_code, client-safe message)``.

    Batch tools catch typed exceptions per item and need the same taxonomy the
    error envelope applies, without building a whole envelope. Delegates to the
    shared classifier so single-item and batch error shaping never diverge.
    """
    return _classify(exc)


def _recovery_action(error_code: str, retryable: bool, explicit: str | None) -> str:
    """Derive the hint from ``retryable`` so the two can never contradict.

    ``retry_backoff`` iff retryable; otherwise the raiser's hint, else a per-code default.
    """
    if retryable:
        return "retry_backoff"
    if explicit and explicit != "retry_backoff":
        return explicit
    if error_code in {"invalid_input", "not_found", "ambiguous_query"}:
        return "reformulate_input"
    return "switch_tool"


def _new_meta(tool_name: str) -> dict[str, Any]:
    """Seed a ``_meta`` block with the trace essentials + the universal invariants.

    ``data_versions`` and ``unsafe_for_clinical_use`` are both never-stripped
    invariants (see :func:`_shape_meta`); the latter is the fleet-standard
    per-call research-use disclaimer.
    """
    return {
        "tool": tool_name,
        "request_id": _request_id(),
        "elapsed_ms": 0,
        "data_versions": _runtime_data_versions(),
        "unsafe_for_clinical_use": True,
    }


def _error_envelope(exc: BaseException, context: McpErrorContext) -> dict[str, Any]:
    error_code, message = _classify(exc)

    # Pull retryable / recovery_action / extra straight off a MetaDomeError; fall
    # back to per-code defaults for non-typed (or McpToolError) failures.
    retryable = bool(getattr(exc, "retryable", error_code in _RETRYABLE))
    recovery_action = _recovery_action(error_code, retryable, getattr(exc, "recovery_action", None))
    extra: dict[str, Any] = dict(getattr(exc, "extra", {}) or {})

    envelope: dict[str, Any] = {
        "success": False,
        "error_code": error_code,
        # Defensive backstop: no forbidden code points reach the caller, whatever
        # path built the message (rate-limit/upstream generics, ambiguous-query, etc.).
        "message": sanitize_message(message),
        "retryable": retryable,
        "recovery_action": recovery_action,
        "_meta": _new_meta(context.tool_name),
    }

    # Surface curated structured hints (field/hint/allowed_values/candidates).
    for key in _EXTRA_FIELDS:
        if key in extra and extra[key] is not None:
            envelope[key] = extra[key]

    if isinstance(exc, AmbiguousQueryError) and exc.candidates:
        envelope["candidates"] = exc.candidates
        steps = [
            cmd("get_tolerance_landscape", transcript_id=c["transcript_id"])
            for c in exc.candidates[:3]
            if isinstance(c, dict) and c.get("transcript_id")
        ]
        envelope["_meta"]["next_commands"] = steps or [cmd("get_server_capabilities")]
        return envelope

    if isinstance(extra.get("next_commands"), list) and extra["next_commands"]:
        envelope["_meta"]["next_commands"] = extra["next_commands"]
    elif context.fallback is not None:
        envelope["_meta"]["next_commands"] = [context.fallback]
    else:
        envelope["_meta"]["next_commands"] = default_error_next_commands(
            context.tool_name, error_code, context.arguments
        )
    return envelope


def build_arg_error_envelope(
    *,
    tool_name: str,
    loc: str,
    error_type: str,
    valid_params: list[str],
    signature: str,
    suggestion: str | None,
    constraints: tuple[list[str], str] | None = None,
) -> dict[str, Any]:
    """Standard invalid-input envelope for an argument-binding failure.

    When ``constraints`` is supplied the failure is an invalid *value* on a known
    argument, so ``allowed_values`` carries the valid range/enum (not the list of
    argument *names*) and the message states the constraint.
    """
    # ``loc`` is a caller-controlled argument NAME (an unknown/misspelled arg on the
    # ``unexpected_keyword_argument`` path). Code-point-strip it before echoing it
    # into either the message or the ``field`` value so it cannot smuggle
    # control/zero-width/bidi/NUL characters into the frame.
    loc = sanitize_message(loc)
    if constraints is not None:
        allowed, human = constraints
        message = f"Invalid value for argument `{loc}` of {tool_name}: {human}."
        meta = _new_meta(tool_name)
        meta["next_commands"] = [cmd("get_server_capabilities")]
        return {
            "success": False,
            "error_code": "invalid_input",
            "message": sanitize_message(message),
            "retryable": False,
            "recovery_action": "reformulate_input",
            "field": loc,
            "allowed_values": allowed,
            "hint": signature,
            "_meta": meta,
        }
    if error_type in ("missing", "missing_argument"):
        head = f"Missing required argument `{loc}` for {tool_name}."
    elif error_type == "unexpected_keyword_argument":
        head = f"Unknown argument `{loc}` for {tool_name}."
    else:
        head = f"Invalid value for argument `{loc}` of {tool_name}."
    dym = f" Did you mean `{suggestion}`?" if suggestion else ""
    message = f"{head}{dym} Valid argument names are listed in allowed_values."
    meta = _new_meta(tool_name)
    meta["next_commands"] = [cmd("get_server_capabilities")]
    return {
        "success": False,
        "error_code": "invalid_input",
        "message": sanitize_message(message),
        "retryable": False,
        "recovery_action": "reformulate_input",
        "field": loc,
        "allowed_values": valid_params,
        "hint": signature,
        "_meta": meta,
    }


def _stamp_capabilities_version(meta: dict[str, Any]) -> None:
    """Add the cached capabilities_version to a ``_meta`` block when available."""
    version = _capabilities_version()
    if version:
        meta["capabilities_version"] = version


#: ``_meta`` keys kept at ``minimal``: the trace essentials, the invariants, and the
#: fields the Response-Envelope Standard requires on every result (v1 §4, v1.2).
_MINIMAL_META_KEYS = (
    "tool",
    "request_id",
    "elapsed_ms",
    "data_versions",
    "unsafe_for_clinical_use",
    "source",
    "data_version",
    "retrieved_at",
    "pagination",
)


def _shape_meta(meta: dict[str, Any], response_mode: str) -> dict[str, Any]:
    """Tier ``_meta`` verbosity by ``response_mode`` to control the per-call token tax.

    - ``minimal``: the trace essentials only (``_MINIMAL_META_KEYS``). The caller
      explicitly opted out of guidance, so ``next_commands`` / ``capabilities_version``
      are dropped; ``data_versions``, ``unsafe_for_clinical_use``, ``elapsed_ms`` and
      the provenance fields are never dropped at any response_mode.
    - ``compact`` (default) and richer: the complete ``_meta``.

    The universal ``next_commands`` invariant therefore holds for ``compact`` and
    richer (every default response still chains); ``minimal`` is the documented opt-out.
    """
    if response_mode == "minimal":
        return {k: meta[k] for k in _MINIMAL_META_KEYS if k in meta}
    return meta


def _shaped_forward_offset(payload: dict[str, Any]) -> int | None:
    """Return a safe forward offset after response-budget list trimming."""
    pagination = payload.get("pagination")
    if isinstance(pagination, dict) and pagination.get("truncated"):
        next_offset = pagination.get("next_offset")
        if isinstance(next_offset, int):
            return next_offset

    offsets: list[int] = []
    meta_domains = payload.get("meta_domains")
    if not isinstance(meta_domains, dict):
        return None
    for meta_domain in meta_domains.values():
        if not isinstance(meta_domain, dict):
            continue
        nested_pagination = meta_domain.get("pagination")
        if not isinstance(nested_pagination, dict):
            continue
        for page_block in nested_pagination.values():
            if not isinstance(page_block, dict) or not page_block.get("truncated"):
                continue
            next_offset = page_block.get("next_offset")
            if isinstance(next_offset, int):
                offsets.append(next_offset)
    return min(offsets) if offsets else None


def _sync_shaped_page_command(
    meta: dict[str, Any], payload: dict[str, Any], tool_name: str, arguments: dict[str, Any]
) -> None:
    """Advance a forward-page call no later than the first shaped-list omission."""
    next_offset = _shaped_forward_offset(payload)
    if next_offset is None:
        return
    page_arguments = {key: value for key, value in arguments.items() if value is not None}
    page_arguments["offset"] = next_offset
    commands = meta.get("next_commands")
    if not isinstance(commands, list):
        meta["next_commands"] = [cmd(tool_name, **page_arguments)]
        return
    for command in commands:
        if not isinstance(command, dict) or command.get("tool") != tool_name:
            continue
        command_arguments = command.get("arguments")
        if isinstance(command_arguments, dict) and "offset" in command_arguments:
            command["arguments"] = {**command_arguments, **page_arguments}
            return
    commands.append(cmd(tool_name, **page_arguments))


async def run_mcp_tool(
    tool_name: str,
    call: Callable[[], Awaitable[dict[str, Any]]],
    *,
    context: McpErrorContext | None = None,
) -> ToolReturn:
    """Execute a tool body, returning the success dict or an ``is_error`` ToolResult.

    On success the raw dict is returned (FastMCP injects it as ``structuredContent``).
    On failure the structured envelope is wrapped in ``ToolResult(..., is_error=True)``
    so the MCP ``isError`` flag is set -- a plain error dict would be ``isError=false``
    and read by the client as a successful call (Response-Envelope Standard v1).
    """
    ctx = context or McpErrorContext(tool_name=tool_name)
    provenance.begin()
    start = time.perf_counter()
    try:
        result = await call()
        elapsed = int((time.perf_counter() - start) * 1000)
        if isinstance(result, dict):
            existing_meta: dict[str, Any] = result.get("_meta") or {}
            success = bool(result.setdefault("success", True))
            # Enforce the hard response-size cap on the DATA (never _meta): guard
            # everything except _meta so the trace/provenance block survives a
            # truncation intact, then re-attach the shaped _meta.
            result.pop("_meta", None)
            result = char_budget_guard(result, max_chars=MAX_RESPONSE_CHARS)
            _sync_shaped_page_command(existing_meta, result, tool_name, ctx.arguments)
            meta = {
                **existing_meta,
                "tool": tool_name,
                "request_id": _request_id(),
                "data_versions": _runtime_data_versions(),
                "unsafe_for_clinical_use": True,
                "elapsed_ms": elapsed,
                **(provenance.meta(tool_name) if success else {}),
            }
            if (canonical_pg := canonical_meta_pagination(result)) is not None:
                meta["pagination"] = canonical_pg
            _stamp_capabilities_version(meta)
            result["_meta"] = _shape_meta(meta, ctx.response_mode)
            metrics.record(tool_name, elapsed, ok=success)
            nest_payload(tool_name, result)
        return result
    except Exception as exc:  # broad catch is the error-boundary contract
        elapsed = int((time.perf_counter() - start) * 1000)
        envelope = _error_envelope(exc, ctx)
        envelope["_meta"]["elapsed_ms"] = elapsed
        _stamp_capabilities_version(envelope["_meta"])
        envelope["_meta"] = _shape_meta(envelope["_meta"], ctx.response_mode)
        metrics.record(tool_name, elapsed, ok=False)
        logger.warning(
            "mcp_tool_error tool=%s code=%s exc=%s",
            tool_name,
            envelope["error_code"],
            exc.__class__.__name__,
        )
        return ToolResult(structured_content=envelope, is_error=True)
