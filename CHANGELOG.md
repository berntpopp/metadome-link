# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.4] - 2026-12-28

### Changed

- Migrate `docker/docker-compose.npm.yml` to GeneFoundry Deploy Contract Standard v1: literal
  project name `metadome-link` (C2), fleet-wide `${GF_IMAGE:-${METADOME_LINK_IMAGE}}` image
  reference (C3), explicit production volume name `metadome-link-npm_metadome-data` (C5), and
  removal of the unused single-service internal network (C6).

## [1.0.3] - 2026-12-23

### Fixed

- Reading, copying, validating and storing a cached landscape no longer runs on the event loop.
  For a titin-sized transcript (35,000 residues) it stalled every other request for more than a
  second on each call.
- Response-budget truncation no longer re-serialises the whole payload for every eight rows it
  drops. A full 1,000-row page took about 0.4 s of CPU; the truncated result is unchanged.
- The Unicode check on MetaDome JSON no longer scans well-formed text character by character.
- An undecodable MetaDome response body is reported as `upstream_unavailable` instead of
  `internal`.

### Changed

- Updated locked dependencies and the CodeQL action.

## [1.0.2] - 2026-12-03

### Added

- Mirrored top-level `pagination` into canonical `_meta.pagination` (`total_count`, `has_more`,
  `next_cursor`) on paged tool responses (Response-Envelope Standard v1 §5), including minimal
  mode and output schema definitions.

### Fixed

- Hardened `ResultCache` for concurrent access with `threading.RLock`, explicit SQLite
  `BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK` transactions (`isolation_level=None`,
  `busy_timeout=5000`), and deep-copied LRU returns.

### Changed

- Removed unused runtime dependencies (`orjson`, `async-lru`) from `pyproject.toml` and
  `uv.lock`.
- Updated `docker/Dockerfile` `python:3.14-slim` base image digest.
- Updated vendored conformance checks for RFC 3339 UTC-Z provenance timestamps and Origin
  validation (§2.5), and streamlined CI workflows (`make lint-all`, pinned `setup-uv`, security
  job timeouts, removed redundant `docker.yml`).

## [1.0.1] - 2026-11-26

### Fixed

- Caller-visible messages and `_meta.next_commands` no longer carry the caller's unvalidated input (GTS-CORE-TXT-04): the invalid-`transcript_id` error and the `resolve_transcript` not-found error use fixed text naming the parameter and the expected form, and a failed `resolve_transcript` no longer suggests re-running itself with the raw query (the recovery step is `get_server_capabilities`); the not-found build/poll steps carry a `transcript_id` only after it passed the versioned ENST validation.

## [1.0.0] - 2026-11-26

### Changed (BREAKING)

