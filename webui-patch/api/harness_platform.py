"""
ArKon Harness Runtime Management (M5a).

ArKon addition: read-only runtime status plus per-profile gateway lifecycle
control over the local ``hermes gateway`` CLI.

* ``GET  /api/harness/status``                        — WebUI runtime revision
  (drift guard) joined with every profile's gateway state.
* ``POST /api/harness/profiles/<name>/gateway/<action>`` — start | stop |
  restart the profile's gateway via the local CLI.

Auth and CSRF are enforced by the server dispatch before these handlers run,
so every request arriving here is already an authenticated browser request.

Status is composed from the existing agent_health primitives (never
reimplemented): ``gateway_lifecycle_capability`` for ownership, strict-PID
lookup plus ``gateway_state.json`` freshness for liveness. Lifecycle actions
are serialized per profile with a non-blocking lock so overlapping clicks get
409 instead of concurrent ``hermes gateway`` subprocesses.
"""

import contextlib
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from api.helpers import bad, j

_GATEWAY_ACTIONS = ("start", "stop", "restart")
_LIFECYCLE_TIMEOUT_S = 60.0

# Non-blocking single-flight per profile (mirrors routes._GATEWAY_ACTION_LOCK
# but scoped so different profiles never block each other).
_profile_locks: dict[str, threading.Lock] = {}
_profile_locks_guard = threading.Lock()


def _profile_lock(name: str) -> threading.Lock:
    with _profile_locks_guard:
        lock = _profile_locks.get(name)
        if lock is None:
            lock = threading.Lock()
            _profile_locks[name] = lock
        return lock


def _checked_at() -> str:
    return datetime.now(timezone.utc).isoformat()


def webui_runtime_payload() -> dict:
    """WebUI-embedded agent runtime revision + drift guard.

    ``_AGENT_REVISION`` is the git revision captured when the runtime was
    loaded; ``ensure_agent_runtime_current`` re-reads the checkout and raises
    ``AgentRuntimeChangedError`` when they diverge (WebUI restart required).
    """
    from api.agent_runtime import (
        AgentRuntimeChangedError,
        _AGENT_REVISION,
        ensure_agent_runtime_current,
    )

    revision = (str(_AGENT_REVISION) if _AGENT_REVISION else "")[:8] or None
    drift = False
    detail = None
    try:
        ensure_agent_runtime_current()
    except AgentRuntimeChangedError as exc:
        drift = True
        detail = str(exc)
    except Exception as exc:  # unreadable checkout: report, never 500
        detail = f"revision check failed: {exc}"
    return {
        "revision": revision,
        "runtime_drift": drift,
        "detail": detail,
        "checked_at": _checked_at(),
    }


def _profile_gateway_row(profile, gateway_status) -> dict:
    """One profile row: ownership + strict PID + state-file freshness."""
    from api.agent_health import (
        _read_gateway_runtime_status,
        _runtime_detail_subset,
        _runtime_status_is_fresh,
        gateway_lifecycle_capability,
        get_active_profile_gateway_running_pid,
    )

    name = str(profile.get("name") or "")
    home = str(profile.get("path") or "")
    capability = gateway_lifecycle_capability(profile=name)
    pid = get_active_profile_gateway_running_pid(profile=name)

    runtime_status = None
    try:
        runtime_status = _read_gateway_runtime_status(gateway_status, Path(home) / "gateway.pid")
    except Exception:
        runtime_status = None
    details = _runtime_detail_subset(runtime_status)
    fresh = _runtime_status_is_fresh(runtime_status)

    if not capability.get("managed"):
        state = "external"
    elif pid is not None:
        state = "running"
    elif isinstance(runtime_status, dict) and runtime_status.get("gateway_state") == "running":
        # Fresh state file without a readable PID = PID-namespace isolation
        # (#1879 cross-container); stale = last known running, liveness unknown.
        state = "running" if fresh else "stale"
    else:
        state = "stopped"

    return {
        "name": name,
        "is_active": bool(profile.get("is_active")),
        "is_default": bool(profile.get("is_default")),
        "state": state,
        "pid": pid,
        "fresh": bool(fresh),
        "managed": bool(capability.get("managed")),
        "managed_reason": capability.get("reason"),
        "start_command": capability.get("start_command"),
        "gateway_state": details.get("gateway_state"),
        "updated_at": details.get("updated_at"),
        "active_agents": details.get("active_agents"),
    }


