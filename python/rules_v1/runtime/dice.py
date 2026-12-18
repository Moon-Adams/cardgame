"""多骰掷点与步数（P4，TASK-17B 后续：多骰掷点接口）。

`movement.roll_dice` 只掷**一颗**骰子；飞行棋等规则需要“掷 N 颗、按某策略取步数”。取点策略本身是
业务规则（属 A），但“怎么掷、怎么校验、怎么表达结果”是接口问题，由 B 在此定下：

语义（B 决定，记入 docs/15）：
- `roll_many(rng, count, faces, strategy="sum") -> DiceRoll`：
  `count` 颗 `faces` 面骰，按 `strategy` 取步数——
  `sum`（求和）、`max`（取大）、`min`（取小）；`each` 保留每颗点数供规则逐颗解释（此时 `value` 为 0，
  调用方必须用 `dice` 而不是 `value`）；
- 校验：`count >= 1`、`faces >= 2`、策略在集合内；违反则 `BUSINESS-001`，**不消耗随机源以外的状态**；
- 同一随机源状态得到同一结果（可复现）；`DiceRoll` 不可变。

范围边界：不定义“几点算走几步”的业务公式（A），不定义连掷/重掷条件（A）；本模块只提供掷点与取点。
"""
from __future__ import annotations

from dataclasses import dataclass

from rules_v1.domain.errors import BusinessFailure

STRATEGIES = ("sum", "max", "min", "each")


@dataclass(frozen=True)
class DiceRoll:
    """一次掷骰结果：每颗点数、取点策略与步数。"""
    dice: tuple[int, ...]
    strategy: str
    value: int

    @property
    def count(self) -> int:
        return len(self.dice)


def roll_many(rng: object, count: int = 1, faces: int = 6,
              strategy: str = "sum") -> DiceRoll:
    """掷 `count` 颗 `faces` 面骰并按策略取点。"""
    if not isinstance(count, int) or count < 1:
        raise BusinessFailure("BUSINESS-001", "dice count must be a positive integer")
    if not isinstance(faces, int) or faces < 2:
        raise BusinessFailure("BUSINESS-001", "dice needs at least 2 faces")
    if strategy not in STRATEGIES:
        raise BusinessFailure("BUSINESS-001", f"unknown dice strategy {strategy}")

    dice = tuple(int(rng.randint(1, faces)) for _ in range(count))
    if strategy == "sum":
        value = sum(dice)
    elif strategy == "max":
        value = max(dice)
    elif strategy == "min":
        value = min(dice)
    else:  # each
        value = 0          # 逐颗解释时没有单一“步数”
    return DiceRoll(dice=dice, strategy=strategy, value=value)


__all__ = ["STRATEGIES", "DiceRoll", "roll_many"]
