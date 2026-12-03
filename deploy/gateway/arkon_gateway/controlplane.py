"""控制面 REST API：server 注册 CRUD、探活、工具清单、ACL、审计查询、网关状态、profile 接入。"""
import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .crypto import Crypto, load_or_create_master_key
from .upstreams import UpstreamError

router = APIRouter(prefix="/api/gateway")

NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
GATEWAY_URL_INTERNAL = "http://arkon-mcp-gateway:9200/mcp"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


async def require_admin(request: Request) -> None:
    token = request.app.state.core.settings.admin_token
    if token and request.headers.get("x-admin-token") != token:
        raise HTTPException(status_code=401, detail="admin token required")


def _mask(secret: dict | None) -> dict:
    return {k: "***" for k in (secret or {})}


class ServerIn(BaseModel):
    name: str = Field(pattern=NAME_RE.pattern)
    transport: Literal["stdio", "http", "sse"]
    command: Optional[str] = None
    args: list[str] = Field(default_factory=list)
    url: Optional[str] = None
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    description: str = ""
    enabled: bool = True
    version: str = ""


class ServerPatch(BaseModel):
    command: Optional[str] = None
    args: Optional[list[str]] = None
    url: Optional[str] = None
    env: Optional[dict[str, str]] = None
    headers: Optional[dict[str, str]] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None
    version: Optional[str] = None


class AclIn(BaseModel):
    profile_key: str
    server_name: str
    tool_pattern: str = "*"
    effect: Literal["allow", "deny"] = "allow"
    granted_by: str = ""


# ---------- servers ----------

def _validate_server(data: ServerIn) -> None:
    if data.transport == "stdio" and not data.command:
        raise HTTPException(422, "stdio transport requires 'command'")
    if data.transport in ("http", "sse") and not data.url:
        raise HTTPException(422, f"{data.transport} transport requires 'url'")


@router.get("/servers", dependencies=[Depends(require_admin)])
async def list_servers(request: Request):
    core = request.app.state.core
    rows = await core.db.fetch_all("SELECT * FROM mcp_server ORDER BY name")
    out = []
    for r in rows:
        health = await core.db.fetch_one(
            "SELECT * FROM mcp_health WHERE server_name=?", (r["name"],)
        )
        out.append({
            "name": r["name"], "transport": r["transport"], "description": r["description"],
            "enabled": bool(r["enabled"]), "version": r["version"],
            "command": r["command"], "url": r["url"],
            "health": dict(health) if health else None,
            "connected": core.upstreams.status(r["name"]),
        })
    return {"servers": out}


@router.post("/servers", dependencies=[Depends(require_admin)], status_code=201)
async def register_server(data: ServerIn, request: Request):
    core = request.app.state.core
    _validate_server(data)
    exists = await core.db.fetch_one(
        "SELECT name FROM mcp_server WHERE name=?", (data.name,)
    )
    if exists:
        raise HTTPException(409, f"server '{data.name}' already registered")
    await core.db.execute(
        "INSERT INTO mcp_server (name, transport, command, args_json, url, env_enc,"
        " headers_enc, description, enabled, version, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            data.name, data.transport, data.command, json.dumps(data.args), data.url,
            core.crypto.encrypt_json(data.env) if data.env else None,
            core.crypto.encrypt_json(data.headers) if data.headers else None,
            data.description, int(data.enabled), data.version, _now(), _now(),
        ),
    )
    return {"name": data.name, "status": "registered"}


async def _get_server_or_404(core, name: str):
    row = await core.db.fetch_one("SELECT * FROM mcp_server WHERE name=?", (name,))
    if not row:
        raise HTTPException(404, f"server '{name}' not found")
    return row


