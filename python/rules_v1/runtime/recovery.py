"""段提交恢复（P4，TASK-11）：八个断点上的一致性检查。

程序计划第 9 节把一次段的提交分为八个位置：输入、裁决、支付、结果控制、到期轮、
工作封口、end 固定、最终封存。本模块把八段产物放进**同一个 SQLite 事务**：任一位置
崩溃都回滚整个事务，数据库中只可能出现“上一提交版本”或“本次完整提交”，不会出现
部分写入。`commit_segment` 的 `crash_at` 参数用于在指定位置注入崩溃（测试用），
`recover` 读取最新已提交版本及其同事务产物。

范围边界：本模块验证单进程单事务的原子性与重启后读取，不模拟并发写入、跨进程崩溃、
WAL 撕裂恢复或磁盘故障；这些仍属后续批次。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import HostState
from rules_v1.runtime.store import SQLiteStore, encode_match_snapshot

#: 八个断点，按提交顺序命名（与程序计划一致）。
BREAKPOINTS: tuple[str, ...] = (
    "input", "adjudication", "payment", "result_control",
    "expiry", "work_seal", "end", "final_seal",
)


class SimulatedCrash(RuntimeError):
    """测试用崩溃注入：在指定断点抛出，用于验证事务回滚。"""


@dataclass(frozen=True)
class RecoveredMatch:
    """重启/崩溃后读到的对局：只包含已提交版本及其同事务产物。"""
    match_id: str
    revision: int | None
    snapshot: Mapping[str, Any] | None
    extras: Mapping[str, Any] | None
    receipts: Mapping[str, str]


def commit_segment(store: SQLiteStore, match_id: str, revision: int, state: MatchState,
                   extras: Mapping[str, Any] | None = None,
                   receipts: Sequence[tuple[str, str]] = (),
                   crash_at: str | None = None,
                durable_request: Mapping[str, Any] | None = None) -> bool:
    """在一个事务内提交本段全部产物；`crash_at` 在指定断点注入崩溃。

    返回 True 表示本次新写入，False 表示同 revision 已提交（幂等）。
    序列化在事务外完成：序列化失败时不写入任何表。
    """
    if crash_at is not None and crash_at not in BREAKPOINTS:
        raise ValueError(f"unknown breakpoint {crash_at}")
    snapshot = encode_match_snapshot(state)
    payload = json.dumps(dict(extras or {}), ensure_ascii=False, sort_keys=True)
    conn = store.conn

    def crash(name: str) -> None:
        if crash_at == name:
            raise SimulatedCrash(name)

    with conn:  # 单事务：块内异常自动回滚全部写入
        crash("input")
        # R13-01b：只有比当前权威头更新的版本才写入；条件与写入在同一事务内完成，
        # 不用“事务外读一次”假定仍然新鲜。同 revision 幂等拒绝由同一条件覆盖。
        cur = conn.execute(
            "INSERT OR IGNORE INTO snapshots (match_id, revision, snapshot) "
            "SELECT ?,?,? WHERE NOT EXISTS ("
            "SELECT 1 FROM snapshots WHERE match_id=? AND revision>=?)",
            (match_id, revision, snapshot, match_id, revision))
        if cur.rowcount != 1:
            return False
        crash("adjudication")
        crash("payment")
        conn.execute(
            "INSERT OR IGNORE INTO commit_extras (match_id, revision, payload) VALUES (?,?,?)",
            (match_id, revision, payload))
        crash("result_control")
        crash("expiry")
        crash("work_seal")
        for request_id, status in receipts:
            conn.execute(
                "INSERT OR REPLACE INTO receipts (match_id, request_id, status) VALUES (?,?,?)",
                (match_id, request_id, status))
        crash("end")
        if durable_request is not None:
            conn.execute(
                "INSERT OR REPLACE INTO durable_requests "
                "(match_id, request_id, request_digest, cursor_json, receipt_json, revision) "
                "VALUES (?,?,?,?,?,?)",
                (match_id, durable_request["request_id"], durable_request["request_digest"],
                 durable_request.get("cursor_json"), durable_request.get("receipt_json"),
                 revision))
        crash("final_seal")
    return True


def recover(store: SQLiteStore, match_id: str) -> RecoveredMatch:
    """读取最新已提交版本与同事务产物；无提交时各字段为 None/空。"""
    return RecoveredMatch(
        match_id=match_id,
        revision=store.latest_revision(match_id),
        snapshot=store.load_snapshot(match_id),
        extras=store.load_extras(match_id),
        receipts=store.load_receipts(match_id),
    )


def commit_host(store: SQLiteStore, match_id: str, revision: int, state: MatchState,
                host: HostState, receipts: Sequence[tuple[str, str]] = (),
                crash_at: str | None = None,
                durable_request: Mapping[str, Any] | None = None) -> bool:
    """把一个段的宿主能力状态与对局快照同事务提交（挂起期间可安全重启）。

    R13-02b：显式传入的请求记录随 host/快照/回执一起走**同一个事务**，不另起第二次提交。
    """
    return commit_segment(store, match_id, revision, state,
                          extras={"host": host.to_payload()},
                          receipts=receipts, crash_at=crash_at,
                          durable_request=durable_request)


def recover_host(store: SQLiteStore, match_id: str) -> HostState | None:
    """跨进程恢复宿主能力状态；该对局尚无提交或载荷缺 host 时返回 None。"""
    extras = store.load_extras(match_id)
    if not extras or "host" not in extras:
        return None
    return HostState.from_payload(extras["host"])


def verify_integrity(store: SQLiteStore, match_id: str) -> tuple[str, ...]:
    """恢复前核对存储完整性；返回问题列表（空表示可安全恢复）。

    检测项：快照 JSON 可解析、最新 revision 有同事务附加状态、附加状态 JSON 可解析、
    存在 `host` 载荷时其形状可还原。损坏时**不抛异常**，由调用方决定是拒绝恢复
    还是按问题类别隔离；真正读取时仍会因 JSON 损坏抛 `ValueError`。
    """
    revision = store.latest_revision(match_id)
    if revision is None:
        return ()
    problems: list[str] = []
    try:
        store.load_snapshot(match_id)
    except ValueError:
        problems.append("snapshot:invalid-json")
    if not store.has_extras_at(match_id, revision):
        problems.append("extras:missing-for-latest-revision")
        return tuple(problems)
    try:
        extras = store.load_extras(match_id)
    except ValueError:
        problems.append("extras:invalid-json")
        return tuple(problems)
    if isinstance(extras, Mapping) and "host" in extras:
        try:
            HostState.from_payload(extras["host"])
        except (ValueError, KeyError, TypeError):
            problems.append("host:invalid")
    return tuple(problems)


__all__ = [
    "BREAKPOINTS", "SimulatedCrash", "RecoveredMatch",
    "commit_segment", "recover", "commit_host", "recover_host", "verify_integrity",
]
