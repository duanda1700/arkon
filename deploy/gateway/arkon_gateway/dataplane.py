"""数据面：/mcp Streamable HTTP 端点（JSON-RPC），token 鉴权 + ACL 拦截 + 审计。"""
import asyncio
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import acl
from .upstreams import UpstreamError

router = APIRouter()

PARSE_ERROR = -32700
INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
RATE_LIMITED = -32002


def _resp(id_, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _err(id_, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


async def _profile_from_token(core, token: str) -> str | None:
    if not token:
        return None
    row = await core.db.fetch_one(
        "SELECT profile_key FROM mcp_token WHERE token_hash=?",
        (hashlib.sha256(token.encode()).hexdigest(),),
    )
    return row["profile_key"] if row else None


def _extract_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-mcp-token", "").strip()


async def _handle_request(core, profile_key: str, session_id: str, msg: dict) -> dict:
    id_ = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "initialize":
        client_version = params.get("protocolVersion", "2025-03-26")
        return _resp(id_, {
            "protocolVersion": client_version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "arkon-mcp-gateway", "version": core.settings.version},
        })

    if method == "ping":
        return _resp(id_, {})

    if method == "tools/list":
        tools = []
        for row in await core.db.fetch_all(
            "SELECT name FROM mcp_server WHERE enabled=1 ORDER BY name"
        ):
            name = row["name"]
            rows = await acl.acl_rows_for(core.db, profile_key, name)
            if not rows:
                continue  # 无任何授权条目：该 server 整体不投影
            try:
                session = await core.upstreams.get(name)
                res = await asyncio.wait_for(session.list_tools(), core.settings.probe_timeout)
            except (Exception, asyncio.CancelledError):
                continue  # upstream 不可用：跳过，工具投影实时变化
            for t in res.tools:
                if not acl.check_rows(rows, t.name, name):  # 工具级 ACL 投影过滤
                    continue
                tools.append({
                    "name": f"{name}.{t.name}",
                    "description": t.description or "",
                    "inputSchema": t.input_schema or {"type": "object", "properties": {}},
                })
        return _resp(id_, {"tools": tools})

    if method == "tools/call":
        full_name = str(params.get("name", ""))
        if "." not in full_name:
            return _err(id_, INVALID_PARAMS, "tool name must be '{server}.{tool}'")
        server_name, tool_name = full_name.split(".", 1)
        arguments = params.get("arguments") or {}
        start = time.monotonic()

        authorized = await acl.check(core.db, profile_key, server_name, tool_name)
        decision = "allow" if authorized else "deny"
        latency = int((time.monotonic() - start) * 1000)

        if not authorized:
            await core.audit.log(
                profile_key=profile_key, session_id=session_id, server_name=server_name,
                tool_name=tool_name, args=arguments, decision="deny",
                status="denied", latency_ms=latency,
            )
            return _resp(id_, {
                "content": [{"type": "text",
                             "text": f"denied: '{full_name}' is not authorized for profile '{profile_key}'"}],
                "isError": True,
            })

        if not core.rate_limiter.allow(profile_key, server_name):
            latency = int((time.monotonic() - start) * 1000)
            await core.audit.log(
                profile_key=profile_key, session_id=session_id, server_name=server_name,
                tool_name=tool_name, args=arguments, decision="allow",
                status="rate_limited", latency_ms=latency,
            )
            return _err(id_, RATE_LIMITED,
                        f"rate limit exceeded for server '{server_name}'"
                        f" ({core.rate_limiter.limit}/min per profile)")

        status = "ok"
        result = None
        try:
            session = await core.upstreams.get(server_name)
            res = await asyncio.wait_for(
                session.call_tool(tool_name, arguments), core.settings.call_timeout
            )
            result = {
                "content": [c.model_dump(mode="json", exclude_none=True) for c in res.content],
                "isError": bool(res.is_error),
            }
            structured = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
            if structured is not None:
                result["structuredContent"] = structured
            if res.is_error:
                status = "tool_error"
        except UpstreamError as e:
            status = "gateway_error"
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except asyncio.TimeoutError:
            status = "gateway_error"
            result = {"content": [{"type": "text",
                                   "text": f"upstream '{server_name}' call timeout"}], "isError": True}
        except Exception as e:
            status = "gateway_error"
            result = {"content": [{"type": "text",
                                   "text": f"{type(e).__name__}: {e}"}], "isError": True}
            await core.upstreams.invalidate(server_name)

        latency = int((time.monotonic() - start) * 1000)
        await core.audit.log(
            profile_key=profile_key, session_id=session_id, server_name=server_name,
            tool_name=tool_name, args=arguments, decision=decision,
            status=status, latency_ms=latency,
        )
        return _resp(id_, result)

    if method in ("resources/list", "resources/templates/list", "prompts/list"):
        key = {"resources/list": "resources",
               "resources/templates/list": "resourceTemplates",
               "prompts/list": "prompts"}[method]
        return _resp(id_, {key: []})

    return _err(id_, METHOD_NOT_FOUND, f"method not found: {method}")


@router.post("/mcp")
async def mcp_post(request: Request):
    core = request.app.state.core
    token = _extract_token(request)
    profile_key = await _profile_from_token(core, token)
    if profile_key is None:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None,
             "error": {"code": -32001, "message": "unauthorized: invalid or missing token"}},
            status_code=401,
        )

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(_err(None, PARSE_ERROR, "parse error"), status_code=400)

    session_id = request.headers.get("mcp-session-id") or secrets.token_hex(16)
    messages = payload if isinstance(payload, list) else [payload]
    if not messages:
        return JSONResponse(_err(None, PARSE_ERROR, "empty batch"), status_code=400)

    responses = []
    for msg in messages:
        if not isinstance(msg, dict):
            responses.append(_err(None, PARSE_ERROR, "invalid message"))
            continue
        if "method" not in msg:
            continue
        if "id" not in msg:  # notification
            continue
        responses.append(await _handle_request(core, profile_key, session_id, msg))

    headers = {"mcp-session-id": session_id}
    if not responses:
        return JSONResponse(None, status_code=202, headers=headers)
    body = responses if isinstance(payload, list) else responses[0]
    return JSONResponse(body, headers=headers)


@router.get("/mcp")
async def mcp_get():
    # M1 无服务端主动推送流；客户端按规范容忍 405
    return JSONResponse({"error": "SSE stream not supported in M1"}, status_code=405)


@router.delete("/mcp")
async def mcp_delete():
    return JSONResponse(None, status_code=200)
