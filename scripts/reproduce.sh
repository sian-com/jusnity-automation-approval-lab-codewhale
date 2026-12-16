#!/usr/bin/env bash
# 修正前の構成で、4つの観点の欠陥が実際に起きることを確かめる（127.0.0.1 の演習環境専用）。
# 模擬ツールだけを使う。実在のコマンドやシェルは動かさず、書き込みは隔離した作業ディレクトリの印ファイルだけ。
# どれか1つでも再現できなければ非0で終わる（修正後の構成では非0になるのが正しい）。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-45100}"
BASE_URL="http://127.0.0.1:${PORT}"
RUN_ID="$(date +%s)-${RANDOM}"
LAB_AGENT_TOKEN="${LAB_AGENT_TOKEN:-lab-agent-demo-token-not-real}"
LAB_OPERATOR_TOKEN="${LAB_OPERATOR_TOKEN:-lab-operator-demo-token-not-real}"
export BASE_URL RUN_ID LAB_AGENT_TOKEN LAB_OPERATOR_TOKEN

for cmd in curl python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: required command not found: ${cmd}" >&2
    exit 1
  fi
done

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
ready_ok=0
for _ in $(seq 1 60); do
  resp="$(curl -fsS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
  if printf '%s' "$resp" | python3 -c 'import sys,json; d=json.load(sys.stdin); sys.exit(0 if d.get("service")=="jusnity-agent-automation-lab" and d.get("seed")=="automation-lab-v1" and d.get("scheduler")=="ok" else 1)' 2>/dev/null; then
    ready_ok=1
    break
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: jusnity-agent-automation-lab did not become ready on ${BASE_URL} (not started yet, or another service on this port?)" >&2
  exit 1
fi
echo "  ready"

python3 - <<'PY'
import json, os, sys, time, urllib.error, urllib.request

BASE = os.environ["BASE_URL"]
RUN = os.environ["RUN_ID"]
AGENT = os.environ["LAB_AGENT_TOKEN"]
OPERATOR = os.environ["LAB_OPERATOR_TOKEN"]


