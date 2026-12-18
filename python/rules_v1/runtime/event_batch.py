"""事件批次执行：**资格在快照上冻结**，获选事件按稳定顺序执行。

依据：能力 02 §4 原文——

> 「事件触发依据发生记录；**同批资格和条件在批次快照上固定**。获选事件按稳定顺序执行，
> 其对象方法前提读取执行时的当前状态／当前段计划状态。**已经获选的资格不会因为
> 前一事件写值而被悄悄重判**；方法前提失败仍按声明规则处理。」

这条要求把「资格判定」与「执行」分开：
1. 先用**同一份快照**判定本批有哪些事件成立，冻结成列表；
2. 再按 `priority`（已由编译器要求：含跳转控制的事件必须填优先级）稳定排序执行；
3. 执行期间即使某个事件写了值，**不回头重判**已冻结的资格。

为什么不能边判边执行：那样前一事件写值会改变后一事件的判定结果，
同一批在不同执行顺序下得出不同结论——那是不可复现的。

本模块只做「批次资格 + 顺序 + 执行回调」，不含业务动作：
实际写值由调用方传入的执行函数完成。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class SelectedEvent:
    """一个已冻结资格的事件。"""
    event_id: str
    priority: float
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class EventBatchResult:
    """一批事件的处理结果。

    `executed` 是实际执行过的事件；`failures` 保留失败但**不中止后续**——
    能力 02 §4 说「方法前提失败仍按声明规则处理」，最小实现取「记录并继续」，
    具体失败分支语义属规则包，不由本模块代替决定。
    """
    selected: tuple[SelectedEvent, ...]
    executed: tuple[str, ...]
    failures: tuple[tuple[str, str], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.failures


def select_events(events: Sequence[Mapping[str, Any]],
                  is_eligible: Callable[[Mapping[str, Any]], bool]) -> tuple[SelectedEvent, ...]:
    """用**调用方给定的判定**筛出本批成立的事件，**保持输入（定义）顺序**。

    `is_eligible` 应当只读同一份快照——这是「资格冻结」的关键：
    一旦返回，本批的成员就定了，后续执行不再改动它。

    **为什么不再按 priority 排序**（round36 第 4 条）：`priority` 解决的是
    **竞争**（同一判定事项只能一个赢），不是给相容事件排序。按 priority 排
    会把「先定义的事件先执行」这条既定顺序打乱——实测 earlier(9)/later(1)
    被排成 later、earlier。竞争由 `freeze_and_select` 负责，本函数不参与。
    """
    selected: list[SelectedEvent] = []
    for event in events:
        if not isinstance(event, Mapping):
            continue
        event_id = event.get("id")
        if not event_id:
            continue
        if not is_eligible(event):
            continue
        raw = event.get("priority")
        priority = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) \
            else float("inf")
        selected.append(SelectedEvent(
            event_id=str(event_id),
            priority=priority,
            payload=event,
        ))
    # **不排序**：保持输入（定义）顺序。priority 只作为信息保留，供调用方判断竞争。
    return tuple(selected)


def run_batch(selected: Sequence[SelectedEvent],
              execute: Callable[[Mapping[str, Any]], None]) -> EventBatchResult:
    """按**已冻结**的顺序执行，不重新判定资格。

    执行期间写值不影响本批成员——这正是「不被前一事件写值悄悄重判」。
    """
    executed: list[str] = []
    failures: list[tuple[str, str]] = []
    for item in selected:
        try:
            execute(item.payload)
        except BusinessFailure as failure:
            failures.append((item.event_id, str(failure)))
            continue
        executed.append(item.event_id)
    return EventBatchResult(selected=tuple(selected),
                            executed=tuple(executed),
                            failures=tuple(failures))


__all__ = ["EventBatchResult", "SelectedEvent", "run_batch", "select_events"]
