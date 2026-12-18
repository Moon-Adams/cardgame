"""分组枚举完备性的独立对照验证（R17-01）。

用一个**暴力集合划分**的独立实现在小规模上校验 `recognize` 的枚举结果：
两者规范键集合必须一致——少则漏解，多则多解。

保留为常规测试：R17-01 的核心声明是"不漏解"，而"不漏解"不能只靠
手工挑几个例子断言，需要独立算法对照。
"""
from __future__ import annotations

import itertools
import unittest

from rules_v1.query.pattern_dictionary import (
    GroupSpec, PatternDefinition, PatternDictionary, recognize,
)

RANKS = ("3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")


def _partitions(items: list[str], sizes: list[int]):
    """把 items 划分成给定大小的组（组无序）的所有方式。"""
    if not sizes:
        if not items:
            yield []
        return
    head, tail = sizes[0], sizes[1:]
    for combo in itertools.combinations(range(len(items)), head):
        group = [items[i] for i in combo]
        rest = [item for i, item in enumerate(items) if i not in combo]
        for rest_partition in _partitions(rest, tail):
            yield [group] + rest_partition


def _brute(rank_of: dict[str, str], specs: list[GroupSpec]) -> set[tuple]:
    members = list(rank_of)
    sizes = [spec.count for spec in specs]
    if sum(sizes) != len(members):
        return set()
    out: set[tuple] = set()
    for partition in _partitions(members, sizes):
        valid = True
        for spec, group in zip(specs, partition):
            if spec.same_value and len({rank_of[m] for m in group}) != 1:
                valid = False
                break
        if valid:
            out.add(_canonical(partition, specs))
    return out


def _canonical(partition, specs) -> tuple:
    """与实现一致：只合并规格相同的组互换。"""
    classes: dict[tuple, list[tuple]] = {}
    for spec, group in zip(specs, partition):
        marker = (spec.count, spec.field, spec.same_value)
        classes.setdefault(marker, []).append(tuple(sorted(group)))
    return tuple(sorted((marker, tuple(sorted(items)))
                        for marker, items in classes.items()))


CASES = (
    ("四张同值分两对", {"a": "7", "b": "7", "c": "7", "d": "7"},
     [GroupSpec(2), GroupSpec(2)]),
    ("7,8,8,7 分两对", {"a": "7", "b": "8", "c": "8", "d": "7"},
     [GroupSpec(2), GroupSpec(2)]),
    ("三带一", {"a": "9", "b": "9", "c": "9", "d": "K"},
     [GroupSpec(3), GroupSpec(1)]),
    ("任意二张+同值二张", {"a": "3", "b": "3", "c": "4", "d": "5"},
     [GroupSpec(2, same_value=False), GroupSpec(2)]),
    ("333444 双三张", {"a": "3", "b": "3", "c": "3", "d": "4", "e": "4", "f": "4"},
     [GroupSpec(3), GroupSpec(3)]),
    ("33345 任意三+同值二", {"a": "3", "b": "3", "c": "3", "d": "4", "e": "5"},
     [GroupSpec(3, same_value=False), GroupSpec(2)]),
    ("单组三张", {"a": "9", "b": "9", "c": "9"}, [GroupSpec(3)]),
    ("两组各一张任意", {"a": "3", "b": "5"}, [GroupSpec(1), GroupSpec(1)]),
    ("五张同值分两对+单", {"a": "7", "b": "7", "c": "7", "d": "7", "e": "7"},
     [GroupSpec(2), GroupSpec(2), GroupSpec(1)]),
)


class TestEnumerationMatchesBruteForce(unittest.TestCase):
    def test_all_cases_agree_with_brute_force(self):
        for name, rank_of, specs in CASES:
            with self.subTest(case=name):
                dictionary = PatternDictionary(
                    dictionary_id="brute", version="1", rank_order=RANKS,
                    patterns=(PatternDefinition("p", order=0,
                                                groups=tuple(specs)),),
                )
                index = {member: {"rank": rank}
                         for member, rank in rank_of.items()}
                matches = recognize(dictionary, index, list(rank_of))
                got = {_canonical(match.groups, specs) for match in matches}
                expected = _brute(rank_of, specs)
                self.assertEqual(got, expected,
                                 f"{name}: 实现 {len(got)} 条 vs 暴力 {len(expected)} 条")


if __name__ == "__main__":
    unittest.main()
