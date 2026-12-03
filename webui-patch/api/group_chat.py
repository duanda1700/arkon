"""
ArKon Group Chat (M7a/M7b/M7c/M8a) — WebUI access layer for Hermes Bot Mode hosted rooms.

Runs one in-process ``HostedRoomService`` per WebUI server (lazy singleton) on
the shared ``~/.hermes/state.db``. M7a: room management + user-driven group
chat (@mention). M7b: discussion orchestration bounds + settings. M7c: turn
execution loop — when ``ARKON_ROOM_EXECUTION`` is enabled the driver worker
supervisor runs and member turns execute through a minimal TUI-style server
adapter whose ``prompt.submit`` spawns a dedicated ``run_oneshot`` subprocess
per turn (HERMES_HOME points at the member's profile; each turn is independent
because the discussion prompt carries the room context delta). Without the
flag the tasks stay queued exactly like M7a.

Auth and CSRF are enforced by the server dispatch before these handlers run.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path

from api.helpers import bad, j, read_body

ROOM_ID_MAX = 128

# M7b: process-level discussion orchestration bounds. The core ships these as
# module constants; ArKon exposes them via env/config so a single deployment
# can tune the conversational budget without patching hermes-agent.
_DEFAULT_MAX_ROUNDS = 3      # hosted_room_discussion.MAX_DISCUSSION_ROUNDS
_DEFAULT_MAX_MESSAGES = 10   # hosted_room_discussion.MAX_DISCUSSION_MESSAGES


def _discussion_bounds() -> dict:
    """Effective discussion budget + whether it deviates from core defaults."""
    import gateway.hosted_room_discussion as discussion

    try:
        rounds = int(os.environ.get("ARKON_ROOM_MAX_ROUNDS", 0) or 0) or discussion.MAX_DISCUSSION_ROUNDS
        messages = int(os.environ.get("ARKON_ROOM_MAX_MESSAGES", 0) or 0) or discussion.MAX_DISCUSSION_MESSAGES
    except (TypeError, ValueError):
        rounds, messages = _DEFAULT_MAX_ROUNDS, _DEFAULT_MAX_MESSAGES
    rounds = max(1, min(rounds, 8))
    messages = max(2, min(messages, 40))
    return {
        "max_rounds": rounds,
        "max_messages": messages,
        "core_defaults": {
            "max_rounds": discussion.MAX_DISCUSSION_ROUNDS,
            "max_messages": discussion.MAX_DISCUSSION_MESSAGES,
        },
        "overridden": (rounds != discussion.MAX_DISCUSSION_ROUNDS
                       or messages != discussion.MAX_DISCUSSION_MESSAGES),
    }


def _apply_discussion_bounds() -> None:
    """Clamp the discussion module's round/message budget for this process."""
    import gateway.hosted_room_discussion as discussion

    bounds = _discussion_bounds()
    discussion.MAX_DISCUSSION_ROUNDS = bounds["max_rounds"]
    discussion.MAX_DISCUSSION_MESSAGES = bounds["max_messages"]


# ── M7c: member turn execution ──────────────────────────────────────────────
#
# The driver's InternalSessionRPC contract is served by HostedRoomServerRPC on
# top of a TUI-style ``server`` module: ``server._methods`` (JSON-envelope
# handlers) + ``server._sessions`` (records with running/_hosted_room_task/
# history_lock). The TUI's prompt.submit is deeply coupled to the websocket
# transport, so this adapter implements the same envelope contract with a
# one-shot subprocess per turn: ``hermes -z`` in this container routes through
# the gateway-backed launcher (container dispatch), but ``run_oneshot`` itself
# builds the AIAgent in-process — the bridge calls it directly, which keeps the
# gateway daemon out of the member turn path entirely.

