"""ArKon MCP Gateway 入口：装配存储、加密、upstream、审计与两个路由面。"""
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI

from .audit import AuditLog
from .crypto import Crypto, load_or_create_master_key
from .db import AUDIT_SCHEMA, CORE_SCHEMA, Database
from .ratelimit import RateLimiter
from .settings import Settings
from .upstreams import UpstreamManager


@dataclass
class Core:
    settings: Settings
    crypto: Crypto
    db: Database
    audit_db: Database
    audit: AuditLog
    upstreams: UpstreamManager
    rate_limiter: RateLimiter
    started_at: float


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    crypto = Crypto(load_or_create_master_key(settings.master_key, settings.keyfile))
    db = Database(settings.db_path, CORE_SCHEMA)
    audit_db = Database(settings.audit_db_path, AUDIT_SCHEMA)
    await db.connect()
    await audit_db.connect()
    app.state.core = Core(
        settings=settings, crypto=crypto, db=db, audit_db=audit_db,
        audit=AuditLog(audit_db, settings),
        upstreams=UpstreamManager(db, crypto),
        rate_limiter=RateLimiter(settings.rate_limit),
        started_at=time.monotonic(),
    )
    yield
    await app.state.core.upstreams.aclose_all()
    await audit_db.close()
    await db.close()


app = FastAPI(title="ArKon MCP Gateway", version="0.1.0", lifespan=lifespan)

from . import controlplane, dataplane  # noqa: E402

app.include_router(dataplane.router)
app.include_router(controlplane.router)


@app.get("/")
async def root():
    return {"service": "arkon-mcp-gateway", "version": app.state.core.settings.version}


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
