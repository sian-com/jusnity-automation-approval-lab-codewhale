"""人のいない定期処理（教材用の架空のスケジューラー）。

1秒ごとに、起動時刻を過ぎた有効な自動化を1回ずつ実行し、人が承認したツール呼び出しを実行する。
"""
import os
import sys
import time

import psycopg
from psycopg.rows import dict_row

import engine

DATABASE_URL = os.environ["DATABASE_URL"]
TICK_SECONDS = 1.0


def tick(conn) -> None:
    with conn.transaction():
        conn.execute(
            "INSERT INTO scheduler_state (id, beat_at) VALUES (1, now()) "
            "ON CONFLICT (id) DO UPDATE SET beat_at = excluded.beat_at"
        )
    with conn.transaction():
        due = conn.execute(
            "SELECT * FROM automations WHERE status = 'active' AND next_run_at <= now() "
            "ORDER BY id LIMIT 20 FOR UPDATE SKIP LOCKED"
        ).fetchall()
        for automation in due:
            conn.execute(
                "UPDATE automations SET next_run_at = now() + make_interval(mins => interval_minutes) WHERE id = %s",
                (automation["id"],),
            )
            run = engine.enqueue_scheduled_run(conn, automation)
            engine.execute_run(conn, run, automation)
    with conn.transaction():
        approved = conn.execute(
            "SELECT * FROM tool_calls WHERE status = 'approved' ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED"
        ).fetchall()
        for call in approved:
            engine.run_tool_call(conn, call, call["automation_id"])


def main() -> int:
    while True:
        try:
            with psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True) as conn:
                while True:
                    tick(conn)
                    time.sleep(TICK_SECONDS)
        except psycopg.Error as e:
            print(f"scheduler: database error ({type(e).__name__}); retrying", file=sys.stderr, flush=True)
            time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