def profiles_gateway_payload() -> list[dict]:
    from api.agent_health import _gateway_status_module
    from api.profiles import list_profiles_api

    profiles = list_profiles_api()
    gateway_status = _gateway_status_module()
    return [_profile_gateway_row(p, gateway_status) for p in profiles]


def harness_status(handler) -> None:
    """GET /api/harness/status — runtime payload + per-profile gateway rows."""
    from api.profiles import get_active_profile_name

    payload = {
        "runtime": webui_runtime_payload(),
        "profiles": [],
        "generated_at": _checked_at(),
    }
    try:
        payload["profiles"] = profiles_gateway_payload()
        payload["active_profile"] = str(get_active_profile_name() or "")
    except Exception as exc:
        return j(handler, {"error": f"harness status failed: {exc}", **payload}, status=500)
    return j(handler, payload)


def _wait_for_running(name: str, attempts: int = 8) -> bool:
    """Poll the profile's gateway state file for a confirmed running process.

    Used after the restart-fallback start below: the CLI's ``restart`` can exit
    non-zero on some platforms even when the daemon actually started, so the
    state file (not the exit code) decides success.
    """
    from api.agent_health import _gateway_status_module
    from api.profiles import get_hermes_home_for_profile

    for _ in range(attempts):
        time.sleep(1.0)
        try:
            row = _profile_gateway_row(
                {"name": name, "path": str(get_hermes_home_for_profile(name))},
                _gateway_status_module(),
            )
            if row["state"] == "running":
                return True
        except Exception:
            continue
    return False


def _drain_stream(stream) -> None:
    """Drain a subprocess stream until EOF (mirrors api.gateway_restart).

    A spawned gateway daemon inherits these pipe FDs; without a live reader
    the CLI can block on a full pipe, and once the parent closes its ends the
    daemon can die on the next write. A daemon drain thread keeps the pipes
    open and consumed for the CLI's whole lifetime.
    """
    try:
        while stream and stream.read(4096):
            pass
    except Exception:
        pass
    finally:
        try:
            if stream:
                stream.close()
        except Exception:
            pass


def _spawn_cli(cmd, cwd: Path, env: dict) -> subprocess.Popen:
    """Popen the gateway CLI with drained streams instead of capture_output."""
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for stream in (proc.stdout, proc.stderr):
        threading.Thread(target=_drain_stream, args=(stream,), daemon=True).start()
    return proc


