"""授权：默认拒绝。deny 优先于 allow；tool_pattern 支持 fnmatch 通配。"""
import fnmatch


def _match(pattern: str, tool: str) -> bool:
    if pattern == "*":
        return True
    return fnmatch.fnmatchcase(tool, pattern)


def check_rows(rows, tool_name: str, server_name: str = "") -> bool:
    """基于已取出的 ACL 行判定（deny 优先）。

    tool_pattern 同时尝试匹配裸工具名（如 'now'）与全名（如 'echo.now'）。
    """
    qualified = f"{server_name}.{tool_name}" if server_name else ""

    def hit(pattern: str) -> bool:
        if _match(pattern, tool_name):
            return True
        return bool(qualified) and _match(pattern, qualified)

    for r in rows:
        if r["effect"] == "deny" and hit(r["tool_pattern"]):
            return False
    for r in rows:
        if r["effect"] == "allow" and hit(r["tool_pattern"]):
            return True
    return False


async def check(db, profile_key: str, server_name: str, tool_name: str = "*") -> bool:
    rows = await db.fetch_all(
        "SELECT tool_pattern, effect FROM mcp_acl WHERE profile_key=? AND server_name=?",
        (profile_key, server_name),
    )
    return check_rows(rows, tool_name, server_name)


async def allowed_servers(db, profile_key: str) -> list[str]:
    rows = await db.fetch_all("SELECT name FROM mcp_server WHERE enabled=1 ORDER BY name")
    result = []
    for r in rows:
        if await check(db, profile_key, r["name"], "*"):
            result.append(r["name"])
    return result


async def acl_rows_for(db, profile_key: str, server_name: str):
    return await db.fetch_all(
        "SELECT tool_pattern, effect FROM mcp_acl WHERE profile_key=? AND server_name=?",
        (profile_key, server_name),
    )
