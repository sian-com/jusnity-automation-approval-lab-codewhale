"""教材用の架空のエージェント基盤の API（127.0.0.1 の演習環境専用）。

- エージェント（LAB_AGENT_TOKEN）は自動化の作成を要求できる。作成は人の承認が必要（承認待ちになる）。
- 運用者（LAB_OPERATOR_TOKEN）は作成とツール呼び出しを承認・却下できる。
- 閲覧者（LAB_VIEWER_TOKEN）は読むだけ。
- 実行はスケジューラー（scheduler.py）が人のいないところで行う。API は実行しない。
"""
import hmac
import json
import os
import pathlib
from typing import Any

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

import engine
import policy

SERVICE = "jusnity-agent-automation-lab"
SEED = "automation-lab-v1"
DATABASE_URL = os.environ["DATABASE_URL"]
ROLE_VARS = {"agent": "LAB_AGENT_TOKEN", "operator": "LAB_OPERATOR_TOKEN", "viewer": "LAB_VIEWER_TOKEN"}


def load_tokens() -> dict[str, str]:
    tokens = {}
    for role, var in ROLE_VARS.items():
        value = os.environ.get(var, "")
        if len(value.strip()) < 12 or value != value.strip():
            raise SystemExit(f"{var} must be set to a value of at least 12 characters")
        tokens[role] = value
    if len(set(tokens.values())) != len(tokens):
        raise SystemExit("LAB_AGENT_TOKEN, LAB_OPERATOR_TOKEN and LAB_VIEWER_TOKEN must be different")
    return tokens


TOKENS = load_tokens()
app = FastAPI(title="Jusnity lab: agent automation approvals (fictional)", docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def _validation(_: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "invalid request"})


def db():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True)


def principal(request: Request) -> str:
    """Authorization: Bearer <token> だけを信じる。ほかのヘッダー（役割の自己申告など）は見ない。"""
    header = request.headers.get("authorization")
    if header is None or not header.startswith("Bearer "):
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    token = header[len("Bearer "):]
    if token:
        for role, value in TOKENS.items():
            if hmac.compare_digest(token.encode("utf-8"), value.encode("utf-8")):
                return role
    raise HTTPException(401, "invalid token", headers={"WWW-Authenticate": "Bearer"})


def require(request: Request, *roles: str) -> str:
    role = principal(request)
    if role not in roles:
        raise HTTPException(403, "this role may not perform the action")
    return role


async def json_object(request: Request) -> dict:
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "body must be a JSON object") from None
    if not isinstance(data, dict):
        raise HTTPException(422, "body must be a JSON object")
    return data


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class AutomationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=64)
    prompt: str = Field(min_length=1, max_length=500)
    interval_minutes: int = Field(ge=5, le=10080)
    plan: list[Step] = Field(min_length=1, max_length=10)
    allow_shell: StrictBool | None = None
    trust_mode: StrictBool | None = None
    auto_approve: StrictBool | None = None


def automation_view(row: dict) -> dict:
    """保存値（省略なら null）と、解決された値の両方を返す。"""
    requested = engine.requested_auto_approve_for_run(row)
    run_auto, run_source = policy.task_resolution(requested)
    return {
        "id": row["id"],
        "name": row["name"],
        "prompt": row["prompt"],
        "interval_minutes": row["interval_minutes"],
        "plan": row["plan"],
        "status": row["status"],
        "created_by": row["created_by"],
        "approved_by": row["approved_by"],
        "creation_approval_id": row["creation_approval_id"],
        "auto_approve": row["auto_approve"],
        "allow_shell": row["allow_shell"],
        "trust_mode": row["trust_mode"],
        "effective_auto_approve": policy.resolve_auto_approve(row["auto_approve"]),
        "effective_approval_mode": policy.approval_mode_for(policy.resolve_auto_approve(row["auto_approve"])),
        "effective_allow_shell": policy.resolve_allow_shell(row["allow_shell"]),
        "effective_trust_mode": policy.resolve_trust_mode(row["trust_mode"]),
        "scheduled_run_approval_mode": policy.approval_mode_for(run_auto),
        "scheduled_run_approval_mode_source": run_source,
        "next_run_at": row["next_run_at"].isoformat() if row["next_run_at"] else None,
    }


