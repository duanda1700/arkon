import json
import os
import urllib.request
from pathlib import Path

container_home = Path("/home/hermeswebui/.hermes")
home = Path(os.environ.get("HERMES_HOME") or (container_home if container_home.exists() else "/opt/arkon/data"))
print("home =", home)

try:
    import yaml
    cfg = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
    model = cfg.get("model", {})
    print("model.default =", model.get("default"))
    print("model.provider =", model.get("provider"))
    for section in ("providers", "custom_providers"):
        data = cfg.get(section) or {}
        if isinstance(data, dict):
            for name, entry in data.items():
                if isinstance(entry, dict):
                    print(
                        f"{section}.{name}: api_key_set={bool(entry.get('api_key'))} "
                        f"api_key_env={entry.get('api_key_env')} base_url={entry.get('base_url')}"
                    )
except Exception as exc:
    print("config parse error:", exc)

env = home / ".env"
if env.exists():
    names = [
        line.split("=", 1)[0]
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines()
        if "=" in line and not line.strip().startswith("#")
    ]
    interesting = [
        n for n in names
        if any(tag in n.upper() for tag in ("DEEPSEEK", "KIMI", "GLM", "MINIMAX", "DASHSCOPE", "MOONSHOT"))
    ]
    print("env keys:", ", ".join(interesting) if interesting else "(none)")
else:
    print("no .env")

settings = home / "webui" / "settings.json"
if settings.exists():
    s = json.loads(settings.read_text(encoding="utf-8"))
    print("webui settings keys:", sorted(s.keys()))
    for key in ("model", "default_model", "provider", "providers"):
        if key in s:
            print(f"webui {key} =", json.dumps(s[key], ensure_ascii=False)[:300])

try:
    data = json.load(urllib.request.urlopen("http://127.0.0.1:8787/api/providers", timeout=10))
    providers = data.get("providers", data) if isinstance(data, dict) else data
    for p in providers:
        if p.get("has_key") or p.get("id") in (
            "deepseek", "kimi", "moonshot", "zai", "glm", "minimax", "minimax-cn", "dashscope"
        ):
            print(
                "provider:", p.get("id"),
                "has_key=", p.get("has_key"),
                "source=", p.get("key_source"),
                "configurable=", p.get("configurable"),
                "models=", p.get("models_total"),
            )
            if p.get("id") in ("deepseek", "zai", "minimax-cn"):
                print("  model ids:", [m.get("id") for m in (p.get("models") or [])])
except Exception as exc:
    print("api error:", exc)
