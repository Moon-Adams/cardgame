"""通用匹配判定（P4，TASK-17D 后续：B 侧接口）。

账本里 17D 的「颜色/数字/功能牌匹配判定」是 `partial`，备注写着“缺通用「匹配判定」查询；
可用查询表达式组合，需 B 定”。本模块把这条接口定下来并实现——**只定组合形式，不预设任何
牌面规则**（哪些颜色/数字/功能牌允许匹配仍由 A 提供）：

语义（B 决定，记入 docs/15）：
- `MatchRule(field, values)`：某属性取值属于给定集合即命中（单值等价于只含一个元素的集合）；
- `MatchSpec(rules, mode)`：`mode="all"` 要求所有规则命中，`mode="any"` 任一命中即可；
- `matches(attributes, spec)`：属性缺失视为**不命中**（不会因为缺字段而意外放行）；
  空规则集明确拒绝（否则 `all` 会恒真、`any` 会恒假，两种都容易造成静默错误）；
- 全部为不可变值对象，纯函数，无副作用。

范围边界：不定义牌面语义与优先级，也不替代 `query` 的表达式体系；A 给出“哪些值可匹配”之后，
由本模块负责组合判定。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure

MODES = ("all", "any")


@dataclass(frozen=True)
class MatchRule:
    """单条匹配规则：`field` 的取值属于 `values` 即命中。"""
    field: str
    values: tuple[object, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not self.field:
            raise BusinessFailure("BUSINESS-001", "match rule field required")
        if not self.values:
            raise BusinessFailure("BUSINESS-001",
                                  f"match rule needs at least one value: {self.field}")


@dataclass(frozen=True)
class MatchSpec:
    """组合规则：`all` 全命中、`any` 任一命中。"""
    rules: tuple[MatchRule, ...] = ()
    mode: str = "all"

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise BusinessFailure("BUSINESS-001", f"unknown match mode {self.mode}")
        if not self.rules:
            raise BusinessFailure("BUSINESS-001", "match spec requires at least one rule")

    def with_mode(self, mode: str) -> "MatchSpec":
        """换组合方式（返回新对象，不改原值）。"""
        return replace(self, mode=mode)


def matches(attributes: Mapping[str, object], spec: MatchSpec) -> bool:
    """按 `spec` 判定一组属性是否命中；缺失属性一律不命中。"""
    results: list[bool] = []
    for rule in spec.rules:
        if rule.field not in attributes:
            results.append(False)
            continue
        results.append(attributes[rule.field] in rule.values)
    return all(results) if spec.mode == "all" else any(results)


def rule(field: str, *values: object) -> MatchRule:
    """便捷构造（保持顺序）。"""
    return MatchRule(field=field, values=tuple(values))


def spec(*rules: MatchRule, mode: str = "all") -> MatchSpec:
    return MatchSpec(rules=tuple(rules), mode=mode)


__all__ = ["MODES", "MatchRule", "MatchSpec", "matches", "rule", "spec"]
