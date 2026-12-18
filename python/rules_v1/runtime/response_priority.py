"""同时响应优先级裁决（P6，TASK-15 第三批）。

立直麻将的「吃/碰/杠/和」与狼人杀的「同时行动」都需要同一件事：多方对同一事件各给出响应，
按优先级只让一个生效，并保证结果确定。本模块只做裁决，不定义响应种类与优先级数值——那些
属于规则包（A 决定内容，B 定接口）。

语义（B 决定，记入 docs/15）：
- 输入：响应 id 序列（提交顺序）＋ 每个响应的整数优先级（越大越优先）。
- 输出：`Adjudication(winner, order, tied)`。`order` 为完整裁决顺序（优先级降序，同优先级按
  提交顺序）；`tied` 为与胜者同优先级的全部响应。
- **同优先级时的 `winner` 是占位，不是规则。** 本模块按提交顺序取先者，只是为了让返回值确定、
  便于调用与回放；`tied` 才是权威信息。规则书明确要求"不凭网络到达顺序自行创造家规"
  （`新规则书/场景调研/01-桌游场景调研与编辑器功能需求.md` G11 检验场景），因此**真正
  决定平票归属的规则必须由 A 提供**（如座位顺序、庄家优先等）。调用方在权威场景应读 `tied`
  并按 A 的规则裁决，不要直接把 `winner` 当成结论。
- 无人响应：`winner=None`、`order=()`、`tied=()`，不报错（“无人响应”是正常结果）。
- 投票计票用 `tally`：**同一选项可被多人选择**，票数最多者胜；**平票的 `winner` 同样是占位**
  （按首次出现顺序取先者），`tied` 列出全部平票项，归属规则同样属 A。
- 非法输入：响应 id 为空或重复（`adjudicate` 中）、优先级非整数（`bool` 视为非法）、存在无优先级的响应，均拒绝。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class Adjudication:
    """一次同时响应的裁决结果。"""
    winner: str | None
    order: tuple[str, ...]
    tied: tuple[str, ...]

    @property
    def uncontested(self) -> bool:
        """无人竞争（唯一响应或无人响应）。"""
        return len(self.order) <= 1

    def losers(self) -> tuple[str, ...]:
        return self.order[1:]


@dataclass(frozen=True)
class Tally:
    """一次投票的计票结果：同一选项可被多人选择。"""
    winner: str | None
    counts: Mapping[str, int]
    tied: tuple[str, ...]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def tally(responses: Sequence[str]) -> Tally:
    """计票：票数最多者胜。

    平票时 `winner` 只是**占位**（按首次出现顺序取先者），`tied` 才是权威信息；
    平票归属规则由 A 提供，调用方不应把 `winner` 当结论。

    与 `adjudicate` 的区别：这里同一选项可重复出现（多人投同一目标），重复是正常输入。
    """
    counts: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    for index, response in enumerate(responses):
        if not response:
            raise BusinessFailure("BUSINESS-001", "response id required")
        counts[response] = counts.get(response, 0) + 1
        first_seen.setdefault(response, index)
    if not counts:
        return Tally(winner=None, counts={}, tied=())
    best = max(counts.values())
    tied = tuple(sorted((option for option, count in counts.items() if count == best),
                        key=lambda option: first_seen[option]))
    return Tally(winner=tied[0], counts=counts, tied=tied)


def adjudicate(responses: Sequence[str], priorities: Mapping[str, int]) -> Adjudication:
    """按优先级裁决同时响应。

    同优先级时 `winner` 只是**占位**（按提交顺序取先者，保证确定性与可回放），
    `tied` 才是权威信息；平票归属规则由 A 提供，调用方不应把 `winner` 当结论。
    """
    if not responses:
        return Adjudication(winner=None, order=(), tied=())
    seen: set[str] = set()
    for response in responses:
        if not response:
            raise BusinessFailure("BUSINESS-001", "response id required")
        if response in seen:
            raise BusinessFailure("BUSINESS-001", f"duplicate response {response}")
        seen.add(response)
    for response in responses:
        if response not in priorities:
            raise BusinessFailure("BUSINESS-001", f"missing priority for {response}")
        value = priorities[response]
        if not isinstance(value, int) or isinstance(value, bool):
            raise BusinessFailure("BUSINESS-001", f"priority for {response} must be an integer")
    # 提交顺序 index 作为同优先级的稳定次序
    indexed = list(enumerate(responses))
    ordered = sorted(indexed, key=lambda pair: (-int(priorities[pair[1]]), pair[0]))
    order = tuple(response for _, response in ordered)
    top = int(priorities[order[0]])
    tied = tuple(response for response in order if int(priorities[response]) == top)
    return Adjudication(winner=order[0], order=order, tied=tied)


__all__ = ["Adjudication", "Tally", "adjudicate", "tally"]
