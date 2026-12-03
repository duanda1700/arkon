"""
ArKon Multi-Agent Collaboration Panel (M6b).

ArKon addition: aggregate the async delegation chain (Hermes ``delegate_task``
with ``background=true``) for the WebUI collaboration panel.

* ``GET  /api/collab/status``                    — delegation tree joined with
  parent/child sessions from the read-only agent ``state.db``.
* ``POST /api/collab/delegations/<id>/stop``     — platform-level interrupt of
  one delegation's owning session (same-process executor, uses the core
  ``async_delegation.interrupt_for_session`` primitive).

Auth and CSRF are enforced by the server dispatch before these handlers run,
so every request arriving here is already an authenticated browser request.

Data sources (never duplicated):
* ``async_delegations`` table — dispatch/completion state machine written by
  ``tools/async_delegation.py``.
* ``sessions`` table — parent/child titles, profiles, token usage; children
  are the ``platform=subagent`` rows sharing ``parent_session_id``.
"""

import contextlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from api.helpers import bad, j

_DELEGATION_TABLE = "async_delegations"
_LIMIT = 200
# Mirror of async_delegation._ACTIVE_STATES (+ finalizing), for overview counts.
_ACTIVE_STATES = {"running", "finalizing", "stalling"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json(raw) -> any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _state_db_path() -> str:
    from api.profiles import get_hermes_home_for_profile

    return str(Path(get_hermes_home_for_profile(None)) / "state.db")


def _open_readonly():
    from api.agent_sessions import open_state_db_readonly

    return open_state_db_readonly(Path(_state_db_path()))


def _result_summary(result_json) -> list[str]:
    """Flatten result_json ({"results": [{"summary": ...}, ...]}) to short lines."""
    data = _load_json(result_json)
    if not isinstance(data, dict):
        return []
    out = []
    for item in data.get("results") or []:
        if isinstance(item, dict):
            text = str(item.get("summary") or item.get("error") or "").strip()
            if text:
                out.append(text[:200])
    return out


def _delegation_tasks(task_json) -> list[dict]:
    """task_json → compact targets. Two shapes exist:
    * dispatch params (actual): ``{"goal"/"goals": [...], "is_batch": ...}`` —
      no per-task profile; the routed profile shows up on the child session's
      ``profile_name`` (surfaced via the children column).
    * legacy/task-array shape: ``{"tasks": [{"goal", "profile"}, ...]}``."""
    data = _load_json(task_json)
    if not isinstance(data, dict):
        return []
    tasks = data.get("tasks")
    if isinstance(tasks, list) and tasks:
        targets = []
        for task in tasks:
            if isinstance(task, dict):
                targets.append({
                    "goal": str(task.get("goal") or "")[:300],
                    "profile": str(task.get("profile") or "").strip() or None,
                })
        return targets
    goals = data.get("goals")
    if not isinstance(goals, list) or not goals:
        goals = [data["goal"]] if data.get("goal") else []
    return [{"goal": str(g or "")[:300], "profile": None} for g in goals if g]


def _sessions_by_ids(conn, ids: set[str]) -> dict[str, dict]:
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT id, title, display_name, profile_name, model, input_tokens, output_tokens, "
        "estimated_cost_usd, message_count, started_at, ended_at, last_activity_at "
        f"FROM sessions WHERE id IN ({placeholders})",
        list(ids),
    ).fetchall()
    out = {}
    for (sid, title, display_name, profile_name, model, tin, tout, cost,
         messages, started_at, ended_at, last_activity_at) in rows:
        out[sid] = {
            "session_id": sid,
            "title": str(title or display_name or sid)[:120],
            "profile": profile_name,
            "model": model,
            "input_tokens": tin,
            "output_tokens": tout,
            "cost_usd": cost,
            "message_count": messages,
            "ended_at": ended_at,
            "last_activity_at": last_activity_at,
        }
    return out


def _child_sessions(conn, parent_ids: set[str]) -> dict[str, list[dict]]:
    """platform=subagent children grouped by their parent_session_id."""
    if not parent_ids:
        return {}
    placeholders = ",".join("?" for _ in parent_ids)
    rows = conn.execute(
        "SELECT id, title, display_name, profile_name, model, input_tokens, output_tokens, "
        "estimated_cost_usd, message_count, started_at, ended_at, last_activity_at, parent_session_id "
        f"FROM sessions WHERE parent_session_id IN ({placeholders}) ORDER BY started_at",
        list(parent_ids),
    ).fetchall()
    out: dict[str, list[dict]] = {}
    for (sid, title, display_name, profile_name, model, tin, tout, cost,
         messages, started_at, ended_at, last_activity_at, parent) in rows:
        out.setdefault(parent, []).append({
            "session_id": sid,
            "title": str(title or display_name or sid)[:120],
            "profile": profile_name,
            "model": model,
            "input_tokens": tin,
            "output_tokens": tout,
            "cost_usd": cost,
            "message_count": messages,
            "ended_at": ended_at,
            "last_activity_at": last_activity_at,
        })
    return out