@router.get("/servers/{name}", dependencies=[Depends(require_admin)])
async def server_detail(name: str, request: Request):
    core = request.app.state.core
    r = await _get_server_or_404(core, name)
    health = await core.db.fetch_one(
        "SELECT * FROM mcp_health WHERE server_name=?", (name,)
    )
    return {
        "name": r["name"], "transport": r["transport"], "description": r["description"],
        "enabled": bool(r["enabled"]), "version": r["version"],
        "command": r["command"], "args": json.loads(r["args_json"] or "[]"),
        "url": r["url"], "env": _mask(core.crypto.decrypt_json(r["env_enc"])),
        "headers": _mask(core.crypto.decrypt_json(r["headers_enc"])),
        "health": dict(health) if health else None,
        "connected": core.upstreams.status(name),
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


@router.patch("/servers/{name}", dependencies=[Depends(require_admin)])
async def update_server(name: str, data: ServerPatch, request: Request):
    core = request.app.state.core
    await _get_server_or_404(core, name)
    sets, params = [], []
    for col, val in (("command", data.command), ("url", data.url),
                     ("description", data.description), ("version", data.version)):
        if val is not None:
            sets.append(f"{col}=?"); params.append(val)
    if data.args is not None:
        sets.append("args_json=?"); params.append(json.dumps(data.args))
    if data.env is not None:
        sets.append("env_enc=?")
        params.append(core.crypto.encrypt_json(data.env) if data.env else None)
    if data.headers is not None:
        sets.append("headers_enc=?")
        params.append(core.crypto.encrypt_json(data.headers) if data.headers else None)
    if data.enabled is not None:
        sets.append("enabled=?"); params.append(int(data.enabled))
        if not data.enabled:
            await core.db.execute(
                "INSERT INTO mcp_health (server_name, status, last_probe_at, detail)"
                " VALUES (?,'disabled',?,?) ON CONFLICT(server_name) DO UPDATE SET"
                " status='disabled', last_probe_at=excluded.last_probe_at",
                (name, _now(), "disabled by admin"),
            )
    if not sets:
        return {"name": name, "status": "noop"}
    sets.append("updated_at=?"); params.append(_now())
    params.append(name)
    await core.db.execute(f"UPDATE mcp_server SET {', '.join(sets)} WHERE name=?", params)
    await core.upstreams.invalidate(name)
    return {"name": name, "status": "updated"}


@router.delete("/servers/{name}", dependencies=[Depends(require_admin)])
async def delete_server(name: str, request: Request, force: bool = False):
    core = request.app.state.core
    await _get_server_or_404(core, name)
    refs = await core.db.fetch_all(
        "SELECT DISTINCT profile_key FROM mcp_acl WHERE server_name=?", (name,)
    )
    if refs and not force:
        raise HTTPException(409, f"server '{name}' is referenced by "
                                 f"{len(refs)} profile ACL(s); pass ?force=true")
    await core.db.execute("DELETE FROM mcp_acl WHERE server_name=?", (name,))
    await core.db.execute("DELETE FROM mcp_health WHERE server_name=?", (name,))
    await core.db.execute("DELETE FROM mcp_server WHERE name=?", (name,))
    await core.upstreams.invalidate(name)
    return {"name": name, "status": "deleted", "acl_revoked": len(refs)}


# ---------- health / tools ----------

async def _probe(core, name: str) -> dict:
    start = time.monotonic()
    status, tool_count, detail = "down", 0, ""
    try:
        session = await core.upstreams.get(name)
        res = await asyncio.wait_for(session.list_tools(), core.settings.probe_timeout)
        status, tool_count = "healthy", len(res.tools)
    except (UpstreamError, asyncio.TimeoutError, asyncio.CancelledError, Exception) as e:
        detail = f"{type(e).__name__}: {e}"
        await core.upstreams.invalidate(name)
    latency = int((time.monotonic() - start) * 1000)
    await core.db.execute(
        "INSERT INTO mcp_health (server_name, status, tool_count, latency_ms,"
        " last_probe_at, detail) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(server_name) DO UPDATE SET status=excluded.status,"
        " tool_count=excluded.tool_count, latency_ms=excluded.latency_ms,"
        " last_probe_at=excluded.last_probe_at, detail=excluded.detail",
        (name, status, tool_count, latency, _now(), detail),
    )
    return {"server": name, "status": status, "tool_count": tool_count,
            "latency_ms": latency, "detail": detail}


@router.post("/servers/{name}/health", dependencies=[Depends(require_admin)])
async def probe_server(name: str, request: Request):
    core = request.app.state.core
    await _get_server_or_404(core, name)
    return await _probe(core, name)


@router.get("/servers/{name}/tools", dependencies=[Depends(require_admin)])
async def server_tools(name: str, request: Request):
    core = request.app.state.core
    await _get_server_or_404(core, name)
    try:
        session = await core.upstreams.get(name)
        res = await asyncio.wait_for(session.list_tools(), core.settings.probe_timeout)
    except Exception as e:
        raise HTTPException(502, f"upstream '{name}' unavailable: {e}")
    return {"server": name, "tools": [
        {"name": t.name, "description": t.description or "",
         "inputSchema": t.input_schema or {"type": "object", "properties": {}}}
        for t in res.tools
    ]}


# ---------- acl ----------

@router.get("/acl", dependencies=[Depends(require_admin)])
async def list_acl(request: Request, profile_key: str = "", server_name: str = ""):
    core = request.app.state.core
    conds, params = [], []
    if profile_key:
        conds.append("profile_key=?"); params.append(profile_key)
    if server_name:
        conds.append("server_name=?"); params.append(server_name)
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    rows = await core.db.fetch_all(f"SELECT * FROM mcp_acl {where} ORDER BY profile_key, server_name")
    return {"acl": [dict(r) for r in rows]}


@router.post("/acl", dependencies=[Depends(require_admin)], status_code=201)
async def grant_acl(data: AclIn, request: Request):
    core = request.app.state.core
    if not await core.db.fetch_one(
        "SELECT name FROM mcp_server WHERE name=?", (data.server_name,)
    ):
        raise HTTPException(404, f"server '{data.server_name}' not found")
    await core.db.execute(
        "INSERT INTO mcp_acl (profile_key, server_name, tool_pattern, effect,"
        " granted_by, created_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(profile_key, server_name, tool_pattern, effect) DO NOTHING",
        (data.profile_key, data.server_name, data.tool_pattern, data.effect,
         data.granted_by, _now()),
    )
    return {"status": "granted", **data.model_dump()}


@router.delete("/acl/{acl_id}", dependencies=[Depends(require_admin)])
async def revoke_acl(acl_id: int, request: Request):
    core = request.app.state.core
    n = await core.db.execute("DELETE FROM mcp_acl WHERE id=?", (acl_id,))
    if not n:
        raise HTTPException(404, f"acl id {acl_id} not found")
    return {"id": acl_id, "status": "revoked"}


# ---------- audit ----------

TRUNCATION_SUFFIX = "...[truncated]"


def _verify_audit_row(row) -> dict:
    """重算 args_hash 比对；截断记录哈希基于截断前全量，标记 skipped。"""
    base = {"id": row["id"], "ts": row["ts"], "decision": row["decision"],
            "status": row["status"],
            "tool": f"{row['server_name']}.{row['tool_name']}"}
    args_json = row["args_json"] or ""
    args_hash = row["args_hash"] or ""
    if args_json.endswith(TRUNCATION_SUFFIX):
        return {**base, "verified": None, "result": "skipped",
                "note": "args 超限截断，哈希基于截断前全量参数，无法重算比对"}
    if not args_json and not args_hash:
        return {**base, "verified": True, "result": "empty"}
    recomputed = hashlib.sha256(args_json.encode("utf-8")).hexdigest()
    verified = secrets.compare_digest(recomputed, args_hash)
    return {**base, "verified": verified,
            "result": "ok" if verified else "mismatch"}


@router.get("/audit/verify", dependencies=[Depends(require_admin)])
async def verify_audit(
    request: Request,
    since: str = "", until: str = "",
    limit: int = Query(1000, ge=1, le=5000),
):
    """批量完整性校验：重算 args_hash 并比对（截断记录记为 skipped）。"""
    core = request.app.state.core
    conds, params = [], []
    if since:
        conds.append("ts>=?"); params.append(since)
    if until:
        conds.append("ts<=?"); params.append(until)
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    rows = await core.audit_db.fetch_all(
        f"SELECT * FROM mcp_audit {where} ORDER BY id DESC LIMIT ?", (*params, limit)
    )
    items = [_verify_audit_row(r) for r in rows]
    mismatched = [i["id"] for i in items if i["result"] == "mismatch"]
    skipped = [i["id"] for i in items if i["result"] == "skipped"]
    return {
        "total": len(items),
        "verified": sum(1 for i in items if i["result"] in ("ok", "empty")),
        "mismatched": mismatched,
        "skipped_truncated": skipped,
        "integrity": "ok" if not mismatched else "compromised",
        "items": items,
    }


@router.get("/audit/{audit_id}/verify", dependencies=[Depends(require_admin)])
async def verify_audit_one(audit_id: int, request: Request):
    core = request.app.state.core
    row = await core.audit_db.fetch_one("SELECT * FROM mcp_audit WHERE id=?", (audit_id,))
    if not row:
        raise HTTPException(404, f"audit id {audit_id} not found")
    return _verify_audit_row(row)


@router.get("/audit", dependencies=[Depends(require_admin)])
async def query_audit(
    request: Request,
    profile_key: str = "", server_name: str = "", tool_name: str = "",
    decision: str = "", status: str = "",
    since: str = "", until: str = "",
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
):
    core = request.app.state.core
    conds, params = [], []
    for col, val in (("profile_key", profile_key), ("server_name", server_name),
                     ("tool_name", tool_name), ("decision", decision), ("status", status)):
        if val:
            conds.append(f"{col}=?"); params.append(val)
    if since:
        conds.append("ts>=?"); params.append(since)
    if until:
        conds.append("ts<=?"); params.append(until)
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    rows = await core.audit_db.fetch_all(
        f"SELECT * FROM mcp_audit {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, limit, offset),
    )
    total = await core.audit_db.fetch_one(f"SELECT COUNT(*) AS c FROM mcp_audit {where}", params)
    return {"total": total["c"], "items": [dict(r) for r in rows]}


# ---------- status ----------

@router.get("/status", dependencies=[Depends(require_admin)])
async def gateway_status(request: Request):
    core = request.app.state.core
    rows = await core.db.fetch_all("SELECT * FROM mcp_server ORDER BY name")
    servers = []
    for r in rows:
        health = await core.db.fetch_one(
            "SELECT status FROM mcp_health WHERE server_name=?", (r["name"],)
        )
        servers.append({
            "name": r["name"], "transport": r["transport"], "enabled": bool(r["enabled"]),
            "health": health["status"] if health else "unknown",
            "connected": core.upstreams.connected_names().__contains__(r["name"]),
        })
    stats = await core.audit_db.fetch_one(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN decision='deny' THEN 1 ELSE 0 END) AS denied,"
        " SUM(CASE WHEN status='rate_limited' THEN 1 ELSE 0 END) AS rate_limited,"
        " SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END) AS today"
        " FROM mcp_audit",
        (datetime.now(timezone.utc).strftime("%Y-%m-%d"),),
    )
    tokens = await core.db.fetch_one("SELECT COUNT(*) AS c FROM mcp_token")
    return {
        "service": "arkon-mcp-gateway", "version": core.settings.version,
        "uptime_s": int(time.monotonic() - core.started_at),
        "servers": servers,
        "audit": {"total": stats["total"] or 0, "denied": stats["denied"] or 0,
                  "rate_limited": stats["rate_limited"] or 0,
                  "today": stats["today"] or 0},
        "rate_limit": core.settings.rate_limit,
        "profiles_with_token": tokens["c"],
        "admin_auth": bool(core.settings.admin_token),
    }


