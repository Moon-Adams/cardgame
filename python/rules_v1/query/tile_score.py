"""Frozen 34-kind tile evaluations for a four-group wall with seven honor ranks.

Ordinal ranges come from the editor's sequence suits and honor order. All
calculations use copies of values, never the live zones or the action list.
"""
from collections import Counter
from functools import lru_cache

from .pattern_score import _node_value, _round

ENDS = frozenset((0, 8, 9, 17, 18, 26))
OUTSIDE = ENDS | frozenset(range(27, 34))
GREEN = frozenset((19, 20, 21, 23, 25, 32))
BANDS = (
    ("立直", "一发", "门清自摸", "断幺九", "平和", "一杯口", "座风", "场风", "白", "发", "中",
     "抢杠", "岭上", "海底", "河底"),
    ("双立直", "七对", "对对", "三暗刻", "三杠", "三色同刻", "混老头", "小三元", "三色同顺", "一气通贯", "混全带幺九"),
    ("二杯口", "纯全带幺九", "混一色"), (), (), ("清一色",))
HAN = {tag: i for i, names in enumerate(BANDS, 1) for tag in names}
LIMITS = ("国士", "四暗刻", "大三元", "小四喜", "大四喜", "字一色", "绿一色", "清老头", "九莲", "四杠", "天和", "地和")
REDUCED = frozenset(("三色同顺", "一气通贯", "混全带幺九", "纯全带幺九", "混一色", "清一色"))


def successor(i):
    if i < 27:
        return i - 8 if i % 9 == 8 else i + 1
    return {30: 27, 33: 31}.get(i, i + 1)


@lru_cache(maxsize=16384)
def _blocks(tiles):
    """At most four groups. Always consume the first tile to avoid permutations."""
    if not tiles:
        return ((),)
    t = tiles[0]
    found = []
    if tiles[2] == t:
        found.extend((("triplet", t),) + rest for rest in _blocks(tiles[3:]))
    if t < 27 and t % 9 < 7 and t + 1 in tiles and t + 2 in tiles:
        remaining = list(tiles[1:])
        remaining.remove(t + 1)
        remaining.remove(t + 2)
        found.extend((("run", t),) + rest for rest in _blocks(tuple(remaining)))
    return tuple(found)


@lru_cache(maxsize=16384)
def shapes(tiles):
    """Sorted concealed ordinals including winning tile, after subtracting fixed sets."""
    result = []
    if len(tiles) % 3 != 2 or len(tiles) > 14:
        return ()
    counts = Counter(tiles)
    if len(tiles) == 14:
        if counts.keys() == OUTSIDE:
            result.append(("国士", None, ()))
        if len(counts) == 7 and all(n == 2 for n in counts.values()):
            result.append(("七对", None, ()))
    for head, n in counts.items():
        if n >= 2:
            i = tiles.index(head)
            for parts in _blocks(tiles[:i] + tiles[i+2:]):
                result.append(("普通", head, parts))
    return tuple(result)


