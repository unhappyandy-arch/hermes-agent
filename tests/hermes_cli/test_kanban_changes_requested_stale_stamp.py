"""复核打回（changes_requested）后的陈旧限流文本不得判 blocker_auth。

t_f3d32a5e / 归档补丁 0004（bdcba500197）在 v0.23.2 新基线上的复现用例（RED→GREEN）。

真实链路：run N 撞额度墙被 crash sweep 判 ``rate_limited`` 并 stamp
``last_failure_error = "… rate-limited (quota wall) …"`` → 同 tick 重排 →
run N+1 成功 ``request_review`` → 复核 run N+2 走 ``request_changes`` 打回，卡回
ready。``request_review`` / ``request_changes`` 按设计保留 ``last_failure_error``
（失败连击账只由 ``complete_task`` 清零），于是若 ``check_respawn_guard`` 把这段
旧文本当成「本次」额度阻塞，ready 道会恒返回 ``blocker_auth``，打回后的实现卡
永远派不出 worker，只能人工 ``reassign --reclaim`` 清账。

修复前：本用例在最后一条断言处失败（实际返回 ``blocker_auth``）＝RED；
修复后：返回 ``None`` ＝GREEN。
"""
from __future__ import annotations

import time

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    """隔离 HERMES_HOME 的空看板库（与 test_kanban_db.py 同款夹具）。"""
    from pathlib import Path

    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


def test_changes_requested_stale_rate_limit_stamp_does_not_park_ready_lane(
    kanban_home, monkeypatch,
):
    monkeypatch.setenv("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "300")
    now = int(time.time())
    stale = (
        "pid 24320 exited rate-limited (quota wall) "
        "— requeued without counting a failure"
    )

    with kbc.connect() as conn:
        tid = kb.create_task(
            conn, title="changes_requested after rate limit", assignee="implementer",
        )

        # run 1：被限流的那次尝试（已由 crash sweep 收尾）。
        claimed = kb.claim_task(conn, tid)
        assert claimed is not None
        conn.execute(
            "UPDATE task_runs SET outcome='rate_limited', status='rate_limited', "
            "ended_at=? WHERE id=?",
            (now - 900, claimed.current_run_id),
        )
        conn.execute(
            "UPDATE tasks SET status='ready', current_run_id=NULL, claim_lock=NULL, "
            "claim_expires=NULL, worker_pid=NULL, worker_started_at=NULL, "
            "last_failure_error=? WHERE id=?",
            (stale, tid),
        )
        conn.commit()

        # run 2：重排后成功转复核；旧文本按设计保留。
        claimed2 = kb.claim_task(conn, tid)
        assert claimed2 is not None
        assert kb.request_review(
            conn, tid, summary="implementation ready for review",
            expected_run_id=claimed2.current_run_id,
        )
        after_review = kb.get_task(conn, tid)
        assert after_review is not None and after_review.status == "review"
        # 拉开时间戳：真实序列里三次 run 相隔数分钟，同一秒收尾会让
        # ``ORDER BY ended_at DESC`` 出现并列，测试就不再确定。
        conn.execute(
            "UPDATE task_runs SET ended_at=? WHERE id=?",
            (now - 60, claimed2.current_run_id),
        )
        conn.commit()

        # run 3：复核打回，卡回 ready，旧文本仍在（缺陷前提）。
        review = kb.claim_review_task(conn, tid)
        assert review is not None
        ok, implementer = kb.request_changes(
            conn, tid, reason="补一条 RED 用例再交",
            expected_run_id=review.current_run_id,
        )
        assert ok is True and implementer == "implementer"
        task = kb.get_task(conn, tid)
        assert task is not None
        assert task.status in {"ready", "todo"}
        assert task.last_failure_error == stale
        latest = conn.execute(
            "SELECT outcome FROM task_runs WHERE task_id=? AND ended_at IS NOT NULL "
            "ORDER BY ended_at DESC LIMIT 1",
            (tid,),
        ).fetchone()
        assert latest["outcome"] == "changes_requested"

        # 复核打回＝复核 run 成功收尾 → 旧限流文本不参与 blocker_auth。
        assert kbd.check_respawn_guard(conn, tid, lane="ready") is None
