"""M1 验收用最小 stdio MCP server：echo / add / now 三个工具。

注册示例（控制面 POST /api/gateway/servers）：
  {"name":"echo","transport":"stdio","command":"python",
   "args":["/opt/arkon/echo_server.py"],"description":"本地回环测试 server"}
"""
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("echo")


@mcp.tool()
def echo(text: str) -> str:
    """原样返回输入文本。"""
    return f"echo: {text}"


@mcp.tool()
def add(a: int, b: int) -> int:
    """两数相加。"""
    return a + b


@mcp.tool()
def now() -> str:
    """返回当前 UTC 时间戳。"""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


if __name__ == "__main__":
    mcp.run(transport="stdio")