# ---------- 主密钥轮换 ----------

class RotateKeyIn(BaseModel):
    old_master_key: str = Field(description="当前主密钥（64位hex / base64 32字节 / 口令），用于验证")
    new_master_key: str = Field(default="", description="新主密钥（同上格式）；留空则自动生成随机 32 字节")


def _derive_key(value: str) -> bytes:
    value = value.strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", value):  # keyfile hex 格式
        return bytes.fromhex(value)
    return load_or_create_master_key(value, "")


@router.post("/rotate-master-key", dependencies=[Depends(require_admin)])
async def rotate_master_key(data: RotateKeyIn, request: Request):
    """验证旧主密钥后，用新密钥重加密全部 env/headers/token 密文并热切换。"""
    core = request.app.state.core
    old_key = _derive_key(data.old_master_key)
    if not secrets.compare_digest(old_key, core.crypto.master_key):
        raise HTTPException(403, "old_master_key verification failed")

    if data.new_master_key:
        new_key = _derive_key(data.new_master_key)
        generated = False
    else:
        new_key = secrets.token_bytes(32)
        generated = True
    new_crypto = Crypto(new_key)

    # 重加密 server 密文（env / headers）与 token 密文
    servers = await core.db.fetch_all(
        "SELECT name, env_enc, headers_enc FROM mcp_server"
    )
    tokens = await core.db.fetch_all("SELECT profile_key, token_enc FROM mcp_token")
    for r in servers:
        for col in ("env_enc", "headers_enc"):
            blob = r[col]
            if blob:
                plain = core.crypto.decrypt_json(blob)
                await core.db.execute(
                    f"UPDATE mcp_server SET {col}=? WHERE name=?",
                    (new_crypto.encrypt_json(plain), r["name"]),
                )
    for r in tokens:
        if r["token_enc"]:
            plain = core.crypto.decrypt_json(r["token_enc"])
            await core.db.execute(
                "UPDATE mcp_token SET token_enc=? WHERE profile_key=?",
                (new_crypto.encrypt_json(plain), r["profile_key"]),
            )

    # 热切换进程内加密器；新密钥落盘 keyfile 供下次启动读取
    core.crypto = new_crypto
    keyfile_written = False
    try:
        with open(core.settings.keyfile, "w", encoding="utf-8") as f:
            f.write(new_key.hex())
        keyfile_written = True
    except OSError:
        pass

    await core.audit.log(
        user_id="admin", server_name="", tool_name="rotate-master-key",
        args={"servers": len(servers), "tokens": len(tokens)},
        decision="allow", status="ok",
    )
    resp = {
        "status": "rotated",
        "reencrypted": {"servers": len(servers), "tokens": len(tokens)},
        "new_master_key_generated": generated,
        "keyfile": core.settings.keyfile,
        "keyfile_written": keyfile_written,
    }
    if generated:
        resp["new_master_key_b64"] = base64.b64encode(new_key).decode()
    if core.settings.master_key:
        resp["warning"] = ("ARKON_GATEWAY_MASTER_KEY 环境变量仍为旧值且优先于 keyfile，"
                           "重启前必须同步更新该环境变量")
    return resp