# Bridge body executed by ``<venv python> -c``. Prompt travels via env to avoid
# argv quoting issues; stdout carries only the final response (run_oneshot
# redirects everything else internally). The configured ``model.default`` may be
# a provider-qualified string (``custom:<name>:<model>``); oneshot's
# config-sourced path does not split it, so the bridge resolves it through the
# same owner as CLI startup (model_switch.resolve_startup_model_route) and
# passes model/provider explicitly — otherwise resolution falls through to the
# OpenRouter fallback and dies with "No LLM provider configured".
_ONESHOT_BRIDGE_CODE = """import os, sys
prompt = os.environ.pop('ARKON_ONESHOT_PROMPT', '')
if not prompt:
    sys.stderr.write('arkon oneshot bridge: no prompt\\n')
    sys.exit(2)
from hermes_cli.config import load_config
from hermes_cli.oneshot import run_oneshot
cfg = load_config()
model_cfg = cfg.get('model') or {}
if isinstance(model_cfg, dict):
    default = str(model_cfg.get('default') or model_cfg.get('model') or '').strip()
else:
    default = str(model_cfg or '').strip()
model_arg, provider_arg = None, None
if default:
    try:
        from hermes_cli import model_switch as _ms
        route = _ms.resolve_startup_model_route(
            default, current_provider='auto',
            user_providers=cfg.get('providers'), custom_providers=cfg.get('custom_providers'))
        if route is not None:
            provider_arg, model_arg = route.provider, route.model
    except Exception:
        provider_arg, model_arg = None, default
sys.exit(run_oneshot(prompt, model=model_arg, provider=provider_arg))
"""


def _execution_enabled() -> bool:
    return os.environ.get("ARKON_ROOM_EXECUTION", "").strip().lower() in {"1", "true", "yes", "on"}


# ── M8a: heterogeneous member runtimes ──────────────────────────────────────
#
# Core's roster validation (hosted_room_discussion._validate_member) strips any
# field beyond member_id/profile/handle/display_name/target, so the per-member
# runtime choice cannot live in the room record. Instead it is persisted in a
# WebUI-owned sidecar JSON keyed by (room_id, member_id); ``profile`` remains a
# real local profile (core requires it for identity/persona), and the runtime
# only decides WHICH engine executes that member's turns. Core's driver
# contract is engine-agnostic: prompt.submit in, terminal receipt out.

_CLI_RUNTIMES = {
    "cli:qwen": {
        "label": "QwenCode",
        "bin": "qwen",
        # -p <prompt> is prepended at spawn; --auth-type openai is REQUIRED for
        # env-var auth (otherwise the CLI refuses non-interactive mode);
        # --yolo auto-approves tool calls inside the per-member sandboxed
        # workspace (non-interactive mode has no approval prompt available).
        "base_args": ["--auth-type", "openai", "--output-format", "text", "--yolo"],
    },
}

_RUNTIMES_LOCK = threading.Lock()


def _cli_runtime_available(spec: dict) -> bool:
    return shutil.which(spec["bin"]) is not None


def member_runtimes() -> list[dict]:
    """Runtime candidates for the create-room form (availability-checked)."""
    rows = [{"id": "hermes", "label": "Hermes", "available": True}]
    for rid, spec in _CLI_RUNTIMES.items():
        rows.append({"id": rid, "label": spec["label"], "available": _cli_runtime_available(spec)})
    return rows


def _runtime_sidecar_path() -> Path:
    from hermes_constants import get_hermes_home

    return Path(get_hermes_home()) / "arkon_member_runtimes.json"