def _run_profile_gateway_command(handler, name: str, action: str):
    """start/stop via the local ``hermes --profile <name> gateway <action>`` CLI.

    Mirrors routes._run_gateway_lifecycle_command with an explicit profile;
    CLI stdout/stderr is never echoed back (may contain paths/tokens).

    ``start`` fallback: deployments where the CLI refuses the service backend
    (e.g. containers detected as WSL without systemd) exit non-zero with a
    hint. ``restart`` daemonizes directly in both stopped and running states,
    so a refused start falls back to it and success is decided by the state
    file converging to a running process, not by the exit code.
    """
    from api import config as api_config

    agent_dir = getattr(api_config, "_AGENT_DIR", None)
    if not agent_dir:
        return j(handler, {"ok": False, "error": "Hermes agent checkout not found",
                           "action": action, "profile": name}, status=500)
    agent_dir = Path(agent_dir).expanduser().resolve()
    main_py = agent_dir / "hermes_cli" / "main.py"
    if not main_py.exists():
        return j(handler, {"ok": False, "error": "Hermes agent CLI entrypoint not found",
                           "action": action, "profile": name}, status=500)

    cmd = [str(getattr(api_config, "PYTHON_EXE", sys.executable)), str(main_py)]
    if name != "default":
        cmd.extend(["--profile", name])
    cmd.extend(["gateway", action])

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("BROWSER", "echo")
    try:
        proc = _spawn_cli(cmd, agent_dir, env)
        result_returncode = proc.wait(timeout=_LIFECYCLE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(Exception):
            proc.kill()
        return j(handler, {"ok": False,
                           "error": f"Gateway {action} timed out after {int(_LIFECYCLE_TIMEOUT_S)} seconds",
                           "action": action, "profile": name}, status=504)
    except FileNotFoundError as exc:
        return j(handler, {"ok": False, "error": f"gateway CLI launch failed: {exc}",
                           "action": action, "profile": name}, status=500)
    except Exception as exc:
        return j(handler, {"ok": False, "error": f"gateway {action} failed: {exc}",
                           "action": action, "profile": name}, status=500)

    if result_returncode != 0:
        if action == "start":
            # Reuse the proven restart helper instead of shelling out again:
            # it sets the profile's HERMES_HOME context and drains the
            # subprocess streams so the daemon survives the CLI's exit.
            from api.gateway_restart import restart_active_profile_gateway

            restart_result = restart_active_profile_gateway(profile=name)
            restart_status = str(restart_result.get("status"))
            if restart_status in ("completed", "in_progress"):
                if _wait_for_running(name, attempts=12):
                    return j(handler, {"ok": True, "action": action, "profile": name,
                                       "state": "completed", "via": "restart-fallback"})
                return j(handler, {"ok": False,
                                   "error": "gateway start refused by the CLI service backend and the restart fallback did not converge",
                                   "action": action, "profile": name}, status=500)
            return j(handler, {"ok": False, "action": action, "profile": name,
                               "error": f"gateway start fallback (restart) returned {restart_status}",
                               "restart": restart_result},
                     status=409 if restart_status == "busy" else 500)
        return j(handler, {"ok": False,
                           "error": f"gateway {action} exited with code {result_returncode}",
                           "action": action, "profile": name}, status=500)
    return j(handler, {"ok": True, "action": action, "profile": name, "state": "completed"})


def handle_lifecycle(handler, profile: str, action: str):
    """POST /api/harness/profiles/<name>/gateway/<start|stop|restart>."""
    from api.agent_health import (
        GATEWAY_EXTERNALLY_MANAGED_MESSAGE,
        gateway_lifecycle_capability,
    )
    from api.gateway_restart import restart_active_profile_gateway
    from api.profiles import _PROFILE_ID_RE, list_profiles_api

    name = str(profile or "").strip()
    action = str(action or "").strip().lower()
    if action not in _GATEWAY_ACTIONS:
        return bad(handler, "unsupported gateway action", 400)
    if not name or not _PROFILE_ID_RE.fullmatch(name):
        return bad(handler, "invalid profile name", 400)

    try:
        profiles = list_profiles_api()
    except Exception as exc:
        return j(handler, {"ok": False, "error": f"profile listing failed: {exc}"}, status=500)
    if not any(str(p.get("name") or "") == name for p in profiles):
        return bad(handler, f"profile '{name}' not found", 404)

    # Ownership policy before the lock and before any subprocess (#8391).
    capability = gateway_lifecycle_capability(profile=name)
    if not capability.get("managed"):
        return j(handler, {"ok": False, "error": GATEWAY_EXTERNALLY_MANAGED_MESSAGE,
                           "code": "gateway_externally_managed", "action": action,
                           "profile": name, "lifecycle": capability}, status=409)

    lock = _profile_lock(name)
    if not lock.acquire(blocking=False):
        return j(handler, {"ok": False,
                           "error": "Another gateway action is already in progress for this profile; try again shortly.",
                           "action": action, "profile": name}, status=409)
    try:
        if action == "restart":
            # Shared restart state machine: completed / in_progress / failed /
            # busy / external (its own global lock guards overlapping restarts).
            result = restart_active_profile_gateway(profile=name)
            status = {"completed": 200, "in_progress": 202, "failed": 500,
                      "busy": 409, "external": 409}.get(str(result.get("status")), 500)
            return j(handler, {"ok": status == 200 or status == 202,
                               "action": action, "profile": name, **result}, status=status)
        return _run_profile_gateway_command(handler, name, action)
    finally:
        lock.release()