# ---------- profiles: token + config 注入 ----------

def _config_snippet(token: str) -> str:
    # hermes 识别规则：mcp_servers 下含 url 即 HTTP 传输（hermes_cli/mcp_config.py:214）
    return (
        "mcp_servers:\n"
        "  arkon-gateway:\n"
        f"    url: {GATEWAY_URL_INTERNAL}\n"
        "    headers:\n"
        f"      Authorization: Bearer {token}\n"
    )


class ProfileKeyIn(BaseModel):
    # profile_key 是 hermes home 路径（含 /），不能放 path param，走 body
    profile_key: str


@router.post("/profiles/token", dependencies=[Depends(require_admin)])
async def issue_token(data: ProfileKeyIn, request: Request):
    profile_key = data.profile_key
    core = request.app.state.core
    token = secrets.token_urlsafe(32)
    token_enc = core.crypto.encrypt_json({"token": token})
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    await core.db.execute(
        "INSERT INTO mcp_token (profile_key, token_hash, token_enc, created_at, rotated_at)"
        " VALUES (?,?,?,?,?)"
        " ON CONFLICT(profile_key) DO UPDATE SET token_hash=excluded.token_hash,"
        " token_enc=excluded.token_enc, rotated_at=excluded.rotated_at",
        (profile_key, token_hash, token_enc, _now(), _now()),
    )
    return {"profile_key": profile_key, "token": token,
            "config_yaml": _config_snippet(token),
            "note": "token 仅本次返回明文；config.yaml 片段可直接注入 profile"}


