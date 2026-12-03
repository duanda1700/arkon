"""upstream 连接管理：stdio 托管子进程 / http(SSE) 反代，懒连接 + 崩溃重连。"""
import asyncio
import json
from contextlib import AsyncExitStack
from dataclasses import dataclass, field

import httpx2
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, get_default_environment, stdio_client
from mcp.client.streamable_http import streamable_http_client as streamablehttp_client

from .crypto import Crypto
from .db import Database


class UpstreamError(Exception):
    pass


@dataclass
class Spec:
    transport: str
    command: str = ""
    args: list = field(default_factory=list)
    url: str = ""
    env: dict = field(default_factory=dict)
    headers: dict = field(default_factory=dict)


@dataclass
class _Entry:
    spec: Spec
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    stack: AsyncExitStack | None = None
    session: ClientSession | None = None
    error: str = ""


class UpstreamManager:
    def __init__(self, db: Database, crypto: Crypto) -> None:
        self._db = db
        self._crypto = crypto
        self._entries: dict[str, _Entry] = {}

    async def _load_spec(self, name: str) -> Spec | None:
        row = await self._db.fetch_one(
            "SELECT * FROM mcp_server WHERE name=? AND enabled=1", (name,)
        )
        if not row:
            return None
        return Spec(
            transport=row["transport"],
            command=row["command"] or "",
            args=json.loads(row["args_json"] or "[]"),
            url=row["url"] or "",
            env=self._crypto.decrypt_json(row["env_enc"]) if row["env_enc"] else {},
            headers=self._crypto.decrypt_json(row["headers_enc"]) if row["headers_enc"] else {},
        )

    async def get(self, name: str, connect_timeout: float = 30.0) -> ClientSession:
        spec = await self._load_spec(name)
        if spec is None:
            raise UpstreamError(f"upstream '{name}' 不存在或已停用")
        entry = self._entries.get(name)
        if entry is not None and entry.spec != spec:
            await self._close(entry)
            entry = None
        if entry is None:
            entry = _Entry(spec=spec)
            self._entries[name] = entry
        async with entry.lock:
            if entry.session is None:
                try:
                    await asyncio.wait_for(self._connect(entry), connect_timeout)
                except Exception as e:
                    entry.error = f"{type(e).__name__}: {e}"
                    raise UpstreamError(f"upstream '{name}' 连接失败: {e}") from e
            return entry.session

    async def _connect(self, entry: _Entry) -> None:
        spec = entry.spec
        stack = AsyncExitStack()
        try:
            if spec.transport == "stdio":
                env = {**get_default_environment(), **spec.env}
                r, w = await stack.enter_async_context(
                    stdio_client(
                        StdioServerParameters(command=spec.command, args=spec.args, env=env)
                    )
                )
            elif spec.transport == "http":
                # mcp 2.x：headers 经 httpx2.AsyncClient 传入
                http_client = await stack.enter_async_context(
                    httpx2.AsyncClient(headers=spec.headers or {})
                )
                r, w = await stack.enter_async_context(
                    streamablehttp_client(spec.url, http_client=http_client)
                )
            elif spec.transport == "sse":
                r, w = await stack.enter_async_context(
                    sse_client(spec.url, headers=spec.headers or {})
                )
            else:
                raise UpstreamError(f"未知传输类型 {spec.transport}")
            session = await stack.enter_async_context(ClientSession(r, w))
            await asyncio.wait_for(session.initialize(), 15)
        except BaseException:
            await stack.aclose()
            raise
        entry.stack = stack
        entry.session = session
        entry.error = ""

    async def _close(self, entry: _Entry) -> None:
        if entry.stack:
            try:
                await entry.stack.aclose()
            except Exception:
                pass
        entry.stack = None
        entry.session = None

    async def invalidate(self, name: str) -> None:
        entry = self._entries.pop(name, None)
        if entry:
            await self._close(entry)

    def status(self, name: str) -> dict:
        entry = self._entries.get(name)
        if entry is None:
            return {"connected": False, "error": ""}
        return {"connected": entry.session is not None, "error": entry.error}

    def connected_names(self) -> list[str]:
        return [n for n, e in self._entries.items() if e.session is not None]

    async def aclose_all(self) -> None:
        for entry in self._entries.values():
            await self._close(entry)
        self._entries.clear()
