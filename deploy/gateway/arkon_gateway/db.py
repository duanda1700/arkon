"""SQLite 存储层。核心三表 + token 表见主库；审计独立库（append-only，WAL）。"""
import asyncio
from pathlib import Path

import aiosqlite

CORE_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_server (
  name        TEXT PRIMARY KEY,
  transport   TEXT CHECK(transport IN ('stdio','http','sse')),
  command     TEXT,
  args_json   TEXT,
  url         TEXT,
  env_enc     BLOB,
  headers_enc BLOB,
  description TEXT,
  enabled     INTEGER DEFAULT 1,
  version     TEXT,
  created_at  TEXT,
  updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS mcp_acl (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  profile_key  TEXT NOT NULL,
  server_name  TEXT NOT NULL,
  tool_pattern TEXT DEFAULT '*',
  effect       TEXT CHECK(effect IN ('allow','deny')),
  granted_by   TEXT,
  created_at   TEXT,
  UNIQUE(profile_key, server_name, tool_pattern, effect)
);

CREATE TABLE IF NOT EXISTS mcp_health (
  server_name   TEXT PRIMARY KEY,
  status        TEXT CHECK(status IN ('healthy','degraded','down','disabled')),
  tool_count    INTEGER,
  latency_ms    INTEGER,
  last_probe_at TEXT,
  detail        TEXT
);

CREATE TABLE IF NOT EXISTS mcp_token (
  profile_key TEXT PRIMARY KEY,
  token_hash  TEXT NOT NULL,
  token_enc   BLOB,
  created_at  TEXT,
  rotated_at  TEXT
);
"""

AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_audit (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  ts          TEXT,
  profile_key TEXT,
  user_id     TEXT,
  session_id  TEXT,
  server_name TEXT,
  tool_name   TEXT,
  args_json   TEXT,
  args_hash   TEXT,
  decision    TEXT CHECK(decision IN ('allow','deny')),
  status      TEXT,
  latency_ms  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON mcp_audit(ts);
CREATE INDEX IF NOT EXISTS idx_audit_server ON mcp_audit(server_name, tool_name);
CREATE INDEX IF NOT EXISTS idx_audit_profile ON mcp_audit(profile_key);
"""


class Database:
    def __init__(self, path: str, schema: str) -> None:
        self.path = path
        self._schema = schema
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        if self.path:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.executescript(self._schema)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    async def fetch_one(self, sql: str, params=()):
        async with self._lock:
            cur = await self._conn.execute(sql, params)
            row = await cur.fetchone()
            await cur.close()
            return row

    async def fetch_all(self, sql: str, params=()):
        async with self._lock:
            cur = await self._conn.execute(sql, params)
            rows = await cur.fetchall()
            await cur.close()
            return rows

    async def execute(self, sql: str, params=()) -> int:
        """返回受影响行数（rowcount）。"""
        async with self._lock:
            cur = await self._conn.execute(sql, params)
            await self._conn.commit()
            return cur.rowcount

    async def execute_many(self, sql: str, seq) -> None:
        async with self._lock:
            await self._conn.executemany(sql, seq)
            await self._conn.commit()
