"""TASK-14 内核侧第一批验收：多人收集模式、撤改/锁定、缺省结果、匿名投影与视图代次。

覆盖：all/first/fixed-count 完成条件；目标归零提前完成；无资格者拒绝；撤销后重提；
锁定后提交与撤销都拒绝；完成后拒绝新提交；缺省值与空结果；公共投影只含句柄且不含他人载荷；
错误投影公共/私有别；视图代次失效；交接不携带上一席私有载荷。
未覆盖：DOM 遮屏、座位界面、浏览器验证（E）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.input_round import InputRound, Participant

PARTICIPANTS = (
    Participant("p1", "seat-1", private={"hand": ["C9"]}),
    Participant("p2", "seat-2", private={"role": "wolf"}),
    Participant("p3", "seat-3", eligible=False),
)


def _round(mode: str = "all", **kwargs) -> InputRound:
    return InputRound("r1", PARTICIPANTS, mode=mode, **kwargs)


class TestModes(unittest.TestCase):
    def test_all_requires_every_eligible_player(self):
        rnd = _round("all")
        rnd.submit("p1", {"vote": "yes"})
        self.assertFalse(rnd.is_complete())  # p2 未提交
        rnd.submit("p2", {"vote": "no"})
        self.assertTrue(rnd.is_complete())

    def test_first_completes_with_one(self):
        rnd = _round("first")
        rnd.submit("p2", {"card": "C9"})
        self.assertTrue(rnd.is_complete())

    def test_fixed_count_completes_at_required(self):
        rnd = _round("fixed-count", required=1)
        self.assertFalse(rnd.is_complete())
        rnd.submit("p1", {"pick": 1})
        self.assertTrue(rnd.is_complete())

    def test_targets_complete_early(self):
        rnd = _round("all", targets=1)
        rnd.submit("p1", {"a": 1})
        self.assertTrue(rnd.is_complete())  # 目标归零先于 all 判定

    def test_invalid_mode_rejected(self):
        with self.assertRaises(BusinessFailure):
            _round("majority")
        with self.assertRaises(BusinessFailure):
            _round("fixed-count")  # 缺 required


class TestEligibilityAndLock(unittest.TestCase):
    def test_ineligible_player_rejected(self):
        rnd = _round()
        with self.assertRaises(BusinessFailure):
            rnd.submit("p3", {"vote": "yes"})
        with self.assertRaises(BusinessFailure):
            rnd.public_view("p3")

    def test_withdraw_then_resubmit(self):
        rnd = _round("first")
        rnd.submit("p1", {"vote": "yes"})
        rnd.withdraw("p1")
        self.assertFalse(rnd.is_complete())
        rnd.submit("p1", {"vote": "no"})
        self.assertTrue(rnd.is_complete())

    def test_lock_blocks_submit_and_withdraw(self):
        rnd = _round()
        rnd.submit("p1", {"vote": "yes"})
        rnd.lock()
        with self.assertRaises(BusinessFailure):
            rnd.submit("p2", {"vote": "no"})
        with self.assertRaises(BusinessFailure):
            rnd.withdraw("p1")
        self.assertEqual(sorted(rnd.responses), ["p1"])

    def test_submit_after_complete_rejected(self):
        rnd = _round("first")
        rnd.submit("p1", {"vote": "yes"})
        with self.assertRaises(BusinessFailure):
            rnd.submit("p2", {"vote": "no"})


class TestResultDefaults(unittest.TestCase):
    def test_default_fills_missing_players(self):
        rnd = _round(default="abstain")
        rnd.submit("p1", {"vote": "yes"})
        result = rnd.result()
        self.assertEqual(result["responses"], {"p1": {"vote": "yes"}, "p2": "abstain"})
        self.assertFalse(result["complete"])

    def test_empty_result_is_not_an_error(self):
        rnd = _round("fixed-count", required=2, default=None)
        result = rnd.result()
        self.assertEqual(result["responses"], {"p1": None, "p2": None})
        self.assertFalse(result["empty"])
        empty = InputRound("r0", (), mode="first", default=None).result()
        self.assertTrue(empty["empty"])
        self.assertEqual(empty["responses"], {})


class TestPrivateProjection(unittest.TestCase):
    def test_public_view_hides_other_payloads_and_identifiers(self):
        rnd = _round()
        rnd.submit("p1", {"vote": "yes", "secret": "S1"})
        view = rnd.public_view("p2")
        flattened = repr(view)
        self.assertNotIn("p1", flattened)        # 他人玩家标识
        self.assertNotIn("yes", flattened)       # 他人载荷
        self.assertNotIn("S1", flattened)        # 他人私有信息
        self.assertIn("seat-1", view["submitted"])

    def test_own_submission_visible_to_self(self):
        rnd = _round()
        rnd.submit("p1", {"vote": "yes"})
        view = rnd.public_view("p1")
        self.assertTrue(view["self"]["submitted"])
        self.assertEqual(view["self"]["handle"], "seat-1")

    def test_error_projection_public_vs_private(self):
        rnd = _round()
        public = rnd.project_error("p1", "cannot vote", public=True)
        self.assertEqual(public, {"handle": "seat-1", "message": "cannot vote"})
        private = rnd.project_error("p1", "cannot vote")
        self.assertEqual(private["player"], "p1")


class TestViewGenerationAndHandoff(unittest.TestCase):
    def test_old_view_invalidated_after_advance(self):
        rnd = _round()
        view = rnd.public_view("p1")
        self.assertTrue(rnd.is_current(view))
        rnd.advance_view()
        self.assertFalse(rnd.is_current(view))

    def test_other_round_same_generation_rejected(self):
        """R10-05：异轮即使代次相同也不是当前视图。"""
        first = _round()
        second = InputRound("r2", PARTICIPANTS, mode="all")
        view = first.public_view("p1")
        self.assertEqual(view["viewGeneration"], second.view_generation)
        self.assertFalse(second.is_current(view))
        self.assertFalse(second.is_current({"viewGeneration": second.view_generation}))

    def test_lock_and_handoff_bump_generation(self):
        rnd = _round()
        before = rnd.view_generation
        rnd.lock()
        self.assertGreater(rnd.view_generation, before)
        after_lock = rnd.view_generation
        rnd.handoff("p1")
        self.assertGreater(rnd.view_generation, after_lock)

    def test_handoff_hides_previous_private_payload(self):
        rnd = _round()
        handoff = rnd.handoff("p1")
        flattened = repr(handoff)
        self.assertNotIn("wolf", flattened)      # p2 的私有角色
        self.assertNotIn("p2", flattened)        # 上一席玩家标识
        self.assertEqual(handoff["to"], "seat-1")
        self.assertEqual(handoff["handoffFrom"], ["seat-2"])
        self.assertEqual(handoff["private"], {"hand": ["C9"]})  # 只给下一席自己的私有信息


if __name__ == "__main__":
    unittest.main()
