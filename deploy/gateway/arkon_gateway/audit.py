"""审计：append-only（应用层只提供 INSERT 与 SELECT）。"""
import hashlib
import json
from datetime import datetime, timezone

from .db import Database
from .settings import Settings


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class AuditLog:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._max_args = settings.audit_max_args

    async def log(
        self,
        profile_key: str = "",
        user_id: str = "",
        session_id: str = "",
        server_name: str = "",
        tool_name: str = "",
        args=None,
        decision: str = "allow",
        status: str = "ok",
        latency_ms: int = 0,
    ) -> None:
        args_json = json.dumps(args, ensure_ascii=False, default=str) if args is not None else ""
        args_hash = hashlib.sha256(args_json.encode("utf-8")).hexdigest() if args_json else ""
        if len(args_json) > self._max_args:
            args_json = args_json[: self._max_args] + "...[truncated]"
        await self._db.execute(
            "INSERT INTO mcp_audit (ts, profile_key, user_id, session_id, server_name,"
            " tool_name, args_json, args_hash, decision, status, latency_ms)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                _now(), profile_key, user_id, session_id, server_name, tool_name,
                args_json, args_hash, decision, status, latency_ms,
            ),
        )
