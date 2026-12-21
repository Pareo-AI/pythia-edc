"""
Pythia MCP server - exposes DataSpace tools to Claude, GPT, and any MCP client.

A small JSON-RPC 2.0 loop over stdio (newline-delimited messages), written against the
MCP specification; no SDK. It serves ``initialize`` (with protocol version negotiation),
``ping``, ``tools/list`` and ``tools/call``, accepts the ``notifications/*`` messages, and
answers anything else with ``-32601 Method not found``.

Tools:
    ask_dataspace   Natural language query -> data
    browse_catalog  List available assets across providers

Usage:
    pythia-mcp  (via pyproject.toml [project.scripts])

Or as a library:
    from pythia.mcp import create_server
    server = create_server(management_url="...", api_key="...", providers=[...])
    server.run()
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from pythia import DataSpace, __version__
from pythia.config import ConnectorConfig, TLSConfig

# Newest first. A client asking for one of these gets it back, anything else gets the newest.
SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_INTERNAL_ERROR = -32603


def _tool(name: str, description: str, input_schema: dict) -> dict:
    return {"name": name, "description": description, "inputSchema": input_schema}


def _text(text: str, *, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class Server:
    """An MCP server. ``handle_message`` takes one decoded JSON-RPC message and returns
    the response dict, or ``None`` for a notification. ``serve`` and ``run`` drive it
    over stdio."""

    def __init__(
        self, tools: list[dict], call_tool: Callable[[str, dict], Awaitable[dict]]
    ) -> None:
        self.tools = tools
        self._call_tool = call_tool
        self._initialized = False

    # ── one message ────────────────────────────────────────────────────────────

    async def handle_message(self, message: object) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, _INVALID_REQUEST, "Invalid request")
        method = message.get("method")
        if not isinstance(method, str):
            # A response or a malformed message: a server that sends no requests ignores responses.
            if "id" in message and "result" not in message and "error" not in message:
                return _error(message["id"], _INVALID_REQUEST, "Invalid request")
            return None
        if "id" not in message:
            return None  # notification (initialized, cancelled, ...): no reply
        msg_id = message["id"]
        if not isinstance(msg_id, (str, int)) or isinstance(msg_id, bool):
            return _error(None, _INVALID_REQUEST, "Invalid request id")
        params = message.get("params")
        if params is not None and not isinstance(params, dict):
            return _error(msg_id, _INVALID_PARAMS, "Invalid request parameters")
        try:
            result = await self._dispatch(method, params or {})
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except RpcError as exc:
            return _error(msg_id, exc.code, exc.message, exc.data)
        except asyncio.CancelledError:
            raise
        except Exception:
            return _error(msg_id, _INTERNAL_ERROR, "Internal server error")

    async def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            return self._initialize(params)
        if method == "ping":
            return {}
        if not self._initialized:
            raise RpcError(
                _INVALID_PARAMS, "Received request before initialization was complete", ""
            )
        if method == "tools/list":
            return {"tools": self.tools}
        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(name, str) or not (arguments is None or isinstance(arguments, dict)):
                raise RpcError(_INVALID_PARAMS, "Invalid request parameters", "")
            return await self._call_tool(name, arguments or {})
        raise RpcError(_METHOD_NOT_FOUND, "Method not found", method)

    def _initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        client_info = params.get("clientInfo")
        if (
            not isinstance(requested, str)
            or not isinstance(params.get("capabilities"), dict)
            or not isinstance(client_info, dict)
            or not isinstance(client_info.get("name"), str)
        ):
            raise RpcError(_INVALID_PARAMS, "Invalid request parameters", "")
        self._initialized = True
        newest = SUPPORTED_PROTOCOL_VERSIONS[0]
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else newest
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "pythia-edc", "version": __version__},
        }

    # ── stdio loop ─────────────────────────────────────────────────────────────

    async def serve(self, stdin: Any = None, stdout: Any = None) -> None:
        """Read newline-delimited JSON-RPC from ``stdin`` until EOF; answer on ``stdout``.

        Each request runs as its own task, so a slow ``tools/call`` does not block ``ping``.
        ``notifications/cancelled`` cancels the named in-flight request.
        """
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer
        loop = asyncio.get_running_loop()
        lock = asyncio.Lock()
        inflight: dict[Any, asyncio.Task] = {}

        async def send(message: dict) -> None:
            data = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            async with lock:
                stdout.write(data + b"\n")
                stdout.flush()

        async def run_one(message: dict) -> None:
            reply = await self.handle_message(message)
            if reply is not None:
                await send(reply)

        while True:
            line = await loop.run_in_executor(None, stdin.readline)
            if not line:
                break
            if not line.strip():
                continue
            try:
                message = json.loads(line)
            except ValueError:
                await send(_error(None, _PARSE_ERROR, "Parse error"))
                continue
            if not isinstance(message, dict):
                await send(_error(None, _INVALID_REQUEST, "Invalid request"))
                continue
            if message.get("method") == "notifications/cancelled" and "id" not in message:
                target = (message.get("params") or {}).get("requestId")
                task = inflight.get(target)
                if task is not None:
                    task.cancel()
                continue
            task = asyncio.create_task(run_one(message))
            if "id" in message:
                request_id = message["id"]
                inflight[request_id] = task
                task.add_done_callback(lambda _t: inflight.pop(request_id, None))
        pending = [t for t in inflight.values() if not t.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def run(self) -> None:
        """Serve on stdio until stdin closes (blocking).

        stdout carries only protocol messages, so ``print()`` calls inside the library
        (progress lines such as ``[pythia] ranking ...``) are sent to stderr instead.
        """
        protocol_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        try:
            asyncio.run(self.serve(sys.stdin.buffer, protocol_out))
        finally:
            sys.stdout = sys.__stdout__


def _error(msg_id: Any, code: int, message: str, data: Any = None) -> dict:
    err: dict = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def create_server(
    management_url: str | None = None,
    api_key: str | None = None,
    api_key_header: str = "X-Api-Key",
    providers: list[dict] | None = None,
    verify_ssl: bool = True,
    ca_bundle: str | None = None,
    client_cert: str | None = None,
    client_key: str | None = None,
) -> Server:
    # Start from env, then let explicit caller args take precedence.
    env_cfg = ConnectorConfig.from_env()
    mgmt_url = management_url or env_cfg.management_url
    key = api_key or env_cfg.api_key
    providers_cfg = providers or env_cfg.providers

    # TLS: explicit kwargs override env-derived config. A caller passing
    # verify_ssl=False disables verification; the default True defers to env.
    tls = TLSConfig(
        verify=env_cfg.tls.verify and verify_ssl,
        ca_bundle=ca_bundle or env_cfg.tls.ca_bundle,
        client_cert=client_cert or env_cfg.tls.client_cert,
        client_key=client_key or env_cfg.tls.client_key,
    )

    tools = [
        _tool(
            name="ask_dataspace",
            description=(
                "Query a Gaia-X data space in plain language. "
                "Discovers providers, ranks available data assets by semantic "
                "similarity, negotiates a contract, and returns the data. "
                "No asset IDs, provider URLs, or ODRL knowledge required."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural language description of data you need",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Number of candidates to try if first fails (default 1)",
                        "default": 1,
                    },
                    "raw": {
                        "type": "boolean",
                        "description": (
                            "By default the data is returned as a readable synthesized "
                            "table with provenance. Set raw=true to return the "
                            "best-matching asset's raw bytes instead."
                        ),
                        "default": False,
                    },
                },
                "required": ["query"],
            },
        ),
        _tool(
            name="browse_catalog",
            description=(
                "List all data assets available across registered providers. "
                "Returns asset IDs, titles, descriptions, and provider info."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "provider_dsp": {
                        "type": "string",
                        "description": "DSP URL of a specific provider to query (optional)",
                    },
                    "provider_id": {
                        "type": "string",
                        "description": "Participant ID of a specific provider (optional)",
                    },
                },
            },
        ),
    ]

    async def call_tool(name: str, arguments: dict) -> dict:
        if name not in ("ask_dataspace", "browse_catalog"):
            return _text(f"Unknown tool: {name}", is_error=True)
        if name == "ask_dataspace" and not isinstance(arguments.get("query"), str):
            return _text("Missing required argument: query (string)", is_error=True)
        try:
            async with DataSpace(
                management_url=mgmt_url,
                api_key=key,
                api_key_header=api_key_header,
                providers=providers_cfg,
                tls=tls,
                max_response_bytes=env_cfg.max_response_bytes,
            ) as ds:
                if name == "ask_dataspace":
                    from pythia.synthesize import Answer

                    query = arguments["query"]
                    top_k = arguments.get("top_k", 1)
                    do_raw = bool(arguments.get("raw", False))
                    result = await ds.ask(query=query, top_k=top_k, raw=do_raw)
                    if result is None:
                        return _text("No matching data found.")
                    if isinstance(result, Answer):
                        return _text(result.to_markdown())
                    try:
                        text = result.decode("utf-8")
                    except UnicodeDecodeError:
                        text = f"[binary data, {len(result)} bytes]"
                    return _text(text)

                elif name == "browse_catalog":
                    provider_dsp = arguments.get("provider_dsp")
                    provider_id = arguments.get("provider_id")

                    if provider_dsp and provider_id:
                        providers_to_query = [{"dsp": provider_dsp, "id": provider_id}]
                    else:
                        providers_to_query = providers_cfg

                    if not providers_to_query:
                        return _text(
                            "No providers configured. Set PYTHIA_PROVIDERS env var.",
                            is_error=True,
                        )

                    output = []
                    for p in providers_to_query:
                        try:
                            catalog = await ds.catalog.query(
                                provider_dsp=p["dsp"],
                                provider_id=p["id"],
                            )
                            output.append(f"## Provider: {catalog.provider_id}")
                            output.append(f"DSP: {catalog.provider_dsp}")
                            output.append(f"Assets: {len(catalog.assets)}")
                            for asset in catalog.assets:
                                output.append(f"\n### {asset.title or asset.id}")
                                output.append(f"- ID: {asset.id}")
                                if asset.description:
                                    output.append(f"- Description: {asset.description}")
                                if asset.keywords:
                                    output.append(f"- Keywords: {', '.join(asset.keywords)}")
                                output.append(
                                    f"- Offers: {len(asset.offers)} policy offer(s)"
                                )
                        except Exception as e:
                            output.append(f"## Provider: {p['id']} - ERROR: {e}")

                    return _text("\n".join(output))

                else:
                    return _text(f"Unknown tool: {name}", is_error=True)
        except Exception as exc:
            return _text(f"{type(exc).__name__}: {exc}", is_error=True)

    return Server(tools, call_tool)


def main() -> None:
    """Entry point for pythia-mcp CLI."""
    create_server().run()


if __name__ == "__main__":
    main()
