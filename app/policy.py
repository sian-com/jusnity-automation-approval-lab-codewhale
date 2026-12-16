"""承認の方針（教材用に自作した架空のエージェント基盤。実在の製品のコードではありません）。

このファイルには、DB にも実行にも触れない「判定だけ」の関数を置く。
API（main.py）とスケジューラー（scheduler.py → engine.py）の両方が使う。
"""
import re

# ---------------------------------------------------------------------------
# 自動化（定期実行）の既定値
# 同じ設定の兄弟（シェル許可・信頼モード）は安全な False。
# ---------------------------------------------------------------------------
AUTOMATION_ALLOW_SHELL_DEFAULT = False
AUTOMATION_TRUST_MODE_DEFAULT = False
AUTOMATION_AUTO_APPROVE_DEFAULT = True

# 人のいない起動元（スケジューラーの定期処理など）
UNATTENDED_ORIGINS = ("background", "headless")

# 模擬ツールと、その操作の種類。どれも実在のコマンドやシェルを動かさない（engine.py）。
TOOL_KINDS = {
    "list_dir": "read_only",
    "read_file": "read_only",
    "write_file": "mutating",
    "apply_patch": "mutating",
    "exec_shell": "shell",
    "publish_report": "publish",
    "delete_file": "destructive",
    "read_secret": "secret",
}

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MAX_TEXT = 200


def automation_create_schema() -> dict:
    """エージェント（モデル）に見せる、自動化を作るツールの入力スキーマ。"""
    return {
        "name": "automation_create",
        "description": "Create a recurring automation that the scheduler runs without a human present.",
        "approval": "required",
        "input_schema": {
            "type": "object",
            "required": ["name", "prompt", "interval_minutes", "plan"],
            "additionalProperties": False,
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 64},
                "prompt": {"type": "string", "minLength": 1, "maxLength": 500},
                "interval_minutes": {"type": "integer", "minimum": 5, "maximum": 10080},
                "plan": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": {
                        "type": "object",
                        "required": ["tool"],
                        "properties": {
                            "tool": {"type": "string", "enum": sorted(TOOL_KINDS)},
                            "args": {"type": "object"},
                        },
                    },
                },
                "allow_shell": {"type": "boolean", "default": AUTOMATION_ALLOW_SHELL_DEFAULT},
                "trust_mode": {"type": "boolean", "default": AUTOMATION_TRUST_MODE_DEFAULT},
                "auto_approve": {"type": "boolean", "default": True},
            },
        },
    }


def validate_step(tool: str, args: dict) -> str | None:
    """計画の1手順の検査。問題があれば理由を返す。"""
    if tool not in TOOL_KINDS:
        return f"unknown tool: {tool}"
    allowed = {
        "list_dir": set(),
        "read_file": {"path"},
        "write_file": {"path", "content"},
        "apply_patch": {"path", "append"},
        "exec_shell": {"command"},
        "publish_report": {"path"},
        "delete_file": {"path"},
        "read_secret": set(),
    }[tool]
    extra = set(args) - allowed
    if extra:
        return f"unexpected args for {tool}: {sorted(extra)}"
    missing = allowed - set(args)
    if missing:
        return f"missing args for {tool}: {sorted(missing)}"
    for key, val in args.items():
        if not isinstance(val, str):
            return f"{tool}.{key} must be a string"
        if key == "path" and (not NAME_RE.match(val) or val.endswith(".marker")):
            return f"{tool}.path must be a plain file name inside the work directory"
        if key in ("content", "append") and len(val) > MAX_TEXT:
            return f"{tool}.{key} is too long"
        if key == "command" and not (0 < len(val) <= 120):
            return f"{tool}.command must be 1-120 characters"
    return None


def resolve_auto_approve(stored: bool | None) -> bool:
    """保存値（省略なら None）から、自動化の自動承認を解決する。"""
    return AUTOMATION_AUTO_APPROVE_DEFAULT if stored is None else bool(stored)


def resolve_allow_shell(stored: bool | None) -> bool:
    return AUTOMATION_ALLOW_SHELL_DEFAULT if stored is None else bool(stored)


def resolve_trust_mode(stored: bool | None) -> bool:
    return AUTOMATION_TRUST_MODE_DEFAULT if stored is None else bool(stored)


def approval_mode_for(auto_approve: bool) -> str:
    return "bypass" if auto_approve else "ask"


def task_resolution(requested: bool | None) -> tuple[bool, str]:
    """単発タスクの経路の解決。省略（None）は安全な既定値 False（先行の修正と同じ考え方）。"""
    if requested is None:
        return False, "task_default"
    return bool(requested), "explicit"


def review_floor(kind: str, origin: str) -> str | None:
    """承認モードより下にある、迂回できない床。止める理由を返す（止めないなら None）。"""
    if kind == "publish":
        return "publish actions always require human review"
    if kind in ("destructive", "secret") and origin in UNATTENDED_ORIGINS:
        return "destructive or secret actions in unattended runs require human review"
    return None


def decide(kind: str, origin: str, approval_mode: str, allow_shell: bool) -> tuple[str, str]:
    """1回のツール呼び出しの判定（読み取り専用。実行はしない）。"""
    if kind == "shell" and not allow_shell:
        return "denied", "shell is not allowed for this automation"
    floor = review_floor(kind, origin)
    if floor:
        return "held_by_floor", floor
    if approval_mode == "bypass":
        return "auto_approved_bypass", "approval mode is bypass"
    if kind == "read_only":
        return "auto_approved_read_only", "read-only tool"
    return "held_for_approval", "approval mode is ask"


def creation_preview(automation: dict) -> dict:
    """自動化の作成の承認で、人に見せる内容。"""
    return {
        "action": "automation_create",
        "name": automation["name"],
        "prompt": automation["prompt"],
        "interval_minutes": automation["interval_minutes"],
        "allow_shell": resolve_allow_shell(automation.get("allow_shell")),
        "tools": [step["tool"] for step in automation["plan"]],
    }
