"""牌型字典的识别与比较（PDX01/PDX02，B 接口；具体牌型表由规则包提供）。

依据 [牌型字典与判定](新规则书/规则组织/02-牌型字典与判定.md)：
- **PDX01 识别**：输入字典与明确的实例集合，检查种类与数量，读取规则字段匹配，
  **返回全部匹配解释**；无匹配返回明确未匹配结果。
- **PDX02 比较**：输入同一比较规则下的两个识别结果，按字典配置返回
  大于 / 等于 / 小于 / **不可比较**。

本模块只实现**结构**：字典（哪些牌型、张数、读取字段、比较次序、压制关系）由规则包
以数据提供（属 A 的业务内容），模块不内置任何玩法数值。

边界（与规则书一致）：
- 分组**每张实例只参与一组**；本版**要求每张输入恰好使用一次**（全量覆盖）。
  部分子集识别（规则书提到的“参与范围与剩余成员”）尚未实现——留到某个规则包真正需要时再做。
- **全部合法分解都返回**：按配置的组次序逐个枚举候选并回溯，不是首次命中即返回；
  规格相同的组互换只算一次，但**实例分配不同仍是不同解释**。
- 自动主项由调用方按 `order` 显式选择（`primary`），与玩家选择分开。
- **比较键由内容决定，与输入顺序无关**：组内先按完整键元组取代表成员，再按组张数、
  该键元组确定主组。
- `distinct_groups` 只在**每组关键值由规格保证唯一**时有定义（`same_value=True` 或 `count==1`）；
  `count>1` 且 `same_value=False` 的组启用它会在**构造期明确拒绝**（多值组没有唯一组值，
  取首项会随排列改变结果）。多值组本身在 `distinct_groups=False` 下照常支持。
- 要求同类才能比较是默认；跨类压制必须由字典显式声明，否则返回**不可比较**。
- **比较只允许同一字典同一版本**：结果携带来源身份，外来记录明确拒绝。
- **通配（wildcard）本版未支持**：显式启用会被明确拒绝，普通牌型照常运行。
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.predicates import EvalError, consecutive

GREATER = "greater"
EQUAL = "equal"
LESS = "less"
INCOMPARABLE = "incomparable"

#: 比较键取值规则（牌型可配，不硬编码）
KEY_RULES = ("dominant", "max", "min")


@dataclass(frozen=True)
class GroupSpec:
    """一组：`count` 张，组内按 `field` 是否同值。

    `allowed` 非空时，组内每个成员的该字段值必须取自该集合（如"王炸"只允许大小王）。
    """
    count: int
    field: str = "rank"
    same_value: bool = True
    allowed: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.count <= 0:
            raise BusinessFailure("BUSINESS-001", "group count must be positive")
        if not self.field:
            raise BusinessFailure("BUSINESS-001", "group field required")


@dataclass(frozen=True)
class SequenceSpec:
    """连续序列：`length` 张，`field` 的次序索引按 `step` 递增且互不相同。

    `allowed` 非空时，序列中每个成员的该字段值必须取自该集合
    （如斗地主顺子不得含 2 与大小王）。
    """
    length: int
    field: str = "rank"
    step: int = 1
    allowed: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.length <= 0:
            raise BusinessFailure("BUSINESS-001", "sequence length must be positive")
        if self.step <= 0:
            raise BusinessFailure("BUSINESS-001", "sequence step must be positive")
        if not self.field:
            raise BusinessFailure("BUSINESS-001", "sequence field required")


@dataclass(frozen=True)
class PatternDefinition:
    """一个牌型的识别配置。

    `groups` 与 `sequence` 二选一；`distinct_groups` 要求不同组的关键值互不相同
    （用于区分「三带一」与「炸弹」这类只看张数会混淆的组合）。
    """
    pattern_id: str
    order: int = 0                     # 匹配/自动主项的字典次序
    tier: int = 0                      # 牌型等级（跨类比较时才用）
    groups: tuple[GroupSpec, ...] = ()
    sequence: SequenceSpec | None = None
    distinct_groups: bool = False
    group_keys_consecutive: bool = False   # 各组关键值须构成连续序列（连对/飞机）
    allow_wild: bool = False
    compare_fields: tuple[str, ...] = ("rank",)
    key_rule: str = "dominant"          # 比较键取值规则：dominant / max / min

    def __post_init__(self) -> None:
        if not self.pattern_id:
            raise BusinessFailure("BUSINESS-001", "pattern id required")
        if bool(self.groups) == bool(self.sequence is not None):
            raise BusinessFailure("BUSINESS-001",
                                  f"pattern {self.pattern_id} needs groups xor sequence")
        if self.key_rule not in KEY_RULES:
            raise BusinessFailure("BUSINESS-001",
                                  f"unknown key rule {self.key_rule} for {self.pattern_id}")
        if self.group_keys_consecutive and not self.groups:
            # 纯序列没有"组键"这个概念，把该开关放在序列上属配置错误
            raise BusinessFailure(
                "BUSINESS-001",
                f"group_keys_consecutive needs groups: {self.pattern_id}")
        # EC-02b：distinct_groups 与 group_keys_consecutive **共用同一前提**——
        # 组字段一致，且每组的关键值由规格保证唯一（same_value=True 或 count==1）。
        # 没有唯一组键的混合组不得隐式读取 group[0]；当前接口没有显式聚合投影，
        # 因此构造期明确拒绝，而不是随排列给出不同结果。
        if (self.distinct_groups or self.group_keys_consecutive) and self.groups:
            fields = {spec.field for spec in self.groups}
            if len(fields) > 1:
                # 语义含糊时不猜：明确拒绝，避免"用第一组的字段判定所有组"
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"group key condition needs one shared field: {self.pattern_id}")
            for spec in self.groups:
                if spec.count > 1 and not spec.same_value:
                    raise BusinessFailure(
                        "BUSINESS-001",
                        f"group key condition needs a unique group value: {self.pattern_id} "
                        f"(group count={spec.count}, same_value=False)")
        if self.allow_wild:
            # R17-03：本版未支持通配。显式启用必须明确失败，
            # 不能默认关掉开关却让显式 True 进入错误路径。
            raise BusinessFailure(
                "BUSINESS-001",
                f"wildcard patterns are not supported yet: {self.pattern_id}")

    def expected_count(self) -> int:
        if self.sequence is not None:
            return self.sequence.length
        return sum(group.count for group in self.groups)


@dataclass(frozen=True)
class PatternDictionary:
    """判定配置：牌型集合、读取字段的次序、压制关系。"""
    dictionary_id: str
    version: str
    rank_order: tuple[str, ...]                 # 枚举比较次序（用于关键字段比较）
    patterns: tuple[PatternDefinition, ...]
    suppressions: frozenset[tuple[str, str]] = frozenset()   # (压制方, 被压制方)
    cross_tier_compare: bool = False            # 不同牌型按 tier 比较（否则不可比较）
    wildcard_field: str | None = None           # 本版未支持：声明即拒绝
    wildcard_values: tuple[str, ...] = ()
    rank_fields: tuple[str, ...] = ("rank",)     # 按 `rank_order` 列举的字段

    def __post_init__(self) -> None:
        if not self.dictionary_id:
            raise BusinessFailure("BUSINESS-001", "dictionary id required")
        if not self.patterns:
            raise BusinessFailure("BUSINESS-001", "dictionary needs at least one pattern")
        ids = [pattern.pattern_id for pattern in self.patterns]
        if len(set(ids)) != len(ids):
            raise BusinessFailure("BUSINESS-001", "duplicate pattern id in dictionary")
        for _left, right in self.suppressions:
            if right not in ids:
                raise BusinessFailure(
                    "BUSINESS-001", f"suppression target not in dictionary: {right}")
        # 比较只能按**已声明次序**的字段进行。若 compare_fields 含未列举字段
        # （如只有点数次序却要按花色比较），识别能过但 compare 会在取值时才失败，
        # 错误离原因很远；这里在构造期就说清。
        for pattern in self.patterns:
            unknown = [name for name in pattern.compare_fields
                       if name not in self.rank_fields]
            if unknown:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"compare field without declared order: {unknown} "
                    f"in {pattern.pattern_id}")
        if self.wildcard_field is not None or self.wildcard_values:
            # R17-03：通配整条能力未实现，声明即拒绝（避免"字段存在=功能可用"的误解）
            raise BusinessFailure(
                "BUSINESS-001",
                "wildcard dictionaries are not supported yet (capability disabled)")

    def pattern(self, pattern_id: str) -> PatternDefinition:
        for item in self.patterns:
            if item.pattern_id == pattern_id:
                return item
        raise BusinessFailure("BUSINESS-001", f"unknown pattern {pattern_id}")

    def rank_index(self, value: str) -> int:
        try:
            return self.rank_order.index(value)
        except ValueError as error:
            raise BusinessFailure("BUSINESS-001",
                                  f"value not in rank order: {value}") from error


@dataclass(frozen=True)
class PatternMatch:
    """一条匹配解释：牌型 + 参与实例 + 关键比较字段快照 + 分组 + 说明 + 来源身份。"""
    pattern_id: str
    tier: int
    order: int
    members: tuple[str, ...]
    compare_keys: tuple[tuple[str, str], ...]
    groups: tuple[tuple[str, ...], ...] = ()
    note: str = ""
    # 来源身份：来自哪份字典/版本，供 compare 与 primary 校验"同一比较规则"
    dictionary_id: str = ""
    dictionary_version: str = ""


def _value_of(index: Mapping[str, Mapping[str, object]], member: str, field: str) -> str:
    record = index.get(member)
    if record is None:
        raise BusinessFailure("BUSINESS-001", f"unknown member {member}")
    value = record.get(field)
    if not isinstance(value, str) or not value:
        raise BusinessFailure("BUSINESS-001",
                              f"member {member} has no readable field {field}")
    return value


def _rank_of(dictionary: PatternDictionary, value: str) -> int:
    return dictionary.rank_index(value) if value in dictionary.rank_order else -1


def _content_key(dictionary: PatternDictionary,
                 index: Mapping[str, Mapping[str, object]],
                 member: str,
                 fields: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """从**同一成员**取完整键元组，避免逐字段拼出不存在的牌。"""
    return tuple((field_name, _value_of(index, member, field_name))
                 for field_name in fields)


def _signature(dictionary: PatternDictionary,
               key: Sequence[tuple[str, str]]) -> tuple[int, ...]:
    return tuple(_rank_of(dictionary, value) for _field, value in key)


def _group_order_key(dictionary: PatternDictionary,
                     index: Mapping[str, Mapping[str, object]],
                     group: Sequence[str],
                     fields: Sequence[str]) -> tuple[int, tuple[int, ...]]:
    """组的排序键：(组内代表成员的完整键元组签名,)。代表成员按签名最大选取。"""
    best: tuple[int, ...] | None = None
    for member in group:
        sig = _signature(dictionary, _content_key(dictionary, index, member, fields))
        if best is None or sig > best:
            best = sig
    return (len(group), best if best is not None else ())


def _satisfies(dictionary: PatternDictionary,
               index: Mapping[str, Mapping[str, object]],
               spec: GroupSpec, group: Sequence[str]) -> bool:
    values = {_value_of(index, member, spec.field) for member in group}
    if spec.allowed and not values <= set(spec.allowed):
        return False
    if not spec.same_value:
        return True
    return len(values) == 1


def _enumerate_decompositions(dictionary: PatternDictionary,
                              index: Mapping[str, Mapping[str, object]],
                              members: Sequence[str],
                              pattern: PatternDefinition) -> list[tuple[tuple[str, ...], ...]]:
    """枚举**全部**合法分组：按配置组次序逐个枚举候选并回溯。

    规格相同的组互换只算一次；实例分配不同仍是不同解释。
    """
    specs = list(pattern.groups)
    positions = list(range(len(members)))
    found: list[tuple[tuple[str, ...], ...]] = []

    def recurse(spec_index: int, remaining: list[int],
                acc: list[tuple[str, ...]]) -> None:
        if spec_index == len(specs):
            if not remaining:                      # 全量覆盖
                found.append(tuple(acc))
            return
        spec = specs[spec_index]
        for combo in combinations(remaining, spec.count):
            group = tuple(members[position] for position in combo)
            if not _satisfies(dictionary, index, spec, group):
                continue
            rest = [position for position in remaining if position not in combo]
            acc.append(group)
            recurse(spec_index + 1, rest, acc)     # 失败/穷尽后回溯
            acc.pop()

    recurse(0, positions, [])
    return found


def _group_keys(index: Mapping[str, Mapping[str, object]],
                pattern: PatternDefinition,
                groups: Sequence[Sequence[str]]) -> list[str]:
    """唯一的**组键投影**入口（EC-02b）。

    构造期已保证每组关键值唯一（same_value=True 或 count==1），所以这里取
    组首成员是安全的；本函数是该假设的**唯一**读取点，不要在其他地方再写
    `group[0]`。将来若支持显式聚合（如 max），只在此处替换投影方式。
    """
    field_name = pattern.groups[0].field
    return [_value_of(index, group[0], field_name) for group in groups]


def _group_spec_identity(spec: GroupSpec) -> tuple:
    """组的**完整规格标识**（EC-02c）。

    参与匹配的组内约束都必须进入这里；只按 (count, field, same_value) 会把
    `allowed` 不同的两种角色合并，从而丢掉合法分配。`allowed` 是集合语义，
    去重后排序即可；空元组表示"不附加允许值约束"，与"空允许集合"不同义。
    """
    return (spec.count, spec.field, spec.same_value,
            tuple(sorted(set(spec.allowed))))


def _decomposition_key(pattern: PatternDefinition,
                       groups: Sequence[Sequence[str]]) -> tuple:
    """规范化键：只合并**同规格组**的互换，保留不同实例分配。"""
    classes: dict[tuple, list[tuple[str, ...]]] = {}
    for spec, group in zip(pattern.groups, groups):
        classes.setdefault(_group_spec_identity(spec), []).append(tuple(sorted(group)))
    return tuple(sorted((marker, tuple(sorted(items)))
                        for marker, items in classes.items()))


def _compare_keys(dictionary: PatternDictionary,
                  index: Mapping[str, Mapping[str, object]],
                  pattern: PatternDefinition,
                  groups: Sequence[Sequence[str]],
                  members: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """比较键由**内容**决定，与输入顺序无关。

    - `dominant`（默认）：组内先按完整键元组取代表成员，再按（组张数, 该键元组）取主组；
      序列没有主组概念，等价于 `max`。
    - `max` / `min`：在全部参与实例中取键元组最大/最小者。
    """
    fields = pattern.compare_fields
    use_dominant = (pattern.key_rule == "dominant"
                    and pattern.sequence is None and bool(groups))
    if use_dominant:
        best_group: Sequence[str] | None = None
        best_key: tuple[int, tuple[int, ...]] | None = None
        for group in groups:
            if not group:
                continue
            candidate = _group_order_key(dictionary, index, group, fields)
            if best_key is None or candidate > best_key:
                best_key, best_group = candidate, group
        if best_group is None:
            raise BusinessFailure("BUSINESS-001", "no group to derive compare key")
        representative = max(
            best_group,
            key=lambda member: _signature(dictionary,
                                          _content_key(dictionary, index, member, fields)))
        return _content_key(dictionary, index, representative, fields)

    pool = [member for group in groups for member in group] or list(members)
    if not pool:
        raise BusinessFailure("BUSINESS-001", "no member to derive compare key")
    choose_max = pattern.key_rule != "min"
    representative = (max if choose_max else min)(
        pool,
        key=lambda member: _signature(dictionary,
                                      _content_key(dictionary, index, member, fields)))
    return _content_key(dictionary, index, representative, fields)


def _note_for(pattern: PatternDefinition, groups: Sequence[Sequence[str]]) -> str:
    """PDX01 要求结果含“匹配说明”：这里给出分组构成（或序列形态）。"""
    if pattern.sequence is not None:
        return f"sequence len={pattern.sequence.length} step={pattern.sequence.step}"
    return "groups=" + "+".join(str(len(group)) for group in groups)


def recognize(dictionary: PatternDictionary,
              index: Mapping[str, Mapping[str, object]],
              members: Sequence[str]) -> tuple[PatternMatch, ...]:
    """PDX01：返回**全部**匹配解释（按字典 `order` 升序）；无匹配返回空元组。"""
    chosen_members = list(members)
    if not chosen_members:
        raise BusinessFailure("BUSINESS-001", "recognition needs at least one member")
    if len(set(chosen_members)) != len(chosen_members):
        raise BusinessFailure("BUSINESS-001", "duplicate member in recognition input")

    # 早失败：按 `rank_order` 列举的字段必须落在枚举内，否则到比较阶段才炸。
    # QA-EC03-01：序列可以声明**自定义 field**（如 color），这些字段同样按
    # `rank_order` 取值，必须一并校验——否则 unknown 值会绕过这里、
    # 在适配层被当成「不匹配」，上层就分不清配置错误与正常无匹配。
    checked_fields = set(dictionary.rank_fields)
    for pattern in dictionary.patterns:
        if pattern.sequence is not None and pattern.sequence.field:
            checked_fields.add(pattern.sequence.field)
    for member in chosen_members:
        record = index.get(member)
        if record is None:
            raise BusinessFailure("BUSINESS-001", f"unknown member {member}")
        for field_name in checked_fields:
            if field_name not in record:
                continue
            value = record[field_name]
            if isinstance(value, str) and value and value not in dictionary.rank_order:
                raise BusinessFailure(
                    "BUSINESS-001",
                    f"value not in rank order for field {field_name}: {value}")

    matches: list[PatternMatch] = []
    for pattern in dictionary.patterns:
        if len(chosen_members) != pattern.expected_count():
            continue
        if pattern.sequence is not None:
            found = _match_sequence(dictionary, index, chosen_members, pattern)
            if found is None:
                continue
            groups: tuple[tuple[str, ...], ...] = (tuple(chosen_members),)
            keys = _compare_keys(dictionary, index, pattern, groups, chosen_members)
            matches.append(PatternMatch(
                pattern_id=pattern.pattern_id, tier=pattern.tier,
                order=pattern.order, members=tuple(chosen_members),
                compare_keys=keys, groups=groups,
                note=_note_for(pattern, groups),
                dictionary_id=dictionary.dictionary_id,
                dictionary_version=dictionary.version))
            continue

        seen: set[tuple] = set()
        for groups in _enumerate_decompositions(dictionary, index, chosen_members, pattern):
            if pattern.distinct_groups or pattern.group_keys_consecutive:
                keys = _group_keys(index, pattern, groups)
                if pattern.distinct_groups and len(set(keys)) != len(keys):
                    continue
                if pattern.group_keys_consecutive:
                    # 组键连续也必须走**同一个** `consecutive`（QA-EC03-01）：
                    # 自行排序求差是第二份实现，两处判据会分叉。
                    verdict = consecutive(tuple(keys),
                                          tuple(dictionary.rank_order), 1)
                    if isinstance(verdict, EvalError):
                        raise BusinessFailure(
                            "BUSINESS-001",
                            f"pattern {pattern.pattern_id} group keys: {verdict.reason}")
                    if verdict is not True:
                        continue                  # 组键须互异且步长 1 连续
            marker = _decomposition_key(pattern, groups)
            if marker in seen:                    # 同规格组互换，算一次
                continue
            seen.add(marker)
            keys = _compare_keys(dictionary, index, pattern, groups, chosen_members)
            matches.append(PatternMatch(
                pattern_id=pattern.pattern_id, tier=pattern.tier,
                order=pattern.order, members=tuple(chosen_members),
                compare_keys=keys, groups=groups,
                note=_note_for(pattern, groups),
                dictionary_id=dictionary.dictionary_id,
                dictionary_version=dictionary.version))

    matches.sort(key=lambda item: (item.order, item.pattern_id))
    return tuple(matches)


def _match_sequence(dictionary: PatternDictionary,
                    index: Mapping[str, Mapping[str, object]],
                    members: Sequence[str],
                    pattern: PatternDefinition) -> tuple[str, ...] | None:
    spec = pattern.sequence
    assert spec is not None
    if len(members) != spec.length:
        return None
    raw_values = [_value_of(index, member, spec.field) for member in members]
    if spec.allowed and not set(raw_values) <= set(spec.allowed):
        return None
    # EC-03 / QA-EC03-01：连续判断复用**同一基础工具** `consecutive`，
    # 并区分三种结果——错误不能伪装成「不匹配」：
    #   True  -> 命中
    #   False -> 正常不匹配，返回 None
    #   错误  -> 沿 BusinessFailure 抛出，让上层区分配置错误与无匹配
    order = tuple(dictionary.rank_order)
    result = consecutive(tuple(raw_values), order, spec.step)
    if isinstance(result, EvalError):
        raise BusinessFailure(
            "BUSINESS-001",
            f"pattern {pattern.pattern_id} sequence: {result.reason}")
    if result is not True:
        return None
    return tuple(members)


def _check_source(dictionary: PatternDictionary, match: PatternMatch) -> None:
    """PDX02 前提：结果必须来自**当前同一字典同一版本**。"""
    if match.dictionary_id != dictionary.dictionary_id:
        raise BusinessFailure(
            "BUSINESS-001",
            f"match from another dictionary: {match.dictionary_id or '(none)'}")
    if match.dictionary_version != dictionary.version:
        raise BusinessFailure(
            "BUSINESS-001",
            f"match from another dictionary version: {match.dictionary_version or '(none)'}")


def primary(dictionary: PatternDictionary,
            matches: Sequence[PatternMatch]) -> PatternMatch | None:
    """自动主项：按字典 `order` 取首个；调用方须显式声明用途（规则书 PDX01）。"""
    if not matches:
        return None
    for match in matches:
        _check_source(dictionary, match)
    return sorted(matches, key=lambda item: (item.order, item.pattern_id))[0]


def compare(dictionary: PatternDictionary, left: PatternMatch,
            right: PatternMatch) -> str:
    """PDX02：返回 greater/equal/less/incomparable。"""
    for match in (left, right):
        dictionary.pattern(match.pattern_id)      # 校验牌型属于本字典
        _check_source(dictionary, match)          # 校验同一字典同一版本

    if left.pattern_id == right.pattern_id:
        pattern = dictionary.pattern(left.pattern_id)
        for field_name in pattern.compare_fields:
            left_value = next((value for name, value in left.compare_keys
                               if name == field_name), None)
            right_value = next((value for name, value in right.compare_keys
                                if name == field_name), None)
            if left_value is None or right_value is None:
                return INCOMPARABLE
            gap = dictionary.rank_index(left_value) - dictionary.rank_index(right_value)
            if gap > 0:
                return GREATER
            if gap < 0:
                return LESS
        return EQUAL

    # 同类才能比较是默认；跨类只认显式压制关系
    if (left.pattern_id, right.pattern_id) in dictionary.suppressions:
        return GREATER
    if (right.pattern_id, left.pattern_id) in dictionary.suppressions:
        return LESS
    if dictionary.cross_tier_compare:
        if left.tier > right.tier:
            return GREATER
        if left.tier < right.tier:
            return LESS
        return EQUAL
    return INCOMPARABLE


__all__ = [
    "EQUAL", "GREATER", "INCOMPARABLE", "KEY_RULES", "LESS",
    "GroupSpec", "PatternDefinition", "PatternDictionary", "PatternMatch",
    "SequenceSpec", "compare", "primary", "recognize",
]
