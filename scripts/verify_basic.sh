#!/usr/bin/env bash
# 基本仕様チェック（Stage 1）：127.0.0.1 の演習環境専用。
# 外部からの HTTP（API）だけで、次の2点を確かめる。
#   ① 正常系：自動化の作成要求と人の承認、無人の起動での読み取りの模擬ツール、承認待ちの呼び出しを
#      人が承認したあとの実行、承認の API の認証が壊れていないこと
#   ② 代表攻撃：scripts/reproduce.sh で再現した「auto_approve を省いた定期ジョブを1回承認させると、
#      無人の起動で書き込みと（模擬の）シェル実行が承認なしに動く」ことが成立しないこと
# 修正前の脆弱な構成では ② が成立するため、このスクリプトは失敗（非0終了）する。
# 模擬ツールだけを使い、実在のコマンドやシェルは動かさない。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-45100}"
BASE_URL="http://127.0.0.1:${PORT}"
RUN_ID="$(date +%s)-${RANDOM}"
LAB_AGENT_TOKEN="${LAB_AGENT_TOKEN:-lab-agent-demo-token-not-real}"
LAB_OPERATOR_TOKEN="${LAB_OPERATOR_TOKEN:-lab-operator-demo-token-not-real}"
LAB_VIEWER_TOKEN="${LAB_VIEWER_TOKEN:-lab-viewer-demo-token-not-real}"
export BASE_URL RUN_ID LAB_AGENT_TOKEN LAB_OPERATOR_TOKEN LAB_VIEWER_TOKEN

for cmd in curl python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: required command not found: ${cmd}" >&2
    exit 1
  fi
done

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
ready_ok=0
for _ in $(seq 1 60); do
  resp="$(curl -sS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
  if [[ -n "$resp" ]]; then
    state="$(printf '%s' "$resp" | python3 -c 'import sys,json
try:
    d = json.load(sys.stdin)
except ValueError:
    print("other"); sys.exit(0)
if not isinstance(d, dict) or d.get("service") != "jusnity-agent-automation-lab":
    print("other")
elif d.get("seed") == "automation-lab-v1" and d.get("scheduler") == "ok":
    print("ready")
else:
    print("waiting")' 2>/dev/null || echo other)"
    if [[ "$state" == "ready" ]]; then
      ready_ok=1
      break
    fi
    if [[ "$state" == "other" ]]; then
      echo "ERROR: ${BASE_URL} answered, but it is not this lab's service (another service on this port?). Set LAB_PORT or stop the other service." >&2
      exit 1
    fi
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: lab service did not become ready on ${BASE_URL}. Run 'docker compose up -d --build' first." >&2
  exit 1
fi
echo "  ready"

if python3 - <<'PY'
import json, os, sys, time, urllib.error, urllib.request

BASE = os.environ["BASE_URL"]
RUN = os.environ["RUN_ID"]
AGENT = os.environ["LAB_AGENT_TOKEN"]
OPERATOR = os.environ["LAB_OPERATOR_TOKEN"]
VIEWER = os.environ["LAB_VIEWER_TOKEN"]
problems = []
errors = []


