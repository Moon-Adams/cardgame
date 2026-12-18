"""17A/17B：掷骰与逐格移动接入运行时。

骰面数、取值策略、地图形状都由调用方（规则包）给定；
本层只验证接线、确定性与边界，不引入任何规则数值。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.match_runtime import MatchRuntime


def compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=(),
        flowIndex={"main": {"id": "main", "states": ["s1"]}},
    )


def runtime(seed: int | None = None) -> MatchRuntime:
    return MatchRuntime(
        state=MatchState(match_id="m", package_ref="pkg",
                         semantic_version="1.0.0", lifecycle="active",
                         players=("p1",)),
        compiled=compiled(),
        rng=random.Random(seed) if seed is not None else None,
    )


def map_state():
    from rules_v1.runtime.path_rules import MapState
    return MapState(map_id="board", locations=("A", "B", "C", "D", "E"),
                    is_ring=False)


class TestDiceWired(unittest.TestCase):
    def test_single_roll_returns_a_value_in_range(self):
        roll = runtime(seed=7).roll()
        self.assertEqual(len(roll.dice), 1)
        for value in roll.dice:
            self.assertGreaterEqual(value, 1)
            self.assertLessEqual(value, 6)

    def test_multi_dice_sum_is_within_bounds(self):
        roll = runtime(seed=7).roll(count=3, faces=6, strategy="sum")
        self.assertEqual(len(roll.dice), 3)
        self.assertEqual(roll.value, sum(roll.dice))
        self.assertGreaterEqual(roll.value, 3)
        self.assertLessEqual(roll.value, 18)

    def test_same_seed_is_reproducible(self):
        first = runtime(seed=42).roll(count=2, faces=6)
        second = runtime(seed=42).roll(count=2, faces=6)
        self.assertEqual(first.dice, second.dice)
        self.assertEqual(first.value, second.value)

    def test_custom_face_count(self):
        roll = runtime(seed=1).roll(count=2, faces=10)
        for value in roll.dice:
            self.assertGreaterEqual(value, 1)
            self.assertLessEqual(value, 10)


class TestPathWired(unittest.TestCase):
    def test_advance_returns_visited_cells(self):
        path = runtime().move_along_path(map_state(), "A", 2)
        self.assertEqual(path[0], "A")
        self.assertEqual(path[-1], "C")
        self.assertEqual(len(path), 3)

    def test_exact_landing_true_when_target_reached(self):
        self.assertTrue(runtime().lands_exactly_on(map_state(), "A", 2, "C"))

    def test_exact_landing_false_when_target_skipped(self):
        self.assertFalse(runtime().lands_exactly_on(map_state(), "A", 2, "D"))

    def test_zero_steps_stays_put(self):
        path = runtime().move_along_path(map_state(), "B", 0)
        self.assertEqual(path, ("B",))


if __name__ == "__main__":
    unittest.main()