@lru_cache(maxsize=8192)
def waits(tiles, fixed=()):
    """Sorted concealed tiles before winning. Count exposed tiles for the copy limit."""
    if len(tiles) % 3 != 1:
        return frozenset()
    counts = Counter(tiles + fixed)
    # A winning tile must already occur or be in reach of a sequence or orphan.
    near = set(tiles)
    for t in tiles:
        if t < 27:
            near.update(i for i in (t-2, t-1, t+1, t+2) if i // 9 == t // 9)
    if len(tiles) == 13 and len(OUTSIDE.intersection(tiles)) >= 12:
        near.update(OUTSIDE)
    return frozenset(i for i in near if counts[i] < 4 and shapes(tuple(sorted((*tiles, i)))))


def _winning_groups(winner, head, parts):
    if head is None or winner == head:
        yield -1
    for n, (kind, key) in enumerate(parts):
        if key == winner or (kind == "run" and key < winner <= key + 2):
            yield n


def _base(fu, han, natural):
    if natural:
        return 8000 * natural
    if han < 5:
        return min(2000, fu * (1 << (han + 2)))
    tiers = [(5, 2000), (6, 3000), (8, 4000), (11, 6000), (13, 8000)]
    node = dict(op="tier", input="han", tiers=[dict(min=k, value=v) for k, v in tiers])
    return _node_value(node, {"han": dict(value=han)}, {}, "/wall/points")


def shares(base, dealer, tsumo, repeat=0):
    """Payer amounts: single discarder, or the three payers with dealer first if present."""
    factors = ((2, 2, 2) if dealer else (2, 1, 1)) if tsumo else ((6,) if dealer else (4,))
    return [_round(base * factor, 100, "ceil") + repeat * (100 if tsumo else 300)
            for factor in factors]


def _nine(tiles):
    return (len(tiles) == 14 and tiles[-1] < 27 and tiles[0] // 9 == tiles[-1] // 9
            and not (Counter([0, 0, 8, 8, *range(9)]) - Counter(i % 9 for i in tiles)))


def _ordinary(shape, winning, facts, fixed, tags):
    _, pair, parts = shape
    groups = [(*part, index == winning and not facts["tsumo"]) for index, part in enumerate(parts)]
    groups.extend((m["kind"], min(m["tiles"]), m["open"]) for m in fixed)
    runs = Counter(key for kind, key, _ in groups if kind == "run")
    sets = {key for kind, key, _ in groups if kind != "run"}
    dark = sum(1 for kind, _, exposed in groups if kind != "run" and not exposed)
    kongs = sum(kind == "quad" for kind, *_ in groups)
    winds, dragons = len(sets & set(range(27, 31))), len(sets & {31, 32, 33})
    if dark >= 3:
        tags.add("四暗刻" if dark == 4 else "三暗刻")
    if kongs >= 3:
        tags.add("四杠" if kongs == 4 else "三杠")
    if dragons == 3:
        tags.add("大三元")
    elif dragons == 2 and pair >= 31:
        tags.add("小三元")
    if winds == 4:
        tags.add("大四喜")
    elif winds == 3 and 27 <= pair <= 30:
        tags.add("小四喜")
    honors = [("白", 31), ("发", 32), ("中", 33), ("座风", facts["seat"]), ("场风", facts["wind"])]
    tags.update(name for name, tile in honors if tile in sets)
    pair_fu = 2 * sum(pair == tile for _, tile in honors)
    if not runs:
        tags.add("对对")
    if any({i, i+9, i+18} <= sets for i in range(9)):
        tags.add("三色同刻")
    if any({i, i+9, i+18} <= runs.keys() for i in range(7)):
        tags.add("三色同顺")
    if any({i, i+3, i+6} <= runs.keys() for i in (0, 9, 18)):
        tags.add("一气通贯")
    pairs = sum(n // 2 for n in runs.values())
    if facts["closed"] and pairs:
        tags.add("二杯口" if pairs == 2 else "一杯口")
    if (runs and pair in OUTSIDE and sets <= OUTSIDE and all(k % 9 in (0, 6) for k in runs)):
        tags.add("混全带幺九" if pair >= 27 or any(k >= 27 for k in sets) else "纯全带幺九")
    wait_fu = 2 if winning < 0 else 0
    if winning >= 0 and parts[winning][0] == "run":
        start = parts[winning][1]
        win = facts["win"]
        if win == start+1 or (start % 9 == 0 and win == start+2) or (start % 9 == 6 and win == start):
            wait_fu = 2
    if facts["closed"] and not sets and not pair_fu and not wait_fu:
        tags.add("平和")
        return 20 if facts["tsumo"] else 30
    fu = 20 + pair_fu + wait_fu + (2 if facts["tsumo"] else 10 if facts["closed"] else 0)
    for kind, key, exposed in groups:
        if kind != "run":
            fu += (8 if kind == "quad" else 2) * (1 if exposed else 2) * (2 if key in OUTSIDE else 1)
    return max(30, _round(fu, 10, "ceil"))


def evaluate(tiles, fixed, facts, rules):
    """Return the most valuable legal explanation. Ties preserve enumeration order."""
    tiles = tuple(sorted(tiles))
    all_tiles = tiles + tuple(k for meld in fixed for k in meld["tiles"])
    if len(tiles) + 3 * len(fixed) != 14 or max(Counter(all_tiles).values()) > 4:
        return None
    closed = not any(m["open"] for m in fixed)
    facts = dict(facts, closed=closed)
    kinds = set(all_tiles)
    enabled = set(rules["yakuDeclarations"])
    units = rules["settlement"]["han"]
    suits = {i // 9 for i in kinds if i < 27}
    common = set(facts["situational"])
    if facts["tsumo"] and closed:
        common.add("门清自摸")
    if kinds.isdisjoint(OUTSIDE):
        common.add("断幺九")
    if kinds <= OUTSIDE:
        common.add("混老头")
    if kinds <= ENDS:
        common.add("清老头")
    if kinds <= GREEN:
        common.add("绿一色")
    if not suits:
        common.add("字一色")
    if len(suits) == 1:
        common.add("混一色" if max(kinds) >= 27 else "清一色")
    if _nine(tiles):
        common.add("九莲")
    dora = sum(all_tiles.count(successor(i)) for i in facts["indicators"])
    best = None
    for shape in shapes(tiles):
        layout, head, parts = shape
        if facts.get("orphansOnly") and layout != "国士":
            continue
        for slot in _winning_groups(facts["win"], head, parts):
            tags = set(common)
            if layout == "普通":
                fu = _ordinary(shape, slot, facts, fixed, tags)
            else:
                tags.add(layout)
                fu = 25 if layout == "七对" else 0
            tags &= enabled
            limits = tags.intersection(LIMITS)
            if not tags:
                continue
            if limits:
                terms = dict.fromkeys(sorted(limits), 1)
                han = 0
            else:
                terms = {name: units[name] - int(not closed and name in REDUCED) for name in sorted(tags)}
                if sum(terms.values()) < 1:
                    continue
                if dora:
                    terms["宝牌"] = dora
                han = sum(terms.values())
            base = _base(fu, han, len(limits))
            receipts = shares(base, facts["seat"] == 27, facts["tsumo"])
            if best is None or sum(receipts) > best["amount"]:
                best = dict(layout=layout, pair=head, groups=[list(group) for group in parts],
                            winningGroup=slot, terms=terms, han=han, fu=fu, base=base,
                            limits=len(limits), amount=sum(receipts))
    return best
