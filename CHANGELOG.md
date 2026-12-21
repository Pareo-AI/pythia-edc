# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) (pre-1.0: minor
versions may include breaking changes).

## [Unreleased]

## [0.4.0] - 2026-12-21

### Changed (breaking)
- **No dependencies.** `pip install pythia-edc` now installs nothing else, and the
  extras `ask`, `mcp`, `trust`, `explain`, `synth`, `cli`, `all` and `dev` are gone
  (installing with an extra name only prints a pip warning). The package uses the
  standard library and the `openssl` command line. Replaced: `httpx` (HTTP on `urllib`,
  in a worker thread; no redirects are followed, size caps and TLS settings kept),
  `pydantic` (dataclasses with the same field names, aliases and JSON; bad input raises
  `pythia.models.ValidationError`, a `ValueError`), `anyio` (was unused), `mcp` (own
  JSON-RPC loop, same answers), `sentence-transformers` (embeddings over HTTP),
  `pyshacl` and `rdflib` (the two built-in shapes are checked directly), `cryptography`
  (Ed25519 through `openssl`), `jcs` (RFC 8785 in `pythia._jcs`), `rich` (demo only).
- Network failures and HTTP errors on the data-plane fetch now raise
  `pythia.errors.ConnectorError` (with `status_code`) instead of `httpx` exceptions.
  `EDCClient` raises it for unreachable connectors, timeouts and TLS failures too.
- `TLSConfig.httpx_kwargs()` is replaced by `TLSConfig.ssl_context()`.
- `ds.ask()` ranks through an OpenAI-compatible `/v1/embeddings` endpoint: set
  `PYTHIA_EMBED_BASE_URL` (or `PYTHIA_LLM_BASE_URL`), optionally `PYTHIA_EMBED_MODEL`.
  Without one it raises `pythia.errors.EmbeddingError`. `pythia.ask` no longer imports
  `sentence_transformers`; `_get_model` is gone.
- `validate_offer(..., shape_path=...)` is no longer supported (a custom SHACL shape needs
  a full SHACL engine); passing it raises `ValueError`. The built-in shapes are unchanged
  and are checked without an RDF engine, with the same failures and fields.
- Credential verification needs `openssl` (1.1.1+) on `PATH`. If it is missing or lacks
  Ed25519, the credential is refused (`VerificationUnavailable`), never accepted.
- MCP server: `create_server()` returns `pythia.mcp.Server` (with `handle_message`,
  `serve`, `run`) instead of an SDK `Server`. `serverInfo.version` is now the package
  version (the SDK sent an empty string). A missing `query` is a tool error
  (`isError`), not a JSON-RPC internal error. Unparseable input gets a `-32700`
  reply. Progress lines that the library prints go to stderr, so they cannot corrupt
  the protocol stream on stdout.
- Tests run with plain `pytest` (no plugins); the dev dependency group is removed.

### Fixed
- The default `LLMSynthesizer` (the `ds.ask()` answer) now honours
  `PYTHIA_LLM_MODEL`. It used a hardcoded model id, so only the explainer
  followed the variable.

## [0.3.0] - 2026-07-20

### Changed
- **Local LLM runtime is now LM Studio (OpenAI-compatible), not Ollama.** The
  synthesizer/explainer client is `pythia.llm.LMStudioClient`, targeting
  `http://localhost:1234/v1/chat/completions`. Override with `PYTHIA_LLM_BASE_URL`
  / `PYTHIA_LLM_MODEL`. The default model id is `google/gemma-4-e4b` (the id LM
  Studio serves at `/v1/models`). **Breaking:** `OllamaClient` is removed.
- Upgraded the locked dependency graph to clear known advisories reported by
  `pip-audit` (cryptography, mcp, starlette, torch, setuptools, pydantic-settings).

### Added
- **`pythia catalog`** CLI command — list assets across configured providers
  without negotiating (mirrors the MCP `browse_catalog` tool); supports
  `--provider`, `--management-url`, and `--json`.
- **Response-size cap** (memory-DoS guard): provider responses on both the
  data-plane fetch and the management/catalog plane are streamed and aborted past
  a limit. Configurable via `max_response_bytes` (`DataSpace`) or
  `PYTHIA_MAX_RESPONSE_BYTES`; default 100 MiB.
- Release automation: `publish.yml` (tag `v*` → PyPI via Trusted Publishing, with
  a tag-vs-version guard), `pip-audit` and coverage in CI, and Dependabot.

### Documentation
- README now documents the LM Studio prerequisite for the default synthesized
  answer, the `pythia catalog` command, and the response-size cap.

## [0.2.0] - 2026-05-29

- Initial public release: async Eclipse EDC client (full DSP state machine),
  natural-language `ds.ask()` with offline embedding ranking, MCP server, and the
  Verifiable-Credential + SHACL trust slice.