- Two tools are renamed to canonical verbs of the Tool-Naming Standard v1.1 (#136). The old
  names are removed with no aliases; the arguments and output are unchanged.

  **Migration:** call the new names.

  | Old name | New name |
  |---|---|
  | `request_tolerance_landscape` | `submit_tolerance_landscape` |
  | `summarize_intolerant_regions` | `find_intolerant_regions` |

  Every sibling description, `_meta.next_commands`, the server instructions and
  `get_server_capabilities` workflows now name the new tools. The per-tool verb exemption in the
  naming guard is removed; every domain tool now passes the verb canon.

## [0.7.1] - 2026-11-26

### Fixed

- `resolve_transcript` no longer answers an Ensembl gene id (`ENSG00000141510`), an HGNC id (`HGNC:11998`) or an NCBI Gene id (`NCBIGene:7157`) with `not_found`. MetaDome is keyed by gene symbol, so the gene was never looked up and the answer read as "this gene has no transcripts". The tool now returns `invalid_input` with `field`, `allowed_values` and the converter (`hgnc_resolve_symbol` or `hgnc_resolve_gene_by_xref`) in `_meta.next_commands` (Response-Envelope Standard v1 §2b), and does not call MetaDome.

## [0.7.0] - 2026-11-26

### Changed

- **Breaking:** every data tool's payload now sits under the Response-Envelope v1 §1 primary key. Each MetaDome data tool describes one transcript or position, so each returns a single `result` object. The list metadata block `pagination` (`total`, `returned`, `limit`, `offset`, `truncated`, `next_offset`), `recommended_citation`, `data_currency_caveat` and `dropped_summary` stay at the envelope top level beside `result`. `get_server_capabilities` and `get_diagnostics` are unchanged. Old key to new key:

  | Tool | Old | New |
  |---|---|---|
  | `resolve_transcript` | `resolved_from`, `gene_name`, `canonical_transcript_id`, `analyzable`, `transcripts`, `transcript_id`, `note` | `result.<field>` |
  | `request_tolerance_landscape` | `job_id`, `transcript_id`, `status`, `poll_after_s`, `eta_hint`, `cold_build_warning` | `result.<field>` |
  | `get_tolerance_landscape` | `transcript_id`, `gene_name`, `protein_ac`, `refseq_ids`, `domains`, `positional_annotation`, `status`, `poll_after_s`, `cold_build_warning` | `result.<field>` |
  | `get_position_tolerance` | `transcript_id`, `protein_pos`, `sw_dn_ds`, `domains`, `variant_evidence` and the other position fields | `result.<field>` |
  | `get_variant_counts` | `transcript_id`, `source`, `positions` | `result.<field>` |
  | `compare_positions` | `transcript_id`, `comparison` | `result.<field>` |
  | `get_protein_domains` | `transcript_id`, `gene_name`, `domains` | `result.<field>` |
  | `get_meta_domain` | `transcript_id`, `protein_position`, `requested_domains`, `meta_domains` | `result.<field>` |
  | `summarize_intolerant_regions` | `transcript_id`, `gene_name`, `threshold`, `min_run`, `top_n`, `regions` | `result.<field>` |

- The closed output schemas in `mcp/schemas.py` describe the nested shape.
- Conformance: the vendored envelope schema now applies in full; the strict-xfail exclusion of the `result`/`results` rule is removed.

## [0.6.0] - 2026-11-26

### Added

- Response-Envelope v1.2 provenance (#130): every successful data result carries `_meta.source` (`metadome`), `_meta.data_version` (the MetaDome data release of the served genome build) and `_meta.retrieved_at` (RFC 3339 UTC, `Z`), at every `response_mode`. `retrieved_at` is the time of the upstream fetch: a landscape served from the result cache and a transcript list served from the in-memory cache keep the time they were first fetched, and a result from several fetches reports the oldest. `_meta.data_versions` (the component map) stays. `get_server_capabilities` and `get_diagnostics` are outside the rule.
- Conformance: the envelope JSON Schema (genefoundry-envelope v1.2.0, sha256-pinned) is vendored and every data tool is validated against it in-process; `tests/conformance/behaviour.py` is re-vendored with the provenance check.

### Changed

- `_meta.elapsed_ms` is now present at every `response_mode` and on every error envelope (v1 §4 requires it); `minimal` and `compact` used to drop it.

### Known gaps

- The payload is still returned flat beside `success`; the schema's `result`/`results` primary key (v1 §1) is not met and is tracked by a strict-xfail test.

## [0.5.2] - 2026-11-19

- `resolve_transcript` lead names its purpose: the MetaDome transcript (GRCh37 or GRCh38 build) to use for the missense tolerance landscape.

## [0.5.1] - 2026-11-19

- Tool descriptions lead with what each tool returns (D1, Tool-Schema Documentation v1.1).

## [0.5.0] - 2026-11-18

### Changed

- Every tool now has a model-facing description (what it returns, when to use it, the tool before/after it) in place of a bare `Signature: …`, and every argument a format/unit phrase in place of placeholders (`ENST.`, `Pos.`, `Mode.`). `get_tolerance_landscape` states the `request_tolerance_landscape` prerequisite, that `processing` + `poll_after_s` is not an error and what `not_found` means; `get_variant_counts` / `get_meta_domain` state that Pfam homolog aggregates span other genes (#123).
- A new test fails on a signature-only or one-word description.

### Removed

- **`outputSchema` is no longer advertised** (`output_schema=None` on all 11 tools; Tool-Surface Budget v1 rule 3 — the model never reads it). The closed schemas in `mcp/schemas.py` stay the CI contract: `tests/unit/test_output_schemas.py` now validates every real output against them unconditionally. `structuredContent` is unchanged. Tool surface **9,997 → 2,770 tokens** (largest tool 1,199 → 417).

## [0.4.0] - 2026-11-18

### Changed

- Upgrade FastMCP 3.4 → 4.2.2 and MCP SDK 1.x → 2.x; supports the 2026-07-28 sessionless protocol era alongside the legacy handshake (new test drives `server/discover` → `tools/list` → `tools/call` over the modern era).
- Not-found guard Layer 3 ported to the SDK 2 `get_request_handler`/`add_request_handler` API; the resource/prompt backstop raises `MCPError(INVALID_PARAMS)` so callers keep `-32602`.
- FastMCP 4 now emits a tool `title`; titles drop the leading "Get" and two schema alternations were factored (same key sets) to keep the advertised surface under the 10,000-token B2 budget.

### Security

- SDK 2 echoes an unknown JSON-RPC method verbatim in the METHOD_NOT_FOUND error `data`; a low-level middleware now re-raises a fixed `-32601` without `data` (both eras). The log scrub gains the SDK 2 `mcp.server.runner` logger and its `dropped …` / `no handler for notification` markers.

## [0.3.18] - 2026-11-13

### Changed

- Release built with genefoundry-router v0.10.17 reusable workflows (recovery/attestation fixes).
- CI: re-pin the reusable container CI/release workflows to genefoundry-router v0.10.17 (`2cd86e3`), picking up the release recovery-path platform fix (v0.10.14), `validate-config` applying the evidence assembler's data predicate (v0.10.16), and recovery attestation verification, the GHCR tag race and partial-rerun evidence lookup fixes (v0.10.17).

## [0.3.17] - 2026-11-13

### Fixed

- `get_server_capabilities` no longer advertises `response_mode`. It never shaped the capabilities payload (only `detail` does), so an agent asking for `minimal` got the same body: the schema promised behaviour that did not exist. It now takes only `detail`, matching `get_diagnostics` (0.3.14) and the fleet's other discovery tools (router#158). A caller that still sends `response_mode` gets a structured `invalid_input` with `field: "response_mode"` and `allowed_values: ["detail"]`.
- README and `docs/usage.md` no longer claim that all tools accept `response_mode`. The data tools do; the two discovery tools do not.
- The capabilities payload now names the tools that accept `response_mode` in a new `response_mode_tools` list. Before, it advertised `response_modes` globally, which implied every tool accepted them; a live agent run flagged this as its top friction point.
- New guard: every tool whose live schema offers `response_mode` must pass it to the payload shaper, and `response_mode_tools` must equal that live set, or the test suite fails.

## [0.3.16] - 2026-11-12

### Fixed

- `get_tolerance_landscape` on a transcript id MetaDome does not know (`ENST00000000000.1`) polled for the full 20 s soft deadline and returned `success:true`, `status:"processing"` with an "up to ~1 hour" hint. Upstream `PENDING` means no job, result or error exists (a submitted build reports `SENT`), so a `PENDING` seen twice is now `not_found` (non-retryable, `field: transcript_id`, a `resolve_transcript` hint, request-then-poll next commands), in about 2 s. The build `FAILURE` MetaDome records for an unknown id ("Expected results but found none for transcription_id") is now `not_found` as well, on both `request_tolerance_landscape` and the read tools, and its next commands no longer loop back into a re-request. Builds in flight (`SENT`/`STARTED`) still return `processing`.
- `CITATION.cff` `date-released` was left at 2026-10-20 by the last releases; it now matches this release.

## [0.3.15] - 2026-11-12

### Fixed

- `get_tolerance_landscape` / `get_position_tolerance` failed with `upstream_unavailable` (`field: domains[1]`) for transcripts with a repeated Pfam domain (AVIL `ENST00000549994.2`, `ENST00000257861.7`): MetaDome sends `meta_domain_alignment_depth` only on the first entry of a repeated Pfam id. The field is now optional in the validator and the advertised output schema; every other domain field stays required and checked.
- Error envelopes can no longer say `retryable: false` with `recovery_action: retry_backoff`: the recovery action is derived from `retryable` (`retry_backoff` if and only if retryable), for every error code. Upstream schema mismatches now report `switch_tool`.
## [0.3.14] - 2026-11-12

### Fixed

- `get_diagnostics` no longer advertises `response_mode`: it was accepted but never used, so the schema promised behaviour that did not exist. It is now zero-argument like the rest of the fleet (router#158).

## [0.3.13] - 2026-11-11

### Security

- Fleet dependency sweep: authlib 1.9.5 (critical + high), joserfc 1.8.0, dnspython 2.9.2, fastmcp/fastmcp-slim 3.4.11, opentelemetry-api 1.45.2, filelock 4.2.10, virtualenv 21.15.6 (Dependabot alerts #21-#59).

### Changed

- GitHub Actions SHA bumps; router reusable workflows re-pinned to v0.10.10 (fresh release-control ledger).

## [0.3.12] - 2026-10-20

### Security

- certifi 2026.10.19: drops emSign root CAs whose intermediate CA keys were compromised (critical).

### Changed

- Dependabot no longer proposes `mcp` major updates (fastmcp caps `mcp<2.0`).
- Unify on Python 3.14 (`requires-python`, ruff target, CI single-version matrix, router reusable workflows v0.10.5); cancel superseded PR runs; Dependabot no longer proposes Python minor jumps.

## [0.3.11] - 2026-10-20

### Security

- Upgrade `mcp` to 1.30.0 (resolves the open Dependabot alert; `mcp[cli]` floor raised to `>=1.30.0`).

### Changed

- Dependency sweep: bump the Python dependency group (ast-serialize, async-lru, fastapi, librt, mypy, orjson, pre-commit, pydantic, pydantic-core, pydantic-settings, ruff, typer, typing-inspection).
- CI: bump `astral-sh/setup-uv` to v10.3.0, `actions/upload-artifact` to v7.0.2, `github/codeql-action` to v4.38.3; repin the genefoundry-router reusable workflows to v0.10.4.

## [0.3.10] - 2026-10-03

- Update FastAPI and pytest-mock to the current dependency releases.

## [0.3.9] - 2026-10-03

### Security

- Refresh targeted dependency security updates, including PyJWT, and pin reusable container workflows to the verified router v0.9.3 source.

### Changed

- Refresh the digest-pinned Python 3.14 slim base image and update pinned GitHub Actions.

## [0.3.8] - 2026-09-18

### Changed

- Consolidated Dependabot dependency updates (pydantic, orjson, typer, ruff, mypy).
- Pinned reusable workflows to genefoundry-router v0.9.1 and updated action pins (setup-uv, codeql-action).
- Added grouping configuration in `.github/dependabot.yml`.

## [0.3.7] - 2026-09-02

### Changed

- Deploy: declare the image's numeric uid:gid in docker/docker-compose.npm.yml so the fleet
  controller can deploy the service; a guard test keeps `user` out of the release Compose files.

## [0.3.6] - 2026-08-31

### Changed

- Migrated the live client to MetaDome 2.0 at `www.metadome.app`, including the
  required `GRCh38.p14` namespace on every operation and MANE Select canonical
  transcript handling.
- Pinned and surfaced the exact MetaDome 2.0 component identity (GENCODE v45,
  UniProt 2025_01, Pfam 37.4, gnomAD v4.1, ClinVar 2025-10-06) and Zenodo DOI
  `10.5281/zenodo.19376150`, with the CC BY 4.0 data license.
- Updated API fixtures, examples, cache identity, deployment settings, and
  provenance documentation for the v2 contract.

## [0.3.5] - 2026-08-31

- Updated fleet dependencies and immutable CI action pins, including the trusted
  router container workflows.

## [0.3.4] - 2026-08-10

Maintenance release for the consolidated Dependabot refresh. No application
behaviour changed.

### Changed

- Refreshed the locked Python dependency set, including the coordinated
  `cryptography` 50.0.0 update, and raised exercised dependency floors for
  uvicorn, Typer, FastMCP, and Ruff to match the resolved environment.
- Re-pinned the reusable container CI and release workflows to the released
  GeneFoundry router v0.7.6 standard at
  `84c6ac1fc0eb26f7dfa093cc6394eee3c44d4222`.

## [0.3.3] - 2026-07-30

### Changed

- **Migrated the container to CPython 3.14** (`python:3.12-slim` →
  `python:3.14-slim`, Debian 13.6, CPython 3.12.13 → 3.14.6) in **both** build
  stages. Superseded the bare Dependabot base bump (#28): shipping a 3.14
  interpreter while every quality gate still ran on 3.12 would have deployed an
  interpreter CI had never executed. The base image, the CI matrix and the
  type-checker target move together here.
- **CI now runs a Python matrix (`3.12`, `3.14`)** instead of a single 3.12 job.
  3.12 is the `requires-python` floor; 3.14 is what the container actually ships.
  Testing both ends means a future base-image bump inside the supported range can
  never ship an untested interpreter. The coverage gate runs once, on 3.14.
- **Unpinned mypy's `python_version`.** It was fixed at `3.12`, so it would have
  kept modelling 3.12 semantics no matter which interpreter ran it — blind to
  stdlib symbols removed in 3.13/3.14. Unpinned, each matrix job type-checks its
  own interpreter, so the shipped 3.14 runtime is now statically checked as 3.14.
- Added the `Programming Language :: Python :: 3.14` classifier.

### Notes

- `requires-python` deliberately stays `>=3.12` and ruff's `target-version`
  deliberately stays `py312`. Both track the supported *floor*, not the shipped
  interpreter: `>=3.12` is satisfied by the 3.14 container, and a `py314` ruff
  target would let the `UP` rules rewrite code into syntax the declared floor
  cannot run. Raising the floor would also contradict the `Python 3.12+` badge
  that README Standard v1 pins by exact string in the vendored
  `scripts/check_readme.py`.
- `container-release.json` needs no change: `data.mode` is `"none"` and
  `data.image_allowlist` is empty, so this image declares no interpreter-versioned
  content paths for the router's OCI content inspector to check.

## [0.3.2] - 2026-07-30

### Added

- **Dependabot coverage.** This repository previously had no
  `.github/dependabot.yml`, so Dependabot only ever ran *security* updates here —
  no version update had ever been raised against it. Added the fleet-standard
  four-ecosystem config (`uv` @ `/`, `github-actions` @ `/`, `docker` @ `/docker`,
  `docker-compose` @ `/docker`; weekly Monday, Europe/Berlin, staggered).

### Changed

- Swept the accumulated dependency drift (`uv lock --upgrade`, 32 packages), most
  notably `fastapi` 0.138.0 → 0.141.1, `fastmcp` 3.4.4 → 3.4.5, `mcp` 1.28.1 →
  1.29.0, `uvicorn` 0.49.0 → 0.52.0, `mypy` 2.1.0 → 2.3.0 and `ruff` 0.15.18 →
  0.16.0. `pyproject` floors stay permissive (wide floor + major upper cap).
- Pinned the ruff rule set with `select` instead of `extend-select`. ruff 0.16
  grows the implicit default rule set from 59 to 413 rules; the configured list is
  already a superset of the pre-0.16 default, so the effective lint policy is
  unchanged.
- Refreshed the SHA-pinned GitHub Actions: `actions/checkout` → v7.0.1 (five call
  sites, three of which were still on the v6 line), `actions/setup-python` →
  v7.0.0, `astral-sh/setup-uv` → v9.0.0.
- Repinned `github/codeql-action` from the moving-`v4` tag-object SHA — untrackable
  by Dependabot and silently frozen — to the commit SHA for v4.37.4.
- Refreshed the `python:3.12-slim` base-image digest (Debian 13.5 → 13.6, CPython
  3.12.13 unchanged), staying within the 3.12 line.

## [0.3.1] - 2026-07-16

### Fixed

- Do not expose raw, unscoped ClinVar annotations from position-tolerance responses;
  variant evidence remains provenance-scoped and null homolog mappings are unavailable
  rather than misleading zero-count aggregates.
- Make the vendored README-standard checker resolve the repository name from `origin`,
  so isolated Git worktrees validate their checked-in badge correctly.

## [0.3.0] - 2026-07-16

### Changed

- Re-vendored the behaviour conformance gate from genefoundry-router `56db958`
  (`docs/conformance/behaviour.py` blob `c69801687`) so live MCP contract checks
  treat not-found example probes as inconclusive and keep empty auxiliary objects from hiding counted rows.
- **BREAKING (variant-evidence provenance):** position, comparison, variant-count, and
  intolerant-region outputs no longer expose cross-gene Pfam meta-domain aggregates as
  per-residue `counts.gnomad` / `counts.clinvar`. They now return `variant_evidence`,
  which separates historical per-residue ClinVar annotations from
  `meta_domain_homolog_aggregate` (explicitly marked as cross-gene aligned-domain
  evidence). MetaDome has no true per-residue gnomAD count, which is now
  `available:false` rather than a misleading zero. Region aggregates are explicitly
  non-unique sums of aligned-homolog aggregates.
- **BREAKING (pagination):** response-budget shaping now reconciles `returned`,
  `truncated`, and `next_offset` to the rows actually delivered. A forward page starts
  no later than the first omitted row, including for nested meta-domain variant lists,
  so it cannot silently skip shaped-out data.

### Fixed

- Residue-level ClinVar annotation counts now agree with the listed ClinVar variants;
  separately reported Pfam homolog aggregates are no longer contradictory headline counts.

## [0.2.0] - 2026-07-15

MCP contract-hardening sweep — GeneFoundry fleet standards
(genefoundry-router#73 Tool-Surface Budget, #75 Tool-Schema Documentation, #76
Response-Envelope). Verified against a locally-running server with the vendored
behaviour gate (`tests/conformance/behaviour.py`, byte-identical to router
`791363c`): NON-CONFORMANT (19 fail, 2 UNGATED) → CONFORMANT (0 fail, 0 UNGATED).

### Changed

- **BREAKING (error taxonomy): the `error_code` enum is closed to the fleet's six
  values** — `invalid_input`, `not_found`, `ambiguous_query`, `upstream_unavailable`,
  `rate_limited`, `internal`. The two off-enum codes are mapped at the single
  classification chokepoint: `data_unavailable` → `upstream_unavailable` and
  `internal_error` → `internal`. Discovery (`get_server_capabilities`, the
  `metadome://` reference notes) is updated to advertise the same six.
- **Error envelopes now carry MCP `isError: true`.** A tool error is returned as
  `ToolResult(structured_content=<envelope>, is_error=True)` at both chokepoints —
  the `run_mcp_tool` error boundary and the argument-validation middleware — so a
  client that branches on `isError` sees the failure instead of a silent success.
  The structured envelope (`success:false`, `error_code`, `message`, …) is unchanged.
- **`response_mode="minimal"` no longer empties a result.** It kept only
  `transcript_id`/`gene_name`, so it silently deleted `get_meta_domain`'s
  `meta_domains` collection, `get_position_tolerance`'s scalar results
  (`protein_pos`/`ref_aa`/`sw_dn_ds`), `request_tolerance_landscape`'s poll handle
  (`job_id`/`status`/`poll_after_s`), and every response's mandatory
  `recommended_citation` — all at `success:true` and therefore unusable. `minimal`
  now keeps the mandatory envelope + identifiers and **every essential result**
  (scalars, collections, and `recommended_citation`), dropping only verbose/redundant
  prose (`data_currency_caveat`, already carried in every `_meta`) and null/empty
  values (Response-Envelope v1: a verbosity mode narrows a payload, it must never
  empty a result). Surfaced by the behaviour gate once `get_meta_domain` became
  probeable.

### Removed

- **`outputSchema` is no longer advertised on any tool** (`output_schema=None` on all
  11 tools; `FastMCP(dereference_schemas=False)`). It is an optional field the model
  never reads and was 38% of the surface. Total tool surface drops **6,585 → 4,016
  tokens**; `structuredContent` is unaffected (every tool returns a dict envelope).

### Fixed

- **Schema documentation reaches 100%.** The required `position` argument
  (`get_position_tolerance`, `get_meta_domain`) now carries an `examples` value, so
  the behaviour gate can construct a valid call (was UNGATED / S2). `position_start`
  and `position_stop` on `get_tolerance_landscape` now surface their `description` at
  the property level (the `Field` wraps `int | None` instead of nesting under
  `anyOf`). doc% 95 → 100.

## [0.1.9] - 2026-07-14

### Changed

- **The NPM deployment pulls the released image instead of building from source.**
  `docker/docker-compose.npm.yml` carried `build:`, so a deploy rebuilt the image on the
  server even though CI had already published an attested, digest-addressable image to
  GHCR. It now requires `METADOME_LINK_IMAGE` pinned to a digest and fails closed when it
  is unset. Nothing else in the overlay changed: `container_name`, the Compose project
  name, the healthcheck, networks and volumes are all preserved, so the deployed topology
  and the persisted SQLite result cache are untouched.

## [0.1.8] - 2026-07-13

### Build

- Re-pin the central container CI and release callers to the fixed GeneFoundry
  release standard (`58d011d`), which corrects seven latent defects in the
  reusable workflows. No runtime or MCP surface changes. Research use only; not
  for clinical decision support.

## [0.1.7] - 2026-07-13

### Build

- Adopt the GeneFoundry container-release standard: add SHA-pinned central
  container CI/release callers, typed `container-release.json`, digest-only
  production Compose, complete OCI image labels, normalized Docker context
  exclusions, and the standard `/data` runtime-cache mount. Research use only;
  not for clinical decision support.

## [0.1.6] - 2026-07-12

### Fixed

- Release the HTTP policy v1 remediation, including bounded retries, redirect
  handling, and upstream request safety controls. Research use only; not for
  clinical decision support.

## [0.1.5] - 2026-07-11

### Security

- Guard the FastMCP-core not-found reflection surface (Response-Envelope v1.1
  fast-follow). FastMCP core echoed the caller's own requested tool name /
  resource URI / prompt name (and any control/zero-width/bidi/NUL code points it
  carried) back to the caller and to logs before backend middleware ran. A new
  layered guard (`metadome_link/mcp/notfound_guard.py`) closes it with fixed,
  input-free constants: Layer 1 `on_call_tool` registry preflight (unknown tool
  -> fixed name-free `not_found` envelope, no `_meta.tool` echo), Layer 2
  `on_read_resource` boundary (fixed URI-free `ResourceError`), Layer 3 protocol
  backstop wrapping the raw CallTool/ReadResource/GetPrompt handlers (covers the
  unknown-prompt surface and the unknown-tool return path), and Layer 5 a
  validation-log scrub filter attached to the FastMCP/MCP-SDK source loggers,
  root, and FastMCP's own Rich handlers. Caller self-reflection surface; research
  use only.

## [0.1.4] - 2026-07-11

### Security

- Defense in depth: caller-visible error messages are sanitized of
  control/zero-width/bidi/NUL code points, the upstream MetaDome error body is no
  longer echoed, the arg-validation frame maps to fixed reasons and strips the
  argument name, and the batch-row error is sanitized. Research use only.

## [0.1.3] - 2026-07-11

### Security

- Re-enable FastMCP 3.4.4 strict Host/Origin (DNS-rebinding) protection with configurable
  `ALLOWED_HOSTS` / `ALLOWED_ORIGINS` allowlists (default loopback-only).

## [0.1.2] - 2026-07-03

### Fixed

- Single-source versioning: `metadome_link.__version__` now derives from the
  installed package metadata (`importlib.metadata.version`) instead of a
  hardcoded string, so the version lives only in `pyproject.toml`. The MCP
  `initialize` response now advertises the package version in
  `serverInfo.version` (via `FastMCP(version=__version__)`) rather than the
  FastMCP framework version. `/health` already reported the package version.

### Changed

- Fleet disclaimer standardization: the per-call research-use disclaimer
  (`_meta.unsafe_for_clinical_use = True`) is now emitted on every tool
  response -- success and error paths alike -- at every `response_mode`
  (`minimal | compact | standard | full`), instead of only in
  `get_server_capabilities`.

## [0.1.1] - 2026-06-29

### Security

- Adopt GeneFoundry Container & Deployment Hardening Standard v1: digest-pinned base
  image, hardened `prod` compose overlay (read-only rootfs, `cap_drop: ALL`,
  `no-new-privileges`, `init`, resource limits, expose-only), CORS no longer combines
  wildcard origins with credentials, and a CI container scan (Trivy) + SBOM workflow.

## [0.1.0] - 2026-06-20

### Added

- Initial release of `metadome-link`.
- **11 MCP tools** across 5 functional groups:
  - Discovery: `get_server_capabilities`, `get_diagnostics`
  - Transcripts: `resolve_transcript`
  - Landscape: `request_tolerance_landscape`, `get_tolerance_landscape`
  - Positions: `get_position_tolerance`, `get_variant_counts`, `compare_positions`
  - Domains: `get_protein_domains`, `get_meta_domain`
  - Analysis: `summarize_intolerant_regions`
- Explicit async request + poll model for MetaDome Celery-backed landscape builds.
  `status:"processing"` is a first-class success state carrying `poll_after_s` /
  `eta_hint`; no tool ever hard-blocks.
- On-disk SQLite result cache keyed `(transcript_id, metadome_data_version)`;
  in-memory TTL/LRU cache for transcript lists.
- Async httpx MetaDome client with token-bucket politeness limiter, jittered backoff,
  and typed exception mapping.
- Typed 7-code error taxonomy: `invalid_input`, `not_found`, `ambiguous_query`,
  `data_unavailable`, `rate_limited`, `upstream_unavailable`, `internal_error`.
- `response_mode` ∈ `minimal | compact | standard | full` (default `compact`);
  `_meta.next_commands` on every `compact`+ response.
- `_meta.data_versions` on every response (GRCh37 / Gencode v19 / gnomAD r2.0.2 /
  ClinVar 2018-06-03 / Pfam 30.0).
- `recommended_citation` (verbatim Wiel et al. 2019) on every record-derived payload.
- Unified transport: FastAPI `/health` + MCP `/mcp` on port 8000; stdio and HTTP-only
  transports also supported.
- `metadome://` resource family: `capabilities`, `tools`, `usage`, `reference`,
  `research-use`, `citation`.
- Output-schema invariant test (`tests/unit/test_output_schemas.py`) validating every
  tool's success and error output against its declared `output_schema` in all 4 modes.
- CI: GitHub Actions `ci.yml` (quality gate), `docker.yml` (build validation),
  `security.yml` (CodeQL + dependency review).
- Docker: multi-stage `python:3.12-slim` image, non-root, unified server on `:8000`,
  cache volume at `/app/data`, `docker-compose.yml` + `docker-compose.npm.yml` (production
  nginx-proxy-manager overlay).
- `metadome-link-cache` CLI: `status` / `clear` / `warm` subcommands.
- Full documentation: `README.md`, `CHANGELOG.md`, `docs/architecture.md`,
  `docs/deployment.md`, `docs/usage.md`, `docs/router-registration.md`.

[Unreleased]: https://github.com/berntpopp/metadome-link/compare/v0.1.4...HEAD
[0.1.4]: https://github.com/berntpopp/metadome-link/compare/v0.1.0...v0.1.4
[0.1.0]: https://github.com/berntpopp/metadome-link/releases/tag/v0.1.0
