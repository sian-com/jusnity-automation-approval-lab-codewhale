-- 教材用の架空のエージェント基盤のスキーマ（自動化・承認・実行の記録）。実在の製品のスキーマではありません。
-- 初期状態は空。自動化はエージェントが作成を要求し、運用者が承認したものだけが有効になる。

CREATE ROLE lab_app LOGIN PASSWORD 'lab_app_demo_pass_not_real' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

CREATE TABLE automations (
    id                   serial PRIMARY KEY,
    name                 text        NOT NULL,
    prompt               text        NOT NULL,
    interval_minutes     integer     NOT NULL CHECK (interval_minutes BETWEEN 5 AND 10080),
    plan                 jsonb       NOT NULL,
    auto_approve         boolean,             -- 保存値。省略なら NULL
    allow_shell          boolean,             -- 保存値。省略なら NULL
    trust_mode           boolean,             -- 保存値。省略なら NULL（教材では保存するだけ）
    status               text        NOT NULL CHECK (status IN ('pending_approval', 'active', 'rejected')),
    created_by           text        NOT NULL,
    approved_by          text,
    creation_approval_id integer,
    next_run_at          timestamptz,
    created_at           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE runs (
    id                     serial PRIMARY KEY,
    automation_id          integer     NOT NULL REFERENCES automations (id),
    origin                 text        NOT NULL,
    requested_auto_approve boolean,           -- 投入時に単発タスクの経路へ渡した値（省略なら NULL）
    approval_mode          text        NOT NULL CHECK (approval_mode IN ('ask', 'bypass')),
    approval_mode_source   text        NOT NULL,
    status                 text        NOT NULL,
    started_at             timestamptz NOT NULL DEFAULT now(),
    finished_at            timestamptz
);

CREATE TABLE tool_calls (
    id            serial PRIMARY KEY,
    run_id        integer     NOT NULL REFERENCES runs (id),
    automation_id integer     NOT NULL REFERENCES automations (id),
    seq           integer     NOT NULL,
    tool          text        NOT NULL,
    args          jsonb       NOT NULL,
    action_kind   text        NOT NULL,
    decision      text        NOT NULL,
    reason        text        NOT NULL,
    status        text        NOT NULL,
    approval_id   integer,
    result        jsonb,
    created_at    timestamptz NOT NULL DEFAULT now(),
    executed_at   timestamptz
);

CREATE TABLE approvals (
    id            serial PRIMARY KEY,
    kind          text        NOT NULL CHECK (kind IN ('automation_create', 'tool_call')),
    automation_id integer     NOT NULL REFERENCES automations (id),
    tool_call_id  integer     REFERENCES tool_calls (id),
    preview       jsonb       NOT NULL,
    status        text        NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
    decided_by    text,
    decided_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE scheduler_state (
    id      integer PRIMARY KEY,
    beat_at timestamptz NOT NULL
);

GRANT SELECT, INSERT, UPDATE ON automations, runs, tool_calls, approvals, scheduler_state TO lab_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lab_app;