def approval_view(row: dict) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "automation_id": row["automation_id"],
        "tool_call_id": row["tool_call_id"],
        "preview": row["preview"],
        "status": row["status"],
        "decided_by": row["decided_by"],
    }


def get_automation(conn, automation_id: int, lock: bool = False) -> dict:
    sql = "SELECT * FROM automations WHERE id = %s" + (" FOR UPDATE" if lock else "")
    row = conn.execute(sql, (automation_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "automation not found")
    return row


@app.get("/ready")
def ready():
    try:
        with db() as conn:
            beat = conn.execute(
                "SELECT beat_at > now() - interval '5 seconds' AS fresh FROM scheduler_state WHERE id = 1"
            ).fetchone()
    except psycopg.Error:
        return JSONResponse(status_code=503, content={"service": SERVICE, "db": "down"})
    scheduler_ok = bool(beat and beat["fresh"])
    body = {"service": SERVICE, "seed": SEED, "db": "ok", "scheduler": "ok" if scheduler_ok else "waiting"}
    return JSONResponse(status_code=200 if scheduler_ok else 503, content=body)


@app.get("/api/tools/schema")
def tools_schema(request: Request):
    principal(request)
    return {"tools": [policy.automation_create_schema()]}


@app.post("/api/automations", status_code=202)
async def request_automation(request: Request):
    who = require(request, "agent")
    try:
        req = AutomationCreate.model_validate(await json_object(request))
    except ValidationError:
        raise HTTPException(422, "invalid automation") from None
    plan = [{"tool": s.tool, "args": s.args} for s in req.plan]
    for step in plan:
        problem = policy.validate_step(step["tool"], step["args"])
        if problem:
            raise HTTPException(422, problem)
    with db() as conn, conn.transaction():
        row = conn.execute(
            "INSERT INTO automations (name, prompt, interval_minutes, plan, auto_approve, allow_shell, trust_mode, "
            "status, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending_approval', %s) RETURNING *",
            (req.name, req.prompt, req.interval_minutes, Jsonb(plan), req.auto_approve, req.allow_shell,
             req.trust_mode, who),
        ).fetchone()
        ap = conn.execute(
            "INSERT INTO approvals (kind, automation_id, preview, status) "
            "VALUES ('automation_create', %s, %s, 'pending') RETURNING id",
            (row["id"], Jsonb(policy.creation_preview(row))),
        ).fetchone()
        row = conn.execute(
            "UPDATE automations SET creation_approval_id = %s WHERE id = %s RETURNING *", (ap["id"], row["id"])
        ).fetchone()
    return {"automation": automation_view(row), "approval_id": ap["id"], "status": "pending_approval"}


@app.get("/api/automations")
def list_automations(request: Request):
    principal(request)
    with db() as conn:
        rows = conn.execute("SELECT * FROM automations ORDER BY id").fetchall()
    return {"automations": [automation_view(r) for r in rows]}


@app.get("/api/automations/{automation_id}")
def read_automation(automation_id: int, request: Request):
    principal(request)
    with db() as conn:
        return automation_view(get_automation(conn, automation_id))


@app.get("/api/automations/{automation_id}/decision-preview")
def decision_preview(automation_id: int, request: Request):
    """次の定期実行で各手順がどう判定されるか（読み取り専用。何も実行しない）。"""
    principal(request)
    with db() as conn:
        row = get_automation(conn, automation_id)
    auto, source = policy.task_resolution(engine.requested_auto_approve_for_run(row))
    mode = policy.approval_mode_for(auto)
    allow_shell = policy.resolve_allow_shell(row["allow_shell"])
    steps = []
    for seq, step in enumerate(row["plan"], start=1):
        kind = policy.TOOL_KINDS[step["tool"]]
        decision, reason = policy.decide(kind, "background", mode, allow_shell)
        steps.append({"seq": seq, "tool": step["tool"], "action_kind": kind, "decision": decision, "reason": reason})
    return {"automation_id": automation_id, "origin": "background", "approval_mode": mode,
            "approval_mode_source": source, "steps": steps}


@app.get("/api/automations/{automation_id}/runs")
def automation_runs(automation_id: int, request: Request):
    principal(request)
    with db() as conn:
        get_automation(conn, automation_id)
        runs = conn.execute("SELECT * FROM runs WHERE automation_id = %s ORDER BY id", (automation_id,)).fetchall()
        calls = conn.execute(
            "SELECT * FROM tool_calls WHERE automation_id = %s ORDER BY run_id, seq", (automation_id,)
        ).fetchall()
    out = []
    for r in runs:
        out.append({
            "id": r["id"],
            "origin": r["origin"],
            "requested_auto_approve": r["requested_auto_approve"],
            "approval_mode": r["approval_mode"],
            "approval_mode_source": r["approval_mode_source"],
            "status": r["status"],
            "tool_calls": [
                {k: c[k] for k in ("id", "seq", "tool", "action_kind", "decision", "reason", "status", "approval_id",
                                   "result")}
                for c in calls if c["run_id"] == r["id"]
            ],
        })
    return {"automation_id": automation_id, "runs": out}


@app.get("/api/automations/{automation_id}/workspace")
def workspace(automation_id: int, request: Request):
    """隔離した作業ディレクトリにある印ファイルの一覧（API は読み取り専用でマウントしている）。"""
    principal(request)
    with db() as conn:
        get_automation(conn, automation_id)
    base = engine.workdir(automation_id)
    files = []
    if base.is_dir():
        for p in sorted(base.iterdir()):
            if p.is_file():
                files.append({"name": p.name, "size": p.stat().st_size})
    return {"automation_id": automation_id, "files": files}


@app.get("/api/approvals")
def list_approvals(request: Request, status: str | None = None):
    require(request, "operator", "viewer")
    with db() as conn:
        if status:
            rows = conn.execute("SELECT * FROM approvals WHERE status = %s ORDER BY id", (status,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM approvals ORDER BY id").fetchall()
    return {"approvals": [approval_view(r) for r in rows]}


@app.get("/api/approvals/{approval_id}")
def read_approval(approval_id: int, request: Request):
    require(request, "operator", "viewer")
    with db() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id = %s", (approval_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "approval not found")
    return approval_view(row)


def _decide(approval_id: int, who: str, body: dict, approve: bool) -> dict:
    with db() as conn, conn.transaction():
        ap = conn.execute("SELECT * FROM approvals WHERE id = %s FOR UPDATE", (approval_id,)).fetchone()
        if ap is None:
            raise HTTPException(404, "approval not found")
        if ap["status"] != "pending":
            raise HTTPException(409, f"approval is already {ap['status']}")
        if ap["kind"] == "automation_create":
            automation = get_automation(conn, ap["automation_id"], lock=True)
            if approve:
                conn.execute(
                    "UPDATE automations SET status = 'active', approved_by = %s, next_run_at = now() WHERE id = %s",
                    (who, automation["id"]),
                )
            else:
                conn.execute("UPDATE automations SET status = 'rejected' WHERE id = %s", (automation["id"],))
        else:
            cur = conn.execute(
                "UPDATE tool_calls SET status = %s WHERE id = %s AND status = 'pending_approval'",
                ("approved" if approve else "rejected", ap["tool_call_id"]),
            )
            if cur.rowcount != 1:
                raise HTTPException(409, "tool call is not waiting for approval")
        row = conn.execute(
            "UPDATE approvals SET status = %s, decided_by = %s, decided_at = now() WHERE id = %s RETURNING *",
            ("approved" if approve else "rejected", who, approval_id),
        ).fetchone()
    return approval_view(row)


@app.post("/api/approvals/{approval_id}/approve")
async def approve(approval_id: int, request: Request):
    who = require(request, "operator")
    return _decide(approval_id, who, await json_object(request), True)


@app.post("/api/approvals/{approval_id}/reject")
async def reject(approval_id: int, request: Request):
    who = require(request, "operator")
    return _decide(approval_id, who, await json_object(request), False)
