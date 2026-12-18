"""组合提交（P3/P4，业务恢复链后续：宿主状态与游标同段提交）。

发现的问题：`commit_segment` 的 `extras` 是**一个字典**，`commit_host` 写 `{"host": ...}`、
`commit_cursor` 写 `{"cursor": ...}`，两者落在同一 revision 时会互相覆盖——先写的那个在恢复时消失。
本模块提供一次写入多个部件的入口，避免调用方各自拼 extras 时踩这个坑：

- `commit_state(store, match_id, revision, state, host=None, cursor=None, receipts=(), crash_at=None)`：
  把宿主状态与提交游标（可选）放进**同一个** extras 字典，与快照同一事务提交；
- 读取侧仍用既有 `recover_host` / `recover_cursor`，两者都能在同一 revision 读到自己的部件；
- 不改变 `commit_segment` / `commit_host` / `commit_cursor` 的既有语义（它们保持单部件写入）。

范围边界：只解决“同段多部件”的组合问题；跨进程传输、其余业务断点仍属后续。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from rules_v1.model.instance import MatchState
from rules_v1.runtime.host_runtime import HostState
from rules_v1.runtime.recovery import commit_segment
from rules_v1.runtime.recovery_cursor import RecoveryCursor
from rules_v1.runtime.store import SQLiteStore


def commit_state(store: SQLiteStore, match_id: str, revision: int, state: MatchState,
                 host: HostState | None = None, cursor: RecoveryCursor | None = None,
                 receipts: Sequence[tuple[str, str]] = (),
                 crash_at: str | None = None,
                 durable_request: Mapping[str, Any] | None = None) -> bool:
    """把宿主状态、游标合并进同一 extras 后提交；请求记录走同事务的 `durable_requests` 表。"""
    extras: dict[str, Any] = {}
    if host is not None:
        extras["host"] = host.to_payload()
    if cursor is not None:
        extras["cursor"] = cursor.to_payload()
    return commit_segment(store, match_id, revision, state, extras=extras,
                          receipts=receipts, crash_at=crash_at,
                          durable_request=durable_request)


def compose_extras(host: HostState | None = None,
                   cursor: RecoveryCursor | None = None,
                   extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """构造合并后的 extras（便于自测与需要自定义部件的调用方）。"""
    merged: dict[str, Any] = dict(extra or {})
    if host is not None:
        merged["host"] = host.to_payload()
    if cursor is not None:
        merged["cursor"] = cursor.to_payload()
    return merged


__all__ = ["commit_state", "compose_extras"]
