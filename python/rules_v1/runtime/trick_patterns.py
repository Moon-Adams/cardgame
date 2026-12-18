"""Resolve a declared pattern with rank-bucket pruning for distinct groups."""
from dataclasses import replace

from ..compiler.pattern_config import projected, to_engine_dictionary
from ..query.pattern_dictionary import PatternMatch, _compare_keys, compare, recognize
from ..query.pattern_session import _work
from ..query.predicates import consecutive
from .card_table import require
from .penalty_rules import _value


def _bucket_groups(engine, pattern, index, members, run_groups, budget):
    """Every distinct rank must be consumed whole by exactly one group."""
    field = pattern.groups[0].field
    buckets = {}
    for member in members:
        buckets.setdefault(index[member][field], []).append(member)
    if len(buckets) != len(pattern.groups):
        return
    order = {value: engine.rank_index(value) for value in buckets}
    groups, used, last = [], set(), {}
    remaining = budget

    def visit(depth):
        nonlocal remaining
        if depth == len(pattern.groups):
            yield tuple(tuple(buckets[value]) for value in groups)
            return
        spec = pattern.groups[depth]
        # Core and wing are different roles even when their group specs coincide.
        role = depth < run_groups, spec
        previous = last.get(role)
        for value, bucket in buckets.items():
            remaining -= 1
            require(remaining >= 0, "所选牌组的枚举超过字典预算")
            if (value in used or len(bucket) != spec.count or spec.allowed and value not in spec.allowed
                    or previous is not None and order[value] <= order[previous]):
                continue
            last[role] = value
            used.add(value)
            groups.append(value)
            if depth + 1 != run_groups or consecutive(tuple(groups), engine.rank_order, 1) is True:
                yield from visit(depth + 1)
            groups.pop()
            used.remove(value)
        if previous is None:
            last.pop(role, None)
        else:
            last[role] = previous

    yield from visit(0)


def declared(runtime, board, cfg, row, cards, pattern_id, core, against):
    definition_row = next((item for item in row["definitions"] if item["id"] == pattern_id), None)
    require(definition_row and len(cards) == definition_row["memberCount"], "声明牌型与所选张数不符")
    engine = to_engine_dictionary(row)
    pattern = engine.pattern(pattern_id)
    index = {card: {field: projected(field, _value(runtime, board, card, field))
                    for field in row["readFields"]} for card in cards}
    configured_run = (cfg.get("coreRuns") or {}).get(pattern_id, 0)
    run_groups = configured_run or (len(pattern.groups) if pattern.group_keys_consecutive else 0)
    if pattern.distinct_groups and pattern.groups:
        candidates = []
        for groups in _bucket_groups(engine, pattern, index, cards, run_groups, row["maxWork"]):
            core_groups = groups[:configured_run] if configured_run else groups
            key = _compare_keys(engine, index, pattern, core_groups, cards)
            candidates.append(PatternMatch(pattern_id=pattern_id, tier=pattern.tier, order=pattern.order,
                                           members=tuple(cards), compare_keys=key, groups=groups,
                                           note=pattern_id, dictionary_id=engine.dictionary_id,
                                           dictionary_version=engine.version))
    else:
        single = {**row, "definitions": [definition_row]}
        require(_work(single, len(cards)) <= row["maxWork"], "所选牌组的枚举超过字典预算")
        candidates = recognize(replace(engine, patterns=(pattern,), suppressions=frozenset()), index, cards)

    if core not in (None, ""):
        field = cfg["coreField"]
        value = projected(field, core)
        candidates = [candidate for candidate in candidates if (field, value) in candidate.compare_keys]
    legal = [candidate for candidate in candidates
             if against is None or compare(engine, candidate, against) == "greater"]
    require(legal, "声明牌型或核心与所选手牌不符，或未压过桌面")
    require(len(legal) == 1, "该牌组有多个合法解释，请声明核心最高点")
    return legal[0]