def _delegation_rows(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT delegation_id, origin_session, origin_ui_session_id, parent_session_id, state, "
        "dispatched_at, completed_at, updated_at, result_json, delivery_state, task_json, origin_session_id "
        f"FROM {_DELEGATION_TABLE} ORDER BY dispatched_at DESC LIMIT {_LIMIT}"
    ).fetchall()
    parent_ids = {str(r[3] or r[11] or "") for r in rows} - {""}
    parents = _sessions_by_ids(conn, parent_ids)
    children = _child_sessions(conn, parent_ids)

    out = []
    for (delegation_id, origin_session, origin_ui, parent_sid, state,
         dispatched_at, completed_at, updated_at, result_json, delivery_state,
         task_json, origin_sid) in rows:
        parent_key = str(parent_sid or origin_sid or "")
        duration = None
        if isinstance(dispatched_at, (int, float)) and isinstance(completed_at, (int, float)):
            duration = round(completed_at - dispatched_at, 1)
        out.append({
            "delegation_id": delegation_id,
            "state": state,
            "active": state in _ACTIVE_STATES,
            "delivery_state": delivery_state,
            "dispatched_at": dispatched_at,
            "completed_at": completed_at,
            "updated_at": updated_at,
            "duration_seconds": duration,
            "parent": parents.get(parent_key) or {"session_id": parent_key, "title": parent_key or "(unknown)"},
            "targets": _delegation_tasks(task_json),
            "result_summaries": _result_summary(result_json),
            "children": children.get(parent_key) or [],
        })
    return out


def collab_status(handler) -> None:
    """GET /api/collab/status — delegation chain + hosted-room overview."""
    try:
        conn = _open_readonly()
    except Exception as exc:
        return j(handler, {"error": f"state.db unavailable: {exc}", "delegations": []}, status=500)
    try:
        delegations = _delegation_rows(conn)
    except sqlite3.Error as exc:
        return j(handler, {"error": f"delegation query failed: {exc}", "delegations": []}, status=500)
    finally:
        with contextlib.suppress(Exception):
            conn.close()

    # M7b: hosted-room (group chat) aggregates; best-effort so the delegation
    # panel stays usable when the group-chat subsystem hiccups.
    rooms_overview = None
    try:
        from api.group_chat import rooms_overview

        rooms_overview = rooms_overview()
    except Exception as exc:
        rooms_overview = {"error": str(exc)}

    active = sum(1 for d in delegations if d["active"])
    total_tokens = 0
    for d in delegations:
        for s in ([d["parent"]] if d["parent"].get("session_id") else []) + d["children"]:
            total_tokens += (s.get("input_tokens") or 0) + (s.get("output_tokens") or 0)
    return j(handler, {
        "overview": {
            "total": len(delegations),
            "active": active,
            "active_states": sorted(_ACTIVE_STATES),
            "rooms": rooms_overview,
        },
        "delegations": delegations,
        "generated_at": _utc_now(),
    })


def collab_stop(handler, delegation_id: str) -> None:
    """POST /api/collab/delegations/<id>/stop — interrupt the owning session's running delegation(s)."""
    from tools.async_delegation import interrupt_for_session

    did = str(delegation_id or "").strip()
    if not did:
        return bad(handler, "delegation_id is required", 400)
    try:
        conn = _open_readonly()
    except Exception as exc:
        return j(handler, {"ok": False, "error": f"state.db unavailable: {exc}"}, status=500)
    try:
        row = conn.execute(
            f"SELECT parent_session_id, origin_session_id, origin_session, state FROM {_DELEGATION_TABLE} "
            "WHERE delegation_id = ?",
            (did,),
        ).fetchone()
    except sqlite3.Error as exc:
        return j(handler, {"ok": False, "error": f"delegation query failed: {exc}"}, status=500)
    finally:
        with contextlib.suppress(Exception):
            conn.close()
    if row is None:
        return bad(handler, f"delegation '{did}' not found", 404)
    parent_sid, origin_sid, origin_key, state = (str(x or "") for x in row)
    if state not in _ACTIVE_STATES:
        return j(handler, {"ok": False, "error": f"delegation '{did}' is not active (state={state})"}, status=409)

    interrupted = interrupt_for_session(
        session_key=origin_key,
        parent_session_id=parent_sid or origin_sid,
        reason="webui_collab_manual_stop",
    )
    if interrupted:
        return j(handler, {"ok": True, "delegation_id": did, "interrupted": interrupted,
                           "note": "stop requested at the next iteration boundary; partial result still delivered"})
    return j(handler, {"ok": False,
                       "error": "no live executor matched in this WebUI process (delegation may belong to another owner, e.g. CLI)",
                       "delegation_id": did}, status=409)
