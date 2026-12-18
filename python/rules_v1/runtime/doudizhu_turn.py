"""17C 斗地主出牌回合：合法出牌判定与比大小。

业务依据：G01 斗地主（场景调研）；牌型与比较规则来自**规则包给出的字典**，
本模块不内置任何牌型表。

**本模块只做出牌机制**：能不能出、是否压过上家。不含叫地主与底分、倍数与封顶、
终局结算（均属 A 的产品数值）。

关键语义（判定章 PDX01/PDX02）：
- `recognize` 返回**全部**解释；本模块**不预先取主项**（R30-04）。
  先按桌面筛出合法解释，唯一合法直接用，多项合法交给玩家选择。
  提前 `primary()` 会把唯一能压过桌面的解释丢掉。
- `compare` 是**四值**结果 `greater|equal|less|incomparable`，**不是布尔**：
  「压得住」必须显式 `== "greater"`，写成 `!= "less"` 会把 `incomparable` 误判为可压。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.pattern_dictionary import (
    PatternDictionary, PatternMatch, compare, recognize,
)


@dataclass(frozen=True)
class PlayResult:
    """一次出牌判定的结果。

    `candidates` 是**筛过桌面约束之后**的合法解释（`choice` 只能取自其中）。
    `requires_choice` 为真时 `accepted` 为假，表示「尚未选定」，
    **不是**「牌不合法」——两者对玩家的含义完全不同。
    """
    accepted: bool
    reason: str
    pattern_id: str | None = None
    relation: str | None = None          # greater / equal / less / incomparable
    candidates: tuple[PatternMatch, ...] = ()
    requires_choice: bool = False
    chosen: PatternMatch | None = None


def _interpretations(dictionary: PatternDictionary,
                     index: Mapping[str, Mapping[str, object]],
                     members: Sequence[str]) -> tuple[PatternMatch, ...]:
    """返回**全部**解释，不提前缩成一个（R30-04 / PDX01）。"""
    return recognize(dictionary, index, tuple(members))


def _legal(dictionary: PatternDictionary,
           matches: Sequence[PatternMatch],
           table: PatternMatch | None) -> tuple[PatternMatch, ...]:
    """按桌面筛出合法解释。领出时全部声明牌型都合法。"""
    if table is None:
        return tuple(matches)
    return tuple(item for item in matches if compare(dictionary, item, table) == "greater")


def play(dictionary: PatternDictionary,
         index: Mapping[str, Mapping[str, object]],
         members: Sequence[str],
         table: PatternMatch | None = None,
         *,
         choice: PatternMatch | None = None) -> PlayResult:
    """判定一次出牌。

    `table` 是桌面上待压的牌；`None` 表示本轮由你领出，任意合法牌型均可。
    `choice` 是玩家在多项合法解释中选定的那一项；必须**等于**本次重新求得的
    合法记录之一——只凭 `pattern_id` 相同不足以通过（分组或字典版本可能不同）。
    """
    if not members:
        return PlayResult(accepted=False, reason="no cards played")
    if len(set(members)) != len(members):
        return PlayResult(accepted=False, reason="duplicate card in play")

    for member in members:
        if member not in index:
            raise BusinessFailure("BUSINESS-001", f"unknown card {member}")

    matches = _interpretations(dictionary, index, members)
    if not matches:
        return PlayResult(accepted=False, reason="cards do not form a declared pattern")

    legal = _legal(dictionary, matches, table)
    if not legal:
        # 没有任何解释能压。此时**没有合法候选**：`candidates` 必须为空，
        # 否则调用方会把「全部匹配」误当成可选项（R31-01）。
        first = matches[0]
        relation = compare(dictionary, first, table) if table is not None else "less"
        reason = ("incomparable: the dictionary declares no suppression"
                  if relation == "incomparable"
                  else f"does not beat the table ({relation})")
        return PlayResult(accepted=False, reason=reason,
                          pattern_id=first.pattern_id, relation=relation,
                          candidates=())

    # **先校验显式选择**，再做「恰一合法自动采用」（R31-01）。
    # 顺序反了会把玩家提交的解释悄悄替换成当前合法项：
    # 只剩 A 合法时，传不可比的 B 或旧版本的 A 都会被当成 A 接受。
    if choice is not None:
        picked = next((item for item in legal if item == choice), None)
        if picked is None:
            raise BusinessFailure(
                "BUSINESS-001",
                "chosen interpretation is not one of the legal candidates")
        relation = compare(dictionary, picked, table) if table is not None else None
        return PlayResult(accepted=True, reason="player chose an interpretation",
                          pattern_id=picked.pattern_id, relation=relation,
                          candidates=legal, chosen=picked)

    if len(legal) == 1:
        only = legal[0]
        relation = compare(dictionary, only, table) if table is not None else None
        return PlayResult(accepted=True,
                          reason="leads the round" if table is None else "beats the table",
                          pattern_id=only.pattern_id, relation=relation,
                          candidates=(only,), chosen=only)

    # 多项合法且未选择：不替玩家挑。accepted=False 表示「待选择」，不是「不合法」。
    # **pattern_id / relation 必须为 None**（R32-04）：这里还没有发生比较，
    # 给出"greater"会让调用方把它当成已选主项直接使用。
    return PlayResult(accepted=False,
                      reason="multiple legal interpretations; choose one",
                      pattern_id=None, relation=None,
                      candidates=legal, requires_choice=True)

    picked = None


__all__ = ["PlayResult", "play"]