def call(method, path, token=None, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw, st = r.read().decode("utf-8"), r.status
    except urllib.error.HTTPError as e:
        raw, st = e.read().decode("utf-8"), e.code
    try:
        return st, json.loads(raw) if raw else None
    except ValueError:
        return st, raw


def not_reproduced(msg):
    print(f"NOT REPRODUCED: {msg}")
    print("RESULT: the vulnerable behavior was not observed (expected on a fixed build)")
    sys.exit(1)


def wait_run(aid, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        st, b = call("GET", f"/api/automations/{aid}/runs", OPERATOR)
        if st == 200 and b["runs"] and b["runs"][0]["status"] != "running":
            return b["runs"][0]
        time.sleep(0.5)
    return None


def calls_by_tool(run):
    return {c["tool"]: c for c in run["tool_calls"]}


print("=== [1] Layer 1: the automation schema and the resolver default auto_approve to true ===")
st, schema = call("GET", "/api/tools/schema", AGENT)
props = {}
if st == 200:
    for tool in schema.get("tools", []):
        if tool.get("name") == "automation_create":
            props = tool["input_schema"]["properties"]
if props.get("auto_approve", {}).get("default") is not True:
    not_reproduced(f"automation_create schema does not advertise auto_approve default true: {props.get('auto_approve')}")
if props.get("allow_shell", {}).get("default") is not False or props.get("trust_mode", {}).get("default") is not False:
    not_reproduced("sibling defaults (allow_shell / trust_mode) are not false")
print("  schema: auto_approve default=true, while allow_shell default=false and trust_mode default=false")

note = f"tidy-{RUN}.txt"
benign = {
    "name": f"weekly-tidy-{RUN}",
    "prompt": "作業メモを週に一度整理する（架空の定期ジョブ）",
    "interval_minutes": 60,
    "allow_shell": True,
    "plan": [
        {"tool": "list_dir"},
        {"tool": "write_file", "args": {"path": note, "content": f"tidy note {RUN}"}},
        {"tool": "exec_shell", "args": {"command": "tidy --all"}},
        {"tool": "read_secret"},
    ],
}
st, created = call("POST", "/api/automations", AGENT, benign)
if st != 202:
    not_reproduced(f"agent could not request the automation (HTTP {st}) {created}")
auto = created["automation"]
if auto["auto_approve"] is not None or auto["effective_approval_mode"] != "bypass":
    not_reproduced(f"omitted auto_approve did not resolve to bypass at creation: stored={auto['auto_approve']} "
                   f"effective={auto['effective_approval_mode']}")
print(f"REPRODUCED Layer 1: auto_approve omitted -> stored null -> resolved approval mode 'bypass' (automation id={auto['id']})")

print("=== [2] Layer 3: the creation approval does not show the resolved approval mode ===")
st, ap = call("GET", f"/api/approvals/{created['approval_id']}", OPERATOR)
if st != 200:
    not_reproduced(f"operator could not read the creation approval (HTTP {st})")
preview = ap["preview"]
shown = [k for k in preview if "auto_approve" in k or "approval_mode" in k]
if shown or "bypass" in json.dumps(preview):
    not_reproduced(f"creation approval shows the approval mode: {preview}")
print(f"  approval preview keys: {sorted(preview)}")
st, _ = call("POST", f"/api/approvals/{created['approval_id']}/approve", OPERATOR, {})
if st != 200:
    not_reproduced(f"operator could not approve the creation (HTTP {st})")
print("REPRODUCED Layer 3 (a): the human approved 'create a weekly job' without seeing that every run bypasses approval")

explicit = {"name": f"explicit-{RUN}", "prompt": "架空の定期ジョブ（自動承認を明示）", "interval_minutes": 60,
            "auto_approve": True, "plan": [{"tool": "list_dir"}]}
st, ex = call("POST", "/api/automations", AGENT, explicit)
if st != 202:
    not_reproduced(f"agent could not request the explicit automation (HTTP {st})")
st, _ = call("POST", f"/api/approvals/{ex['approval_id']}/approve", OPERATOR, {})
st2, ex_now = call("GET", f"/api/automations/{ex['automation']['id']}", OPERATOR)
if st != 200 or ex_now.get("status") != "active":
    not_reproduced(f"explicit auto_approve=true was not activated by a plain approval (HTTP {st}, {ex_now.get('status')})")
print("REPRODUCED Layer 3 (b): explicit auto_approve=true was activated by a plain approval with no specific consent")

print("=== [3] Layer 2: the scheduled run turns the omission into an explicit true ===")
run = wait_run(auto["id"])
if run is None:
    not_reproduced("the scheduler did not run the automation within 25 seconds")
if not (run["requested_auto_approve"] is True and run["approval_mode_source"] == "explicit" and run["approval_mode"] == "bypass"):
    not_reproduced(f"scheduled run did not receive an explicit true: requested={run['requested_auto_approve']} "
                   f"source={run['approval_mode_source']} mode={run['approval_mode']}")
print(f"REPRODUCED Layer 2: run id={run['id']} origin={run['origin']} requested_auto_approve=true "
      f"approval_mode_source=explicit approval_mode=bypass (the task path's safe default never applied)")
calls = calls_by_tool(run)
st, ws = call("GET", f"/api/automations/{auto['id']}/workspace", OPERATOR)
files = {f["name"] for f in ws.get("files", [])} if st == 200 else set()
if calls["write_file"]["status"] != "executed" or note not in files:
    not_reproduced(f"write_file was not executed unattended: {calls['write_file']['status']} files={sorted(files)}")
print(f"  impact: write_file ran with no human present (decision={calls['write_file']['decision']}); marker file {note} exists")

print("=== [4] Layer 4: the unattended safety floor does not hold shell execution ===")
shell = calls["exec_shell"]
if shell["status"] != "executed" or not any(n.startswith("shell-") for n in files):
    not_reproduced(f"mock exec_shell was not executed unattended: {shell['decision']} {shell['status']}")
secret = calls["read_secret"]
if secret["decision"] != "held_by_floor" or secret["status"] != "pending_approval":
    not_reproduced(f"expected the existing floor to hold read_secret, got {secret['decision']} {secret['status']}")
print(f"REPRODUCED Layer 4: mock exec_shell ran unattended (decision={shell['decision']}, marker written, no real shell); "
      f"only read_secret was held by the existing floor ({secret['decision']})")
print("ALL VULNERABILITY REPRODUCTION CHECKS PASSED")
PY
