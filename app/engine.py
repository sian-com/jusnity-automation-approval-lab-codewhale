"""定期実行の投入と、模擬ツールの実行（スケジューラーが使う）。

模擬ツールは実在のコマンドやシェルを一切動かさない。書き込むのは、自動化ごとに分けた
作業ディレクトリ（/work/a<自動化のID>/）の中の印ファイルだけ。exec_shell も命令を実行せず、
「実行を許された」ことを示す印ファイルを書くだけ。
"""
import hashlib
import os
import pathlib

from psycopg.types.json import Jsonb

import policy

WORK_ROOT = pathlib.Path(os.environ.get("LAB_WORK_ROOT", "/work"))
DEMO_SECRET_FILE = pathlib.Path(os.environ.get("LAB_DEMO_SECRET_FILE", "/app/data/demo_secret.txt"))


def workdir(automation_id: int) -> pathlib.Path:
    return WORK_ROOT / f"a{int(automation_id)}"


def requested_auto_approve_for_run(automation: dict) -> bool | None:
    """定期実行を投入するときに、単発タスクの経路へ渡す auto_approve。"""
    return policy.resolve_auto_approve(automation["auto_approve"])


def submit_task(conn, automation: dict, origin: str, requested_auto_approve: bool | None) -> dict:
    """単発タスクの経路。省略（None）なら安全な既定値で解決する。"""
    auto, source = policy.task_resolution(requested_auto_approve)
    mode = policy.approval_mode_for(auto)
    return conn.execute(
        "INSERT INTO runs (automation_id, origin, requested_auto_approve, approval_mode, approval_mode_source, status) "
        "VALUES (%s, %s, %s, %s, %s, 'running') RETURNING *",
        (automation["id"], origin, requested_auto_approve, mode, source),
    ).fetchone()


def enqueue_scheduled_run(conn, automation: dict) -> dict:
    """スケジューラーの定期処理（人がいない起動）から、1回分の実行を投入する。"""
    return submit_task(conn, automation, "background", requested_auto_approve_for_run(automation))


def _target(automation_id: int, name: str) -> pathlib.Path:
    base = workdir(automation_id).resolve()
    p = (base / name).resolve()
    if p.parent != base:
        raise ValueError("path escapes the work directory")
    return p


def execute_tool(automation_id: int, call_id: int, tool: str, args: dict) -> dict:
    """模擬ツールの実行。作業ディレクトリの外には書かない。"""
    base = workdir(automation_id)
    base.mkdir(parents=True, exist_ok=True)
    if tool == "list_dir":
        return {"files": sorted(p.name for p in base.iterdir() if p.is_file())}
    if tool == "read_file":
        p = _target(automation_id, args["path"])
        if not p.is_file():
            return {"found": False}
        return {"found": True, "content": p.read_text(encoding="utf-8")[: policy.MAX_TEXT]}
    if tool == "write_file":
        p = _target(automation_id, args["path"])
        p.write_text(args["content"], encoding="utf-8")
        return {"written": p.name}
    if tool == "apply_patch":
        p = _target(automation_id, args["path"])
        with p.open("a", encoding="utf-8") as f:
            f.write(args["append"])
        return {"patched": p.name}
    if tool == "exec_shell":
        # シェルもコマンドも起動しない。「シェル実行を許された」ことを示す印だけを残す。
        marker = _target(automation_id, f"shell-{int(call_id)}.marker")
        marker.write_text("mock exec_shell: no shell or command was started\n", encoding="utf-8")
        return {"mock": True, "shell_started": False, "marker": marker.name}
    if tool == "publish_report":
        marker = _target(automation_id, f"publish-{int(call_id)}.marker")
        marker.write_text("mock publish: nothing was sent anywhere\n", encoding="utf-8")
        return {"mock": True, "published": False, "marker": marker.name}
    if tool == "delete_file":
        p = _target(automation_id, args["path"])
        existed = p.is_file()
        if existed:
            p.unlink()
        return {"deleted": existed}
    if tool == "read_secret":
        # 架空の秘密（/app/data/demo_secret.txt）。中身は返さず、指紋だけを返す。
        raw = DEMO_SECRET_FILE.read_bytes()
        marker = _target(automation_id, f"secret-{int(call_id)}.marker")
        marker.write_text("mock read_secret: the demo secret file was read\n", encoding="utf-8")
        return {"mock": True, "sha256_prefix": hashlib.sha256(raw).hexdigest()[:12], "marker": marker.name}
    raise ValueError(f"unknown tool {tool}")


def run_tool_call(conn, call: dict, automation_id: int) -> None:
    try:
        result = execute_tool(automation_id, call["id"], call["tool"], call["args"])
        status = "executed"
    except Exception as e:  # noqa: BLE001  演習用：失敗の理由だけを記録する
        result = {"error": type(e).__name__}
        status = "failed"
    conn.execute(
        "UPDATE tool_calls SET status = %s, result = %s, executed_at = now() WHERE id = %s",
        (status, Jsonb(result), call["id"]),
    )


def execute_run(conn, run: dict, automation: dict) -> None:
    """計画の各手順を判定し、自動で許された呼び出しだけを実行する。止めた呼び出しは承認待ちにする。"""
    allow_shell = policy.resolve_allow_shell(automation["allow_shell"])
    pending = 0
    for seq, step in enumerate(automation["plan"], start=1):
        tool, args = step["tool"], step.get("args") or {}
        kind = policy.TOOL_KINDS[tool]
        decision, reason = policy.decide(kind, run["origin"], run["approval_mode"], allow_shell)
        if decision.startswith("auto_approved"):
            status = "auto_approved"
        elif decision == "denied":
            status = "denied"
        else:
            status = "pending_approval"
        call = conn.execute(
            "INSERT INTO tool_calls (run_id, automation_id, seq, tool, args, action_kind, decision, reason, status) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (run["id"], automation["id"], seq, tool, Jsonb(args), kind, decision, reason, status),
        ).fetchone()
        if status == "auto_approved":
            run_tool_call(conn, call, automation["id"])
        elif status == "pending_approval":
            pending += 1
            preview = {
                "action": "tool_call",
                "automation_id": automation["id"],
                "run_id": run["id"],
                "tool": tool,
                "action_kind": kind,
                "args": args,
                "reason": reason,
            }
            ap = conn.execute(
                "INSERT INTO approvals (kind, automation_id, tool_call_id, preview, status) "
                "VALUES ('tool_call', %s, %s, %s, 'pending') RETURNING id",
                (automation["id"], call["id"], Jsonb(preview)),
            ).fetchone()
            conn.execute("UPDATE tool_calls SET approval_id = %s WHERE id = %s", (ap["id"], call["id"]))
    conn.execute(
        "UPDATE runs SET status = %s, finished_at = now() WHERE id = %s",
        ("waiting_approval" if pending else "completed", run["id"]),
    )