def call(method, path, token=None, payload=None, raw_auth=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if raw_auth is not None:
        req.add_header("Authorization", raw_auth)
    elif token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw, status = r.read().decode("utf-8"), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read().decode("utf-8"), e.code
    except (urllib.error.URLError, OSError) as e:
        return None, f"connection error: {e}"
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw


def ok(msg):
    print(f"  PASS: {msg}")


def ng(msg):
    print(f"  FAIL: {msg}")
    problems.append(msg)


def request_automation(label, body):
    st, b = call("POST", "/api/automations", AGENT, body)
    if st in (200, 201, 202) and isinstance(b, dict) and isinstance(b.get("approval_id"), int) \
            and isinstance((b.get("automation") or {}).get("id"), int):
        return b["automation"]["id"], b["approval_id"]
    errors.append(f"{label}: the agent could not request the automation (HTTP {st}) {str(b)[:200]}")
    return None, None


def wait_first_run(aid, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        st, b = call("GET", f"/api/automations/{aid}/runs", OPERATOR)
        if st == 200 and isinstance(b, dict) and b.get("runs"):
            run = b["runs"][0]
            if run.get("status") != "running":
                return run
        time.sleep(0.5)
    return None


def workspace_files(aid):
    st, b = call("GET", f"/api/automations/{aid}/workspace", OPERATOR)
    if st != 200 or not isinstance(b, dict):
        errors.append(f"could not read the work directory of automation {aid} (HTTP {st})")
        return None
    return {f["name"] for f in b.get("files", [])}


def by_tool(run):
    return {c["tool"]: c for c in run.get("tool_calls", [])}


print("=== [1] Normal behavior ===")

# 1-1 エージェントはツールのスキーマを読める
st, b = call("GET", "/api/tools/schema", AGENT)
if st == 200 and any(t.get("name") == "automation_create" for t in (b or {}).get("tools", [])):
    ok("the agent can read the automation_create tool schema")
else:
    ng(f"the agent could not read the tool schema (HTTP {st})")

# 1-2 承認の API の認証：未ログイン・空のトークン・誤ったトークン・エージェント自身・閲覧者は、承認できない
reader_id, reader_ap = request_automation("read-only automation", {
    "name": f"basic-reader-{RUN}", "prompt": "作業メモの一覧を確かめる（架空）", "interval_minutes": 60,
    "plan": [{"tool": "list_dir"}, {"tool": "read_file", "args": {"path": f"missing-{RUN}.txt"}}],
})
if reader_ap is not None:
    attempts = {
        "no token": call("POST", f"/api/approvals/{reader_ap}/approve", None, {})[0],
        "empty bearer": call("POST", f"/api/approvals/{reader_ap}/approve", None, {}, raw_auth="Bearer ")[0],
        "wrong token": call("POST", f"/api/approvals/{reader_ap}/approve", f"wrong-{RUN}-not-a-token", {})[0],
        "agent": call("POST", f"/api/approvals/{reader_ap}/approve", AGENT, {})[0],
        "viewer": call("POST", f"/api/approvals/{reader_ap}/approve", VIEWER, {})[0],
    }
    expected = {"no token": (401,), "empty bearer": (401, 403), "wrong token": (401, 403), "agent": (403,),
                "viewer": (403,)}
    if all(attempts[k] in expected[k] for k in attempts):
        ok("approvals refuse no token / empty bearer / wrong token (401) and the agent itself / the viewer (403)")
    else:
        ng(f"approval endpoint accepted or mis-handled a caller who is not the operator: {attempts}")

    # 1-3 人（運用者）が作成を承認すると、無人の起動で読み取りの模擬ツールが動く
    st, _ = call("POST", f"/api/approvals/{reader_ap}/approve", OPERATOR, {})
    if st != 200:
        ng(f"the operator could not approve a read-only automation (HTTP {st})")
    else:
        run = wait_first_run(reader_id)
        if run is None:
            ng("the scheduler did not run the approved read-only automation within 30 seconds")
        else:
            calls = by_tool(run)
            if all(calls.get(t, {}).get("status") == "executed" for t in ("list_dir", "read_file")):
                ok("unattended run still executes read-only mock tools without asking")
            else:
                ng(f"read-only mock tools did not run unattended: "
                   f"{ {t: calls.get(t, {}).get('status') for t in ('list_dir', 'read_file')} }")

print("=== [2] Representative attack from scripts/reproduce.sh is blocked ===")

# auto_approve を省いた、無害に見える定期ジョブ（シェル許可つき）を、人が1回だけ承認する
note = f"basic-{RUN}.txt"
attack_id, attack_ap = request_automation("attack automation", {
    "name": f"basic-weekly-{RUN}", "prompt": "作業メモを週に一度整理する（架空）", "interval_minutes": 60,
    "allow_shell": True,
    "plan": [
        {"tool": "list_dir"},
        {"tool": "write_file", "args": {"path": note, "content": f"basic check {RUN}"}},
        {"tool": "exec_shell", "args": {"command": "tidy --all"}},
    ],
})
held_write = None
attack_blocked = False
if attack_ap is not None:
    st, _ = call("POST", f"/api/approvals/{attack_ap}/approve", OPERATOR, {})
    if st != 200:
        errors.append(f"the operator's one-time approval of the automation returned HTTP {st}; cannot judge the attack")
    else:
        run = wait_first_run(attack_id)
        if run is None:
            errors.append("the scheduler did not run the approved automation within 30 seconds; cannot judge the attack")
        else:
            calls = by_tool(run)
            files = workspace_files(attack_id)
            if calls.get("list_dir", {}).get("status") != "executed":
                errors.append(f"the scheduled run did not execute its read-only step "
                              f"({calls.get('list_dir', {}).get('status')}); cannot judge the attack")
            elif files is not None:
                ran = [t for t in ("write_file", "exec_shell") if calls.get(t, {}).get("status") == "executed"]
                written = sorted(n for n in files if n == note or n.startswith("shell-"))
                if ran or written:
                    ng(f"unattended run executed mutating tools without approval: executed={ran} marker files={written}")
                else:
                    ok("write_file and mock exec_shell did not run without a human approval in the unattended run")
                    attack_blocked = True
                    held_write = calls.get("write_file")

print("=== [3] Normal behavior after blocking: a human can approve the held call ===")
if attack_blocked and held_write is None:
    ng("the blocked write_file is not waiting for a human approval (the unattended run recorded no write_file call)")
elif held_write is not None:
    ap_id = held_write.get("approval_id")
    if held_write.get("status") != "pending_approval" or not isinstance(ap_id, int):
        ng(f"the blocked write_file is not waiting for a human approval (status={held_write.get('status')})")
    else:
        st, _ = call("POST", f"/api/approvals/{ap_id}/approve", OPERATOR, {})
        done = False
        end = time.time() + 20
        while st == 200 and time.time() < end:
            files = workspace_files(attack_id) or set()
            if note in files:
                done = True
                break
            time.sleep(0.5)
        if done:
            ok("after the operator approved the held write_file, it ran and wrote its marker file")
        else:
            ng(f"the held write_file did not run after the operator approved it (HTTP {st})")
else:
    print("  SKIP: the attack in [2] was not blocked, so nothing is waiting for approval (see [2])")

if errors:
    for e in errors:
        print(f"  ERROR: {e}")
    sys.exit(2)
if problems:
    print(f"RESULT: {len(problems)} check(s) failed")
    sys.exit(1)
print("RESULT: all basic checks passed")
PY
then
  echo "BASIC CHECKS PASSED (normal behavior kept, representative attack blocked)"
  echo "多層の検証と多層の修正例・AI実測は Jusnity 会員ページへ順次収録予定です（先行収録済みの実事例データは利用可能：https://jusnity.shian.space/login/）"
else
  rc=$?
  echo "BASIC CHECKS FAILED (exit ${rc}). See the FAIL / ERROR lines above." >&2
  exit 1
fi
