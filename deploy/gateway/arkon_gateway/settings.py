"""网关运行配置：全部来自环境变量，默认值面向容器内 /data 卷。"""
import os


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


class Settings:
    def __init__(self) -> None:
        self.db_path = _env("ARKON_GATEWAY_DB", "/data/gateway.db")
        self.audit_db_path = _env("ARKON_GATEWAY_AUDIT_DB", "/data/audit.db")
        # 主密钥：环境变量优先（base64 32字节 或任意口令派生），否则用 keyfile
        self.master_key = _env("ARKON_GATEWAY_MASTER_KEY")
        self.keyfile = _env("ARKON_GATEWAY_KEYFILE", "/data/master.key")
        # 控制面管理 token；为空时管理 API 不做鉴权（仅限本机/容器网络访问，开发模式）
        self.admin_token = _env("ARKON_GATEWAY_ADMIN_TOKEN")
        self.version = "0.1.0"
        # 审计参数全量存储上限（超过截断 + 哈希）
        self.audit_max_args = int(_env("ARKON_GATEWAY_AUDIT_MAX_ARGS", "8192"))
        # upstream 工具调用 / 探活超时（秒）
        self.call_timeout = int(_env("ARKON_GATEWAY_CALL_TIMEOUT", "60"))
        self.probe_timeout = int(_env("ARKON_GATEWAY_PROBE_TIMEOUT", "15"))
        # 限流：每 (profile, server) 每分钟最大调用次数；0 = 不限流
        self.rate_limit = int(_env("ARKON_GATEWAY_RATE_LIMIT", "0"))
