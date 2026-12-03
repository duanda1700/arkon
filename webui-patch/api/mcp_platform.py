"""
ArKon MCP Platform Management — Control Plane Reverse Proxy.

ArKon addition: forwards ``/api/mcp-platform/*`` to the arkon-mcp-gateway
control plane (``/api/gateway/*``) and adds WebUI-local enhanced endpoints:

* ``GET  /api/mcp-platform/profiles``          — WebUI profiles joined with
  gateway token issuance + config.yaml injection status
* ``POST /api/mcp-platform/profiles/inject``   — write the gateway entry into a
  profile's config.yaml (mcp_servers.arkon-gateway)

Auth and CSRF are enforced by the server dispatch before these handlers run,
so every request arriving here is already an authenticated browser request.
"""

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from api.helpers import bad, j, read_body

GATEWAY_URL = os.environ.get("ARKON_GATEWAY_URL", "http://arkon-mcp-gateway:9200").rstrip("/")
ADMIN_TOKEN = os.environ.get("ARKON_GATEWAY_ADMIN_TOKEN", "")
PREFIX = "/api/mcp-platform"
GATEWAY_API_PREFIX = "/api/gateway"
SERVER_KEY = "arkon-gateway"
# The agent accesses the gateway from inside the container network (consistent with the gateway's GATEWAY_URL_INTERNAL)
EXPECTED_DATA_URL = "http://arkon-mcp-gateway:9200/mcp"


def _gateway_request(method, path, query="", payload=None, timeout=30):
    """Call the gateway control plane. Returns (status_code, parsed_json)."""
    url = f"{GATEWAY_URL}{GATEWAY_API_PREFIX}{path}"
    if query:
        url += "?" + query
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    if ADMIN_TOKEN:
        req.add_header("X-Admin-Token", ADMIN_TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8") or "{}")
        except Exception:
            body = {"error": f"gateway HTTP {exc.code}"}
        return exc.code, body
    except Exception as exc:  # DNS / connection refused / timeout
        return 502, {"error": f"gateway unreachable: {exc}"}


def _normalize_error(data):
    """FastAPI errors use ``detail``; the WebUI frontend expects ``error``."""
    if isinstance(data, dict) and "detail" in data and "error" not in data:
        detail = data.pop("detail")
        if isinstance(detail, list):  # pydantic validation errors
            detail = "; ".join(str(d.get("msg", d)) for d in detail if isinstance(d, dict))
        data = {"error": str(detail), **data}
    return data


def _proxy(handler, method, parsed):
    sub = parsed.path[len(PREFIX):] or "/"
    payload = None
    if method in ("POST", "PATCH", "DELETE"):
        try:
            payload = read_body(handler)
        except Exception:
            payload = None
    status, data = _gateway_request(method, sub, query=parsed.query or "", payload=payload)
    return j(handler, _normalize_error(data), status=status if status else 200)


# ── WebUI-local: profiles × tokens × injection status ──

def _profile_home_key(path):
    """Same rule as hermes_constants.hermes_home_key: normcase(resolve(path))."""
    try:
        return os.path.normcase(str(Path(path).expanduser().resolve(strict=True)))
    except OSError:
        return os.path.normcase(str(Path(path).expanduser().resolve(strict=False)))


def _read_profile_config(home_path):
    """Returns (config_dict_or_None, config_path). None means a parse failure."""
    cfg_path = Path(home_path) / "config.yaml"
    if not cfg_path.exists():
        return {}, cfg_path
    try:
        from api import yaml_compat
        return yaml_compat.safe_load(cfg_path.read_text(encoding="utf-8")) or {}, cfg_path
    except Exception:
        return None, cfg_path


def _handle_profiles(handler):
    from api.profiles import list_profiles_api
    try:
        profiles = list_profiles_api()
    except Exception as exc:
        return bad(handler, f"profile listing failed: {exc}", status=500)
    status, data = _gateway_request("GET", "/tokens")
    token_map = {}
    if status == 200:
        token_map = {t.get("profile_key"): t for t in (data.get("tokens") or [])}
    rows = []
    for p in profiles:
        home = p.get("path") or ""
        cfg, _ = _read_profile_config(home)
        injected = False
        if isinstance(cfg, dict):
            entry = (cfg.get("mcp_servers") or {}).get(SERVER_KEY) or {}
            injected = bool(entry) and entry.get("url") == EXPECTED_DATA_URL
        rows.append({
            "name": p.get("name"),
            "profile_key": _profile_home_key(home),
            "is_default": p.get("is_default"),
            "is_active": p.get("is_active"),
            "token": token_map.get(_profile_home_key(home)),
            "injected": injected,
        })
    return j(handler, {"profiles": rows})


def _handle_inject(handler, body):
    profile_name = (body or {}).get("profile_name") or ""
    if not profile_name:
        return bad(handler, "profile_name is required")
    from api.profiles import list_profiles_api
    try:
        profiles = list_profiles_api()
    except Exception as exc:
        return bad(handler, f"profile listing failed: {exc}", status=500)
    target = next((p for p in profiles if p.get("name") == profile_name), None)
    if target is None:
        return bad(handler, f"profile '{profile_name}' not found", status=404)

    key = _profile_home_key(target.get("path") or "")
    status, data = _gateway_request("POST", "/profiles/config", payload={"profile_key": key})
    if status != 200:
        return j(handler, _normalize_error(data), status=status)
    entry = data.get("config_entry")
    if not entry:
        return bad(handler, "gateway returned no config entry", status=502)

    cfg_path = Path(target["path"]) / "config.yaml"
    try:
        from api import yaml_compat
        cfg = {}
        if cfg_path.exists():
            cfg = yaml_compat.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        cfg.setdefault("mcp_servers", {})[SERVER_KEY] = entry
        cfg_path.write_text(yaml_compat.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    except Exception as exc:
        return bad(handler, f"failed to write {cfg_path}: {exc}", status=500)
    return j(handler, {"ok": True, "profile": profile_name,
                       "config_path": str(cfg_path),
                       "config_yaml": data.get("config_yaml")})


# ── entry points called from routes.py ──

def proxy_get(handler, parsed):
    if parsed.path == f"{PREFIX}/profiles":
        return _handle_profiles(handler)
    return _proxy(handler, "GET", parsed)


def proxy_post(handler, parsed):
    if parsed.path == f"{PREFIX}/profiles/inject":
        try:
            body = read_body(handler)
        except Exception:
            body = {}
        return _handle_inject(handler, body)
    return _proxy(handler, "POST", parsed)


def proxy_patch(handler, parsed):
    return _proxy(handler, "PATCH", parsed)


def proxy_delete(handler, parsed):
    return _proxy(handler, "DELETE", parsed)