@router.post("/profiles/config", dependencies=[Depends(require_admin)])
async def profile_config(data: ProfileKeyIn, request: Request):
    profile_key = data.profile_key
    core = request.app.state.core
    row = await core.db.fetch_one(
        "SELECT token_enc FROM mcp_token WHERE profile_key=?", (profile_key,)
    )
    if not row or not row["token_enc"]:
        raise HTTPException(404, f"no token issued for profile '{profile_key}'; "
                                 f"POST /profiles/token first")
    token = core.crypto.decrypt_json(row["token_enc"])["token"]
    servers = await core.db.fetch_all(
        "SELECT DISTINCT server_name FROM mcp_acl WHERE profile_key=?", (profile_key,)
    )
    return {"profile_key": profile_key, "authorized_servers": [r["server_name"] for r in servers],
            "config_yaml": _config_snippet(token),
            "config_entry": {
                "url": GATEWAY_URL_INTERNAL,
                "headers": {"Authorization": f"Bearer {token}"},
            }}


@router.get("/tokens", dependencies=[Depends(require_admin)])
async def list_tokens(request: Request):
    """已签发 token 清单（不含任何机密）。"""
    core = request.app.state.core
    rows = await core.db.fetch_all("SELECT profile_key, created_at, rotated_at FROM mcp_token")
    return {"tokens": [dict(r) for r in rows]}