def _load_runtime_map() -> dict:
    try:
        data = json.loads(_runtime_sidecar_path().read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_runtime_map(mapping: dict) -> None:
    path = _runtime_sidecar_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")


def set_room_runtimes(room_id: str, runtime_by_member: dict) -> None:
    """Persist the non-hermes runtime selection for one room (or clear it)."""
    room_map = {
        str(mid): str(rid) for mid, rid in (runtime_by_member or {}).items()
        if rid and rid != "hermes" and rid in _CLI_RUNTIMES}
    with _RUNTIMES_LOCK:
        mapping = _load_runtime_map()
        if room_map:
            mapping[str(room_id)] = room_map
        else:
            mapping.pop(str(room_id), None)
        _save_runtime_map(mapping)


def member_runtime(room_id: str, member_id: str) -> str:
    """Effective runtime for one member; unknown/missing entries fall back to hermes."""
    room_map = _load_runtime_map().get(str(room_id)) or {}
    rid = str(room_map.get(str(member_id) or "") or "hermes")
    return rid if rid == "hermes" or rid in _CLI_RUNTIMES else "hermes"


def _hermes_agent_root() -> str:
    """Root of the hermes-agent tree the WebUI process itself imports from."""
    import gateway

    return str(Path(gateway.__file__).resolve().parent.parent)


def _turn_env(profile: str, prompt: str) -> dict | None:
    """Subprocess env for one member turn; None when the profile home is absent."""
    from hermes_constants import get_hermes_home

    root = Path(get_hermes_home())
    home = root / "profiles" / profile
    if not home.is_dir():
        return None
    env = os.environ.copy()
    env["HERMES_HOME"] = str(home)
    env["ARKON_ONESHOT_PROMPT"] = prompt
    agent_root = _hermes_agent_root()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{agent_root}{os.pathsep}{existing}" if existing else agent_root
    return env


def _member_workspace(profile: str) -> Path:
    """Per-member CLI working directory (created lazily)."""
    root = Path(os.environ.get("HERMES_WEBUI_DEFAULT_WORKSPACE", "/workspace"))
    cwd = root / "members" / profile
    cwd.mkdir(parents=True, exist_ok=True)
    return cwd


def _qwen_env(profile_home: Path) -> dict:
    """QwenCode env: HOME isolates ~/.qwen per member; OpenAI-compatible auth.
    CI/NO_COLOR keep stdout to the bare response text."""
    env = os.environ.copy()
    env["HOME"] = str(profile_home)
    env.setdefault("CI", "1")
    env.setdefault("NO_COLOR", "1")
    env["OPENAI_BASE_URL"] = os.environ.get(
        "ARKON_QWEN_BASE_URL", "http://host.docker.internal:8000/v1")
    env["OPENAI_API_KEY"] = os.environ.get("ARKON_QWEN_API_KEY", "sk-vllm-placeholder")
    return env


def _proc_receipt(record: dict, proc: subprocess.Popen, out, err) -> dict:
    """Shared terminal receipt for a finished turn subprocess."""
    with record["_lock"]:
        cancelled = bool(record.get("_cancel_requested"))
    if cancelled:
        return {"status": "cancelled"}
    if proc.returncode == 0 and (out or "").strip():
        return {"status": "settled", "text": out.strip()}
    detail = (err or "").strip().splitlines()
    tail = detail[-1] if detail else ""
    return {"status": "failed",
            "error": tail or f"runtime exited with {proc.returncode}"}


def _run_member_turn(record: dict, runtime: str, profile: str, prompt: str, on_terminal) -> None:
    """One member turn in a dedicated subprocess; commit the terminal receipt."""
    try:
        if runtime == "hermes":
            env = _turn_env(profile, prompt)
            if env is None:
                receipt = {"status": "failed", "error": f"profile home is missing: {profile}"}
            else:
                proc = subprocess.Popen(
                    [sys.executable, "-c", _ONESHOT_BRIDGE_CODE],
                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
                with record["_lock"]:
                    record["_process"] = proc
                out, err = proc.communicate()
                receipt = _proc_receipt(record, proc, out, err)
        else:
            spec = _CLI_RUNTIMES.get(runtime)
            if spec is None:
                receipt = {"status": "failed", "error": f"unknown runtime: {runtime}"}
            elif not _cli_runtime_available(spec):
                receipt = {"status": "failed", "error": f"runtime not installed: {spec['label']}"}
            else:
                from hermes_constants import get_hermes_home

                profile_home = Path(get_hermes_home()) / "profiles" / profile
                if not profile_home.is_dir():
                    receipt = {"status": "failed", "error": f"profile home is missing: {profile}"}
                else:
                    args = [spec["bin"], "-p", prompt, *spec["base_args"]]
                    model = os.environ.get("ARKON_QWEN_MODEL", "").strip()
                    if model:
                        args += ["--model", model]
                    proc = subprocess.Popen(
                        args, cwd=_member_workspace(profile), env=_qwen_env(profile_home),
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
                    with record["_lock"]:
                        record["_process"] = proc
                    out, err = proc.communicate()
                    receipt = _proc_receipt(record, proc, out, err)
    except Exception as exc:  # spawn/OSError: a proven pre-submit failure
        receipt = {"status": "failed", "error": str(exc)}
    finally:
        with record["_lock"]:
            record["running"] = False
            record["_hosted_room_task"] = None
            record["_process"] = None
    with contextlib.suppress(Exception):
        on_terminal(receipt)


def _build_room_server_stub() -> types.SimpleNamespace:
    """TUI-style server stub satisfying HostedRoomServerRPC's expectations."""
    server = types.SimpleNamespace(
        _methods={}, _sessions={}, _sessions_lock=threading.Lock())

    def _record(session_id: str) -> dict | None:
        with server._sessions_lock:
            if session_id in server._sessions:
                return server._sessions[session_id]
            return next(
                (rec for rec in server._sessions.values()
                 if str(rec.get("session_key") or "") == session_id), None)

    def _public_row(rec: dict) -> dict:
        return {
            "id": rec["session_id"], "resolved_id": rec["session_id"],
            "title": rec["title"], "profile": rec["profile"],
        }

    def session_list(_request_id: str, params: dict) -> dict:
        profile, title = params.get("profile"), params.get("title")
        with server._sessions_lock:
            rows = [
                _public_row(rec) for rec in server._sessions.values()
                if rec.get("profile") == profile and rec.get("title") == title]
        return {"result": {"sessions": rows}}

    def session_create(_request_id: str, params: dict) -> dict:
        profile = str(params.get("profile") or "")
        title = str(params.get("title") or "")
        session_id = f"botroom-{uuid.uuid4().hex[:16]}"
        record = {
            "session_id": session_id, "session_key": session_id,
            "profile": profile, "title": title,
            "running": False, "_hosted_room_task": None,
            "history_lock": threading.Lock(), "_process": None,
            "_cancel_requested": False, "_lock": threading.Lock(),
        }
        with server._sessions_lock:
            server._sessions[session_id] = record
        return {"result": {"session_id": session_id, "title": title, "profile": profile}}

    def session_resume(_request_id: str, params: dict) -> dict:
        rec = _record(str(params.get("session_id") or ""))
        if rec is None:
            return {"error": {"code": 40404, "message": "session not found"}}
        return {"result": {
            "session_id": rec["session_id"], "title": rec["title"],
            "profile": rec["profile"]}}

    def prompt_submit(_request_id: str, params: dict) -> dict:
        rec = _record(str(params.get("session_id") or ""))
        if rec is None:
            # Not admitted: the driver requeues + defers instead of failing the task.
            return {"error": {"code": 40404, "message": "session not found"}}
        task = params.get("_hosted_task")
        on_terminal = params.get("_hosted_terminal_callback")
        text = str(params.get("text") or "")
        if not isinstance(task, dict) or not callable(on_terminal) or not text.strip():
            return {"error": {"code": 40004, "message": "malformed hosted turn submission"}}
        profile = str(params.get("profile") or rec["profile"])
        room_id = str(task.get("room_id") or "")
        member_id = str(task.get("member_id") or profile)
        runtime = member_runtime(room_id, member_id)
        marker = {"task_id": task.get("task_id"),
                  "execution_generation": task.get("execution_generation")}
        with rec["_lock"]:
            if rec.get("running"):
                return {"error": {"code": 40909, "message": "session is busy"}}
            rec["running"] = True
            rec["_hosted_room_task"] = marker
            rec["_cancel_requested"] = False
        threading.Thread(
            target=_run_member_turn, args=(rec, runtime, profile, text, on_terminal),
            name=f"arkon-room-turn-{marker['task_id']}", daemon=True).start()
        return {"result": {"accepted": True, "session_id": rec["session_id"]}}

    def session_history(_request_id: str, _params: dict) -> dict:
        # The terminal callback is the durable source of truth; history is only
        # the driver's recovery fallback, which empty messages disable safely.
        return {"result": {"messages": []}}

    def approval_respond(_request_id: str, _params: dict) -> dict:
        return {"error": {"code": 40404, "message": "no pending approval"}}

    def session_interrupt(_request_id: str, params: dict) -> dict:
        rec = _record(str(params.get("session_id") or ""))
        expected = str(params.get("expected_hosted_task_id") or "")
        if rec is None:
            return {"result": {}}
        proc = None
        with rec["_lock"]:
            task = rec.get("_hosted_room_task")
            if task is not None and str(task.get("task_id") or "") == expected:
                rec["_cancel_requested"] = True
                proc = rec.get("_process")
                if proc is not None:
                    with contextlib.suppress(Exception):
                        proc.terminate()
        if proc is None:
            # No live subprocess for that task: unacknowledged, so the driver
            # falls through to its deadline/stop fences instead of a false ack.
            return {"result": {}}
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)
        with contextlib.suppress(Exception):
            proc.kill()
        return {"result": {"interrupted": True}}

    server._methods.update({
        "session.list": session_list,
        "session.create": session_create,
        "session.resume": session_resume,
        "prompt.submit": prompt_submit,
        "session.history": session_history,
        "approval.respond": approval_respond,
        "session.interrupt": session_interrupt,
    })
    return server


_service = None
_service_lock = threading.Lock()


def _get_service():
    """Lazy singleton. The service constructor is cheap (no threads)."""
    global _service
    with _service_lock:
        if _service is None:
            from gateway import hosted_rooms
            from tui_gateway.hosted_room_service import HostedRoomService

            server = _build_room_server_stub()
            _apply_discussion_bounds()
            _service = HostedRoomService(server, db_path=hosted_rooms.default_db_path())
            # M7c: the driver worker loop only runs when execution is enabled;
            # otherwise queued tasks are surfaced read-only via /tasks.
            if _execution_enabled():
                _service.start()
        return _service


def rooms_overview() -> dict:
    """Aggregate hosted-room stats for the M6b collaboration overview."""
    from gateway import hosted_room_driver as driver
    from gateway import hosted_rooms

    service = _get_service()
    rooms = hosted_rooms.list_rooms(service.db_path)
    active_discussions = 0
    queued = 0
    for room in rooms:
        room_id = str(room.get("room_id") or "")
        try:
            if service.status(room_id):
                active_discussions += 1
        except Exception:
            pass
        for status in ("queued", "running"):
            try:
                queued += sum(1 for _ in driver.list_tasks(service.db_path, room_id=room_id, status=status))
            except Exception:
                continue
    return {
        "rooms": len(rooms),
        "active_discussions": active_discussions,
        "queued_turns": queued,
        "bounds": _discussion_bounds(),
    }


def _run(fn):
    """Entry wrapper: map core hosted-room exceptions to JSON error responses."""
    def wrapper(handler, *args, **kwargs):
        try:
            return fn(handler, *args, **kwargs)
        except _GroupChatError as exc:
            return bad(handler, str(exc), status=exc.status)
        except Exception as exc:
            name = type(exc).__name__
            if name == "RoomNotFoundError":
                return bad(handler, str(exc), status=404)
            if name in ("DiscussionValidationError", "ValueError"):
                return bad(handler, str(exc), status=400)
            if name in ("AuthorityConflictError", "EventCursorConflictError", "RoomConflictError"):
                return bad(handler, str(exc), status=409)
            return bad(handler, f"group chat service error: {exc}", status=500)
    return wrapper


# ── payload helpers ──

def _profile_rows(handler):
    """Member candidates: WebUI profile listing joined with local_profiles."""
    service = _get_service()
    local = set(service.local_profiles())
    from api.profiles import list_profiles_api

    rows = []
    for p in list_profiles_api():
        name = str(p.get("name") or "")
        rows.append({
            "name": name,
            "eligible": name in local,
            "handle": name,  # default mention handle; editable in the UI
            "is_active": p.get("is_active"),
        })
    return j(handler, {"profiles": rows, "runtimes": member_runtimes(),
                       "roster_bounds": {"min": 2, "max": 6}})


def _room_summary(service, room) -> dict:
    from gateway import hosted_rooms

    room_id = str(room.get("room_id") or "")
    members = room.get("members") or []
    runtime_map = _load_runtime_map().get(room_id) or {}
    return {
        "room_id": room_id,
        "name": room.get("name"),
        "latest_seq": room.get("latest_seq"),
        "updated_at": room.get("updated_at"),
        "members": [
            {
                "member_id": m.get("member_id"),
                "profile": m.get("profile"),
                "handle": m.get("handle"),
                "display_name": m.get("display_name"),
                "runtime": runtime_map.get(str(m.get("member_id") or ""), "hermes"),
            } for m in members if isinstance(m, dict)
        ],
        "working": None,
    }


@_run
def group_settings(handler):
    """GET /api/group-chat/settings — effective discussion budget + execution state."""
    payload = _discussion_bounds()
    payload["execution"] = {
        "enabled": _execution_enabled(),
        "worker_running": bool(_service.runtime.status().get("running")) if _service else False,
    }
    return j(handler, payload)


@_run
def group_profiles(handler):
    return _profile_rows(handler)


@_run
def group_rooms(handler):
    """GET /api/group-chat/rooms — room list with member rosters."""
    from gateway import hosted_rooms

    service = _get_service()
    rooms = hosted_rooms.list_rooms(service.db_path)
    out = []
    for room in rooms:
        summary = _room_summary(service, room)
        try:
            status = service.status(summary["room_id"])
            if isinstance(status, dict):
                summary["working"] = bool(status.get("working"))
        except Exception:
            pass
        out.append(summary)
    return j(handler, {"rooms": out})


@_run
def group_create_room(handler):
    """POST /api/group-chat/rooms — {name, members: [{member_id, profile, handle?, display_name?}]}."""
    service = _get_service()
    body = {}
    with contextlib.suppress(Exception):
        body = read_body(handler) or {}
    name = str(body.get("name") or "").strip() or "Group Chat"
    members = body.get("members")
    if not isinstance(members, list) or len(members) < 2:
        return bad(handler, "members must be a list of at least 2 profiles")
    room_id = str(body.get("room_id") or "").strip() or ("room-" + uuid.uuid4().hex[:12])
    if len(room_id) > ROOM_ID_MAX:
        return bad(handler, "room_id too long")
    # member_id defaults to its handle; handle defaults to member_id. The
    # optional per-member ``runtime`` never reaches core (roster validation
    # strips it); it is persisted in the WebUI sidecar after the room exists.
    normalized = []
    runtime_sel = {}
    for m in members:
        if not isinstance(m, dict):
            return bad(handler, "each member must be an object")
        profile = str(m.get("profile") or "").strip()
        if not profile:
            return bad(handler, "each member needs a profile")
        mid = str(m.get("member_id") or "").strip() or profile
        runtime = str(m.get("runtime") or "").strip() or "hermes"
        if runtime != "hermes":
            spec = _CLI_RUNTIMES.get(runtime)
            if spec is None:
                return bad(handler, f"unknown runtime: {runtime}")
            if not _cli_runtime_available(spec):
                return bad(handler, f"runtime not installed: {spec['label']}")
        item = {"member_id": mid, "profile": profile, "handle": str(m.get("handle") or "").strip() or mid}
        if m.get("display_name"):
            item["display_name"] = str(m["display_name"])
        normalized.append(item)
        runtime_sel[mid] = runtime
        # Runtime resolution falls back to the profile name when a task's
        # member_id is absent; index that alias too for rooms where the
        # member_id was customized away from the profile name.
        if profile != mid:
            runtime_sel[profile] = runtime
    room = service.create_room(room_id=room_id, name=name, members=normalized)
    set_room_runtimes(room_id, runtime_sel)
    return j(handler, {"room": _room_summary(service, room)}, status=201)


@_run
def group_events(handler, room_id: str, parsed):
    """GET /api/group-chat/rooms/<id>/events?since=<seq>&limit=<n>."""
    from gateway import hosted_rooms
    from urllib.parse import parse_qs

    service = _get_service()
    query = parse_qs(parsed.query or "")
    try:
        since = int((query.get("since") or ["0"])[0] or 0)
    except (TypeError, ValueError):
        since = 0
    try:
        limit = int((query.get("limit") or ["200"])[0] or 200)
    except (TypeError, ValueError):
        limit = 200
    limit = min(max(limit, 1), hosted_rooms.MAX_LOG_LIMIT)
    page = hosted_rooms.read_events(
        service.db_path, room_id=room_id, since_seq=since, limit=limit)
    return j(handler, page)


@_run
def group_send(handler, room_id: str):
    """POST /api/group-chat/rooms/<id>/messages — {text, thread_id?}."""
    service = _get_service()
    body = {}
    with contextlib.suppress(Exception):
        body = read_body(handler) or {}
    text = str(body.get("text") or "")
    if not text.strip():
        return bad(handler, "text is required")
    thread_id = str(body.get("thread_id") or "").strip() or "main"
    event = service.send(
        room_id=room_id, event_id="user-" + uuid.uuid4().hex[:12],
        payload={"text": text, "thread_id": thread_id})
    return j(handler, {"event": event}, status=201)


@_run
def group_tasks(handler, room_id: str):
    """GET /api/group-chat/rooms/<id>/tasks — driver task queue states."""
    from gateway import hosted_room_driver as driver

    service = _get_service()
    out, errors = [], []
    for status in ("queued", "running", "stopping", "settled", "deferred", "failed"):
        try:
            for task in driver.list_tasks(service.db_path, room_id=room_id, status=status):
                identity = task.get("identity")
                payload = task.get("payload") or {}
                out.append({
                    "task_id": getattr(identity, "task_id", None),
                    "member_id": payload.get("target_member_id") if isinstance(payload, dict) else None,
                    "profile": payload.get("target_profile") if isinstance(payload, dict) else None,
                    "status": status,
                    "source_event_seq": payload.get("source_event_seq") if isinstance(payload, dict) else None,
                    "created_at": task.get("created_at"),
                })
        except Exception as exc:
            errors.append(f"{status}: {type(exc).__name__}: {exc}")
    return j(handler, {"tasks": out, "errors": errors, "db_path": str(service.db_path)})


@_run
def group_stop(handler, room_id: str):
    """POST /api/group-chat/rooms/<id>/stop — request room stop + cancel tasks."""
    service = _get_service()
    cancelled = service.stop_room(room_id, cancel_id="stop-" + uuid.uuid4().hex[:8])
    return j(handler, {"ok": True, "room_id": room_id, "cancelled": cancelled})


@_run
def group_delete(handler, room_id: str):
    """POST /api/group-chat/rooms/<id>/delete — disband (tombstoned 90d)."""
    from gateway import hosted_rooms

    service = _get_service()
    gateway_id, epoch = service._owned_authority(room_id)
    hosted_rooms.disband_room(
        service.db_path, room_id=room_id,
        expected_gateway_id=gateway_id, expected_epoch=epoch)
    set_room_runtimes(room_id, {})
    return j(handler, {"ok": True, "room_id": room_id})


def proxy_get(handler, parsed):
    """Route map for GET /api/group-chat/*."""
    path = parsed.path
    if path == "/api/group-chat/settings":
        return group_settings(handler)
    if path == "/api/group-chat/profiles":
        return group_profiles(handler)
    if path == "/api/group-chat/rooms":
        return group_rooms(handler)
    if path.startswith("/api/group-chat/rooms/"):
        rest = path[len("/api/group-chat/rooms/"):]
        parts = rest.split("/", 1)
        room_id = parts[0] if parts else ""
        if len(parts) == 2 and parts[1] == "events":
            return group_events(handler, room_id, parsed)
        if len(parts) == 2 and parts[1] == "tasks":
            return group_tasks(handler, room_id)
    return bad(handler, "unsupported group-chat endpoint", 404)


def proxy_post(handler, parsed):
    """Route map for POST /api/group-chat/*."""
    path = parsed.path
    if path == "/api/group-chat/rooms":
        return group_create_room(handler)
    if path.startswith("/api/group-chat/rooms/"):
        rest = path[len("/api/group-chat/rooms/"):]
        parts = rest.split("/", 1)
        room_id = parts[0] if parts else ""
        if len(parts) == 2 and parts[1] == "messages":
            return group_send(handler, room_id)
        if len(parts) == 2 and parts[1] == "stop":
            return group_stop(handler, room_id)
        if len(parts) == 2 and parts[1] == "delete":
            return group_delete(handler, room_id)
    return bad(handler, "unsupported group-chat endpoint", 404)
