"""M019 摆放、朝向与比点示例回归（C394 派给前向）。

验收口径（M02 排期第 173 行）：「摆放左牌保右牌未应用 99，提交右牌只改其覆盖；
清摆放、正反/保持、非卡成员保存重开，实际初始化展示成员顺序和朝向。
比点例产生正式可查看配置，实际运行由 M033 验。」

判据来源：生产消费者 `rules_v1/runtime/init.py::initialize_match` 第 540-577 行
（`member`/`region` 必填、不得重复、区域不可摆放、`facing` 缺省 `face_up`），
比点形状照 `packages/editor/src/rules-v1/cardForm.ts::applyCardCompare` 第 2344-2449 行。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_placement
```
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd      # noqa: E402
from native_author import rules_placement as rp    # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def card_values(project: dict, card_id: str) -> dict:
    for one in project["document"]["initialSetup"]["cards"]:
        if one.get("id") == card_id:
            return one.get("values") or {}
    raise AssertionError(f"没有卡实例 {card_id}")


class SetTests(unittest.TestCase):
    def test_set_writes_entry(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "left", "discard", "face_up")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rp.placement_of(result.package, "left"),
                         {"member": "left", "region": "discard",
                          "facing": "face_up"})
        # 原工程不被就地改写
        self.assertEqual(rp.placement_of(project, "left")["region"], "table")

    def test_replaces_in_place_keeping_order(self) -> None:
        """已有摆放入**原位**替换，不把成员挪到末尾——顺序就是展示顺序。"""
        project = sample_project()
        before = [one["member"] for one in rp.read_placements(project)]
        result = rp.set_placement(project, "left", "discard", "face_up")
        self.assertTrue(result.ok, result.diagnostics)
        after = [one["member"] for one in rp.read_placements(result.package)]
        self.assertEqual(after, before, "成员顺序必须保持")

    def test_set_new_member_appends(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "boardA", "table", "face_up")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["member"]
                          for one in rp.read_placements(result.package)][-1],
                         "boardA", "新成员追加到末尾")

    def test_both_facings_accepted(self) -> None:
        for facing in ("face_up", "face_down"):
            project = sample_project()
            result = rp.set_placement(project, "left", "table", facing)
            self.assertTrue(result.ok, result.diagnostics)
            self.assertEqual(rp.placement_of(result.package, "left")["facing"],
                             facing)

    def test_illegal_facing_rejected(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "left", "table", "sideways")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "PLACE-003")

    def test_region_cannot_be_placed(self) -> None:
        """区域不是成员（`init.py` 明确拒绝这种写法）。"""
        project = sample_project()
        result = rp.set_placement(project, "table", "table", "face_up")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "PLACE-001")
        self.assertIn("区域不能摆放", result.diagnostics[0]["message"])

    def test_unknown_region_rejected(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "left", "nowhere", "face_up")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "PLACE-002")
        self.assertIn("table", result.diagnostics[0]["message"])


class ClearTests(unittest.TestCase):
    def test_clear_removes_only_that_member(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "left", "", operation="clear")
        self.assertTrue(result.ok, result.diagnostics)
        members = [one["member"] for one in rp.read_placements(result.package)]
        self.assertNotIn("left", members)
        self.assertIn("right", members, "别人的摆放必须保留")
        self.assertIn("pawnA", members)

    def test_clear_missing_member_is_located(self) -> None:
        project = sample_project()
        rp_clear = rp.clear_placement(project, "left")
        self.assertTrue(rp_clear.ok, rp_clear.diagnostics)
        again = rp.clear_placement(rp_clear.package, "left")
        self.assertFalse(again.ok)
        self.assertEqual(again.diagnostics[0]["code"], "PLACE-004")


class NeighbourIsolationTests(unittest.TestCase):
    def test_setting_left_keeps_right_uncommitted_99(self) -> None:
        """**核心验收**：摆左牌不动右牌未应用的 99。"""
        project = sample_project()
        for one in project["document"]["initialSetup"]["cards"]:
            if one["id"] == "right":
                one["values"] = {"cost": 99}
        result = rp.set_placement(project, "left", "discard", "face_up")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "right"), {"cost": 99},
                         "右牌的未应用覆盖不得被摆放动作改掉")
        self.assertEqual(rp.placement_of(result.package, "right")["region"],
                         "discard", "右牌自己的摆放也不该动")

    def test_committing_right_changes_only_its_override(self) -> None:
        """提交右牌只改它自己的覆盖，左牌与别的字段不受影响。"""
        project = sample_project()
        before_left = card_values(project, "left")
        for one in project["document"]["initialSetup"]["cards"]:
            if one["id"] == "right":
                one["values"] = {"cost": 99}
        # "提交右牌" = 把它自己的覆盖落成候选里的一处写入
        package = json.loads(json.dumps(project))
        for one in package["document"]["initialSetup"]["cards"]:
            if one["id"] == "right":
                one["values"] = {"cost": 42}
        result = rp.set_placement(package, "right", "table", "face_down")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "right"), {"cost": 42})
        self.assertEqual(card_values(result.package, "left"), before_left,
                         "左牌不变")


class ReopenAndInitTests(unittest.TestCase):
    def test_non_card_member_survives_save_and_reopen(self) -> None:
        """非卡成员（pawnA）保存重开保留。"""
        project = sample_project()
        result = rp.set_placement(project, "pawnA", "discard", "face_up")
        self.assertTrue(result.ok, result.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m019place_"))
        try:
            target = directory / "摆放 工程.json"
            saved = rd.save_rules_project(result.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(rp.placement_of(back.package, "pawnA"),
                             {"member": "pawnA", "region": "discard",
                              "facing": "face_up"})
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_initialization_shows_order_and_facing(self) -> None:
        """**实际初始化**里成员顺序与朝向就是作者写的那些。"""
        from region_event_session import RegionEventSessionManager

        project = sample_project()
        # pawnA 改到 discard 且正面；left 保持 table/反面 → 顺序与朝向都能区分
        step = rp.set_placement(project, "pawnA", "discard", "face_up")
        self.assertTrue(step.ok, step.diagnostics)
        step = rp.set_placement(step.package, "left", "table", "face_down")
        self.assertTrue(step.ok, step.diagnostics)

        assembled = ra.assemble_project(step.package)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": assembled.document, "planSource": "author",
            "entries": [{"eventId": "qaFace"}], "selections": [],
        })
        self.assertTrue(opened.get("ok"),
                        opened.get("diagnostics") or opened.get("error"))
        placements = opened["regions"]["placements"]
        self.assertEqual(placements["pawnA"]["facing"], "face_up")
        self.assertEqual(placements["left"]["facing"], "face_down")
        self.assertEqual(placements["right"]["facing"], "face_down")
        # 区域成员顺序：跟随 `initialSetup.placements` 的**条目顺序**。
        # 原样例是 pawnA、right、left，pawnA 本就排在 right 前面，
        # 所以 discard 里先收 pawnA、再收 right（我第一版断言写成 ["right","pawnA"]，
        # 是把它当成"我改动的先后"，错的是断言不是产品）。
        members = opened["regions"]["regions"]["discard"]["members"]
        self.assertEqual(list(members), ["pawnA", "right"],
                         "区域成员顺序跟随 placements 条目顺序")


class CompareSampleTests(unittest.TestCase):
    def test_sample_writes_real_query_shape(self) -> None:
        """比点例写进 `document.queries[]`，形状照前端权威实现。"""
        project = sample_project()
        result = rp.apply_compare_sample(project, "left", "right", "cost")
        self.assertTrue(result.ok, result.diagnostics)
        queries = result.package["document"]["queries"]
        self.assertEqual(len(queries), 1)
        query = queries[0]
        self.assertEqual(query["id"], "compare-left-right")
        nodes = query["expression"]["nodes"]
        self.assertEqual([one["kind"] for one in nodes],
                         ["read", "read", "tool"])
        self.assertEqual(nodes[0]["readFrom"], "left")
        self.assertEqual(nodes[1]["readFrom"], "right")
        self.assertEqual(nodes[0]["readField"], "cost")
        self.assertEqual(nodes[2]["tool"], "gt")
        self.assertEqual(query["expression"]["exits"][0]["condition"],
                         nodes[2]["id"])

    def test_sample_is_visible_as_configuration(self) -> None:
        """生成的配置是**正式可查看**的：校验通过且能被查询模型读回。"""
        from native_author import rules_query as rq

        project = sample_project()
        result = rp.apply_compare_sample(project, "left", "right", "cost")
        self.assertTrue(result.ok, result.diagnostics)
        problems = rd.validate_rules_project(result.package)
        self.assertEqual(problems, [], "生成的配置必须整体合法")
        ids = [one["queryId"] for one in rq.read_queries(result.package)]
        self.assertIn("compare-left-right", ids)

    def test_configured_two_way_query_runs_after_reopen(self) -> None:
        from dataclasses import replace

        from compile_run_driver import (
            MatchRuntime, _card_index_of, _material_index_of, build_package, compile_package,
        )
        from native_author import rules_cards as rc
        from rules_v1.runtime.init import initialize_match

        project = sample_project()
        project["document"]["flows"].append({
            "id": "comparison", "states": ["ready", "compare", "leftWins", "other"]})
        candidate = rp.apply_compare_sample(
            project, "left", "right", "cost", query_id="rank-test",
            flow_id="comparison", state="compare", target="leftWins",
            else_target="other")
        self.assertTrue(candidate.ok, candidate.diagnostics)
        self.assertNotIn("queries", project["document"])

        for left, right, expected in ((11, 3, "leftWins"), (3, 11, "other"), (11, 11, "other")):
            with self.subTest(left=left, right=right):
                left_value = rc.edit_override(candidate.package, "left", "cost", "set", left)
                self.assertTrue(left_value.ok, left_value.diagnostics)
                both = rc.edit_override(left_value.package, "right", "cost", "set", right)
                self.assertTrue(both.ok, both.diagnostics)
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "比点工程.json"
                    saved = rd.save_rules_project(both.package, path)
                    self.assertTrue(saved.ok, saved.diagnostics)
                    back = rd.read_rules_project(path.read_text(encoding="utf-8"))
                self.assertTrue(back.ok, back.diagnostics)
                assembled = ra.assemble_project(back.package, include_dependencies=True)
                self.assertTrue(assembled.ok, assembled.diagnostics)
                package = build_package(assembled.document)
                compiled, diagnostics = compile_package(package, ra._load_catalog(), {})
                self.assertEqual(diagnostics, [])
                state = initialize_match(
                    package, match_id="comparison-test",
                    card_index=_card_index_of(compiled),
                    material_index=_material_index_of(compiled)).state
                runtime = MatchRuntime(state=replace(state, lifecycle="running"),
                                       compiled=compiled)
                runtime.enter_state("comparison", "compare")
                outcome = runtime.run_until_held({}, "comparison")
                self.assertEqual(outcome.stop_reason, "settled")
                self.assertEqual(runtime.flow_states["comparison"], expected)
                self.assertEqual(runtime.flow_states["main"], "tie")

    def test_declared_on_both_sides_required(self) -> None:
        project = sample_project()
        result = rp.apply_compare_sample(project, "left", "right", "berth")
        self.assertFalse(result.ok, "berth 是地点集合，不是可比数值字段")
        self.assertEqual(result.diagnostics[0]["code"], "CMP-003")

    def test_same_instance_rejected(self) -> None:
        project = sample_project()
        result = rp.apply_compare_sample(project, "left", "left", "cost")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "CMP-002")

    def test_duplicate_query_rejected(self) -> None:
        project = sample_project()
        once = rp.apply_compare_sample(project, "left", "right", "cost")
        self.assertTrue(once.ok, once.diagnostics)
        twice = rp.apply_compare_sample(once.package, "left", "right", "cost")
        self.assertFalse(twice.ok)
        self.assertEqual(twice.diagnostics[0]["code"], "CMP-005")


class KeepFacingTests(unittest.TestCase):
    """C396 `QA-M019-KEEP01`：省略 facing 表示**沿用现有条目**。"""

    def _entry(self, package: dict, member: str) -> dict | None:
        for one in package["document"]["initialSetup"].get("placements") or []:
            if one.get("member") == member:
                return one
        return None

    def test_moving_region_keeps_face_down(self) -> None:
        """背面棋子只换区仍是背面（v1 省略 facing 会写成 face_up）。"""
        project = sample_project()
        self.assertEqual(self._entry(project, "pawnA")["facing"], "face_down")
        result = rp.set_placement(project, "pawnA", "discard")
        self.assertTrue(result.ok, result.diagnostics)
        entry = self._entry(result.package, "pawnA")
        self.assertEqual(entry["region"], "discard")
        self.assertEqual(entry["facing"], "face_down",
                         "省略 facing 时不得改成正面")

    def test_explicit_face_up_still_changes(self) -> None:
        project = sample_project()
        result = rp.set_placement(project, "pawnA", "discard",
                                  facing="face_up")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(self._entry(result.package, "pawnA")["facing"],
                         "face_up", "显式给朝向时要改")

    def test_first_placement_defaults_face_up(self) -> None:
        """该成员还没有摆放时，首次摆放默认 face_up。"""
        project = rp.clear_placement(sample_project(), "pawnA").package
        self.assertIsNone(self._entry(project, "pawnA"))
        result = rp.set_placement(project, "pawnA", "discard")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(self._entry(result.package, "pawnA")["facing"],
                         "face_up")

    def test_bad_facing_still_refused(self) -> None:
        result = rp.set_placement(sample_project(), "pawnA", "discard",
                                  facing="sideways")
        self.assertFalse(result.ok, "非法朝向仍要拒")


if __name__ == "__main__":
    unittest.main()
