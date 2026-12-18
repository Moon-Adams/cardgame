"""M028 比点结果展示模型回归（M028-MODEL-C434）。

两条具名：

1. **展示来源重开与投影** —— 配置有序字段、保存重开后仍在、字段顺序与
   **零是值**保持、按可见性投影。
2. **清除和未声明来源拒绝** —— `remove` 只删 `compareResult` 项、其他项保留；
   未声明的玩家 / 计分区域 / 非法来源都拒绝且**不改输入**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_result
```
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]

from native_author import rules_assembly as ra        # noqa: E402
from native_author import rules_document as rd          # noqa: E402
from native_author import rules_result as rr             # noqa: E402


def project_with_declarations() -> dict:
    """样例 + 两个玩家 + 两个**真实声明**的计分区域。

    C438 `QA-M028-SOURCE01`：计分区域由 `document.invocations` 里
    「`Z.ADJUST` + `parameters` 含 `key="score"`」的接收方决定
    （与网页 `declaredScoringRegions`、`_score_regions` 同口径）。
    原来的 `definitions[…].body.scoring` 是虚构字段，**不能**当作声明。
    """
    project = ra.load_sample_project()
    definitions = project["document"].setdefault("definitions", [])
    for name in ("p1", "p2"):
        definitions.append({"id": name, "kind": "player", "body": {}})
    invocations = project["document"].setdefault("invocations", [])
    for name in ("tableA", "tableB"):
        invocations.append({
            "id": f"score-{name}",
            "methodBinding": {"methodId": "Z.ADJUST"},
            "parameters": [{"kind": "balance"}, {"key": "score"},
                           {"delta": 1}],
            "receiverBinding": {"kind": "region", "instanceId": name},
        })
    return project


FIELDS = [
    {"source": "exit", "visibleTo": "public"},
    {"source": "score", "regionId": "tableA", "visibleTo": "p1"},
    {"source": "score", "regionId": "tableB", "visibleTo": "p2"},
]


class DisplayTests(unittest.TestCase):
    """具名 ①：展示来源重开与投影。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m028_"))

    def tearDown(self) -> None:
        for one in self.workspace.glob("*"):
            one.unlink()
        self.workspace.rmdir()

    def test_apply_save_reopen_keeps_order(self) -> None:
        project = project_with_declarations()
        made = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertTrue(made.ok, made.diagnostics)
        view = rr.read_result_view(made.package)
        self.assertTrue(view["configured"])
        self.assertEqual([one["source"] for one in view["fields"]],
                         ["exit", "score", "score"], "顺序即显示顺序")

        target = self.workspace / "结果 工程.json"
        saved = rd.save_rules_project(made.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        view = rr.read_result_view(back.package)
        self.assertEqual([one["visibleTo"] for one in view["fields"]],
                         ["public", "p1", "p2"])
        self.assertEqual([one["regionId"] for one in view["fields"]],
                         [None, "tableA", "tableB"])

    def test_zero_is_a_value(self) -> None:
        """**零是值**：0 分要显示，不当缺省略过（契约 `ordering`）。"""
        project = project_with_declarations()
        project["document"]["scores"] = {"tableA": 0}
        made = rr.edit_result(project, "apply", display={"fields": [
            {"source": "score", "regionId": "tableA", "visibleTo": "public"}]})
        self.assertTrue(made.ok, made.diagnostics)
        view = rr.read_result_view(made.package)
        self.assertEqual(len(view["fields"]), 1, "0 分也占一行")
        self.assertEqual(view["fields"][0]["regionId"], "tableA")

    def test_projection_by_visibility(self) -> None:
        """C438 `QA-M028-PROJECTION01`：作者全看、玩家看公共+本人、默认只公共。

        修前 `project_result_view` 无 `result` 参数、无身份时返全部配置行；
        现在未结算的 `rows` 为空，已结算才出行。
        """
        project = project_with_declarations()
        made = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertTrue(made.ok)
        result = {"exit": "go", "lifecycle": "finished",
                  "sourceEventId": "ev-1",
                  "scores": {"tableA": 3, "tableB": 0}}
        # 作者预览看全部
        author = rr.project_result_view(made.package, {"kind": "author"}, result=result)
        self.assertEqual([one["visibleTo"] for one in author["rows"]],
                         ["public", "p1", "p2", "author"],
                         "作者看全部，外加仅作者可见的 sourceEventId 行")
        # 默认只看公共
        default = rr.project_result_view(made.package, result=result)
        self.assertEqual([one["visibleTo"] for one in default["rows"]],
                         ["public"])
        # p1 只看 public + 自己的
        rows = rr.project_result_view(made.package, "p1", result=result)["rows"]
        self.assertEqual([one["visibleTo"] for one in rows],
                         ["public", "p1"])
        # p2 只看 public + 自己的
        rows = rr.project_result_view(made.package, "p2", result=result)["rows"]
        self.assertEqual([one["visibleTo"] for one in rows],
                         ["public", "p2"])

    def test_replaces_existing_single_view(self) -> None:
        """已有单项时**替换**而不是追加。"""
        project = project_with_declarations()
        first = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertTrue(first.ok)
        second = rr.edit_result(first.package, "apply",
                                display={"fields": FIELDS[:1]})
        self.assertTrue(second.ok)
        views = second.package["document"]["resultViews"]
        self.assertEqual(len(views), 1, "只应有一项 compareResult")
        self.assertEqual(len(rr.read_result_view(second.package)["fields"]), 1)


class ClearAndRefuseTests(unittest.TestCase):
    """具名 ②：清除和未声明来源拒绝。"""

    def _assert_unchanged(self, before: dict, result) -> None:
        self.assertEqual(json.dumps(result.package, sort_keys=True),
                         json.dumps(before, sort_keys=True),
                         "失败不得改输入")

    def test_remove_deletes_only_compare_result(self) -> None:
        project = project_with_declarations()
        project["document"]["resultViews"] = [
            {"kind": "compareResult", "fields": FIELDS[:1]},
            {"kind": "handSummary", "note": "保留我"},
        ]
        made = rr.edit_result(project, "remove")
        self.assertTrue(made.ok, made.diagnostics)
        views = made.package["document"]["resultViews"]
        self.assertEqual(views, [{"kind": "handSummary", "note": "保留我"}],
                         "只删 compareResult，其他项原样保留")

    def test_remove_when_absent_is_noop(self) -> None:
        project = project_with_declarations()
        result = rr.edit_result(project, "remove")
        self.assertTrue(result.ok)
        self.assertFalse(result.detail.get("changed", True))

    def test_undeclared_player_refused(self) -> None:
        project = project_with_declarations()
        before = json.loads(json.dumps(project))
        result = rr.edit_result(project, "apply", display={"fields": [
            {"source": "exit", "visibleTo": "p9"}]})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-008")
        self._assert_unchanged(before, result)

    def test_undeclared_region_refused(self) -> None:
        project = project_with_declarations()
        before = json.loads(json.dumps(project))
        result = rr.edit_result(project, "apply", display={"fields": [
            {"source": "score", "regionId": "nope", "visibleTo": "public"}]})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-010")
        self._assert_unchanged(before, result)

    def test_score_requires_region(self) -> None:
        project = project_with_declarations()
        result = rr.edit_result(project, "apply", display={"fields": [
            {"source": "score", "visibleTo": "public"}]})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-009")

    def test_region_on_non_score_refused(self) -> None:
        project = project_with_declarations()
        result = rr.edit_result(project, "apply", display={"fields": [
            {"source": "exit", "regionId": "tableA",
             "visibleTo": "public"}]})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-011")

    def test_invalid_source_refused(self) -> None:
        project = project_with_declarations()
        result = rr.edit_result(project, "apply", display={"fields": [
            {"source": "guess", "visibleTo": "public"}]})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-006")

    def test_empty_fields_refused(self) -> None:
        project = project_with_declarations()
        result = rr.edit_result(project, "apply", display={"fields": []})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-003")

    def test_multiple_existing_views_refused(self) -> None:
        """工程已不合契约（多个 `compareResult`）时**拒绝再配**。"""
        project = project_with_declarations()
        project["document"]["resultViews"] = [
            {"kind": "compareResult", "fields": FIELDS[:1]},
            {"kind": "compareResult", "fields": FIELDS[:1]},
        ]
        before = json.loads(json.dumps(project))
        result = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "RES-004")
        self._assert_unchanged(before, result)

    def test_conflict_is_reported_on_read(self) -> None:
        project = project_with_declarations()
        project["document"]["resultViews"] = [
            {"kind": "compareResult", "fields": FIELDS[:1]},
            {"kind": "compareResult", "fields": FIELDS[:1]},
        ]
        view = rr.read_result_view(project)
        self.assertTrue(view["configured"])
        self.assertIsNotNone(view["conflict"], "多份时要如实说清")

    def test_end_condition_and_scoring_not_written(self) -> None:
        """轮内比较/终局判定/展示**分开**：apply 不碰终止与计分。"""
        project = project_with_declarations()
        before_end = json.loads(json.dumps(project["document"].get("endCondition")))
        made = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertTrue(made.ok)
        self.assertEqual(
            json.dumps(made.package["document"].get("endCondition"),
                       sort_keys=True),
            json.dumps(before_end, sort_keys=True), "终局判定不动")


class C438Tests(unittest.TestCase):
    """C438：`SOURCE01` 真声明来源、`PROJECTION01` 投影隔离与 0 保留。"""

    ALL_SOURCES = [
        {"source": "exit", "visibleTo": "public"},
        {"source": "lifecycle", "visibleTo": "public"},
        {"source": "sourceEventId", "visibleTo": "public"},
        {"source": "score", "regionId": "tableA", "visibleTo": "p1"},
        {"source": "score", "regionId": "tableB", "visibleTo": "p2"},
    ]

    def test_declared_regions_come_from_adjust_with_score(self) -> None:
        """声明的计分区域来自 `Z.ADJUST` + `key="score"` 的接收方。"""
        project = project_with_declarations()
        self.assertEqual(rr.declared_scoring_regions(project),
                         ["tableA", "tableB"])

    def test_non_score_and_non_region_are_ignored(self) -> None:
        """`Z.ADJUST` 但参数不是 `score`、或接收方不是区域，都不算声明。"""
        project = project_with_declarations()
        project["document"]["invocations"].append({
            "id": "adjust-hp",
            "methodBinding": {"methodId": "Z.ADJUST"},
            "parameters": [{"key": "hp"}],
            "receiverBinding": {"kind": "region", "instanceId": "tableC"},
        })
        project["document"]["invocations"].append({
            "id": "adjust-other",
            "methodBinding": {"methodId": "Z.TRANSFER"},
            "parameters": [{"key": "score"}],
            "receiverBinding": {"kind": "region", "instanceId": "tableD"},
        })
        self.assertEqual(rr.declared_scoring_regions(project),
                         ["tableA", "tableB"], "只认 Z.ADJUST + score")

    def test_single_object_parameters_also_count(self) -> None:
        """`parameters` 是单对象时也要认（工单：单对象或列表）。"""
        project = project_with_declarations()
        project["document"]["invocations"] = [{
            "id": "one",
            "methodBinding": {"methodId": "Z.ADJUST"},
            "parameters": {"key": "score"},
            "receiverBinding": {"kind": "region", "instanceId": "solo"},
        }]
        self.assertEqual(rr.declared_scoring_regions(project), ["solo"])

    def test_swap_source_to_tableb_then_reopen(self) -> None:
        """把 p1 的计分来源换成 tableB，保存重开仍生效。"""
        import tempfile
        from pathlib import Path
        from native_author import rules_document as rd
        project = project_with_declarations()
        fields = [dict(one) for one in self.ALL_SOURCES]
        fields[3] = {"source": "score", "regionId": "tableB",
                     "visibleTo": "p1"}
        made = rr.edit_result(project, "apply", display={"fields": fields})
        self.assertTrue(made.ok, made.diagnostics)
        holder = Path(tempfile.mkdtemp(prefix="m028c438_"))
        self.addCleanup(__import__("shutil").rmtree, holder, True)
        target = holder / "结果 视图.json"
        self.assertTrue(rd.save_rules_project(made.package, target).ok)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        view = rr.read_result_view(back.package)
        self.assertEqual(view["fields"][3]["regionId"], "tableB")

    def test_undeclared_source_still_refused(self) -> None:
        """未声明的来源仍要拒。"""
        project = project_with_declarations()
        fields = [dict(one) for one in self.ALL_SOURCES]
        fields[3] = {"source": "score", "regionId": "noSuchTable",
                     "visibleTo": "p1"}
        made = rr.edit_result(project, "apply", display={"fields": fields})
        self.assertFalse(made.ok, "未声明来源不能应用")
        self.assertEqual(made.diagnostics[0]["code"], "RES-010")

    def test_waiting_has_no_rows(self) -> None:
        """等待态（未结算）`rows` 为空。"""
        project = project_with_declarations()
        made = rr.edit_result(project, "apply", display={"fields": FIELDS})
        waiting = rr.project_result_view(made.package)
        self.assertEqual(waiting["rows"], [])
        self.assertFalse(waiting["settled"])

    def test_zero_score_is_kept(self) -> None:
        """`0` 是合法分数，不能当空值丢掉。"""
        project = project_with_declarations()
        made = rr.edit_result(project, "apply",
                              display={"fields": self.ALL_SOURCES})
        result = {"exit": "go", "lifecycle": "finished",
                  "sourceEventId": "ev-9",
                  "scores": {"tableA": 3, "tableB": 0}}
        rows = rr.project_result_view(made.package, "p2",
                                      result=result)["rows"]
        scores = [one for one in rows if one["source"] == "score"]
        self.assertEqual(len(scores), 1)
        self.assertEqual(scores[0]["value"], 0, "零分必须保留")

    def test_field_order_and_all_four_sources(self) -> None:
        """按 `exit` → `lifecycle` → `sourceEventId` → `scores` 的顺序出行。"""
        project = project_with_declarations()
        made = rr.edit_result(project, "apply",
                              display={"fields": self.ALL_SOURCES})
        result = {"exit": "go", "lifecycle": "finished",
                  "sourceEventId": "ev-9",
                  "scores": {"tableA": 3, "tableB": 0}}
        rows = rr.project_result_view(made.package, {"kind": "author"},
                                      result=result)["rows"]
        self.assertEqual([one["source"] for one in rows],
                         ["exit", "lifecycle", "sourceEventId",
                          "score", "score"])
        self.assertEqual([one["value"] for one in rows],
                         ["go", "finished", "ev-9", 3, 0])

    def test_edit_result_project_shares_projection(self) -> None:
        """`edit_result(project, …)` 的 `project` 操作与 `project_result_view` 同投影。"""
        project = project_with_declarations()
        made = rr.edit_result(project, "apply",
                              display={"fields": self.ALL_SOURCES})
        result = {"exit": "go", "lifecycle": "finished",
                  "sourceEventId": "ev-9",
                  "scores": {"tableA": 3, "tableB": 0}}
        via_view = rr.project_result_view(made.package, "p2", result=result)
        via_edit = rr.edit_result(made.package, "project", visible_to="p2",
                                  result=result)
        self.assertTrue(via_edit.ok, via_edit.diagnostics)
        self.assertEqual(via_edit.detail["projection"], via_view,
                         "两条路必须给同一投影")
        self.assertFalse(via_edit.detail["changed"], "投影不改工程")


class C441IdentityTests(unittest.TestCase):
    """C441 `QA-M028-C438-v2`：显式身份种类、作者专属来源、来源零项为空。"""

    RESULT = {"exit": "win", "lifecycle": "ended",
              "sourceEventId": "settle-win",
              "scores": {"tableA": 1, "tableB": 0}}

    def _project(self):
        project = project_with_declarations()
        made = rr.edit_result(project, "apply", display={"fields": FIELDS})
        self.assertTrue(made.ok, made.diagnostics)
        return made.package

    def test_explicit_author_sees_source_event(self) -> None:
        """`{"kind":"author"}` 要看到 `sourceEventId`，且已有来源行不重复。"""
        project = self._project()
        rows = rr.project_result_view(project, {"kind": "author"},
                                      result=self.RESULT)["rows"]
        sources = [row["source"] for row in rows]
        self.assertEqual(sources.count("sourceEventId"), 1)
        self.assertIn("settle-win", [row["value"] for row in rows])

    def test_player_named_author_is_not_promoted(self) -> None:
        """名为 `author` 的**玩家**不能提权——显式种类说了算。"""
        project = self._project()
        rows = rr.project_result_view(
            project, {"kind": "player", "playerId": "author"},
            result=self.RESULT)["rows"]
        self.assertNotIn("settle-win", [row["value"] for row in rows])
        self.assertNotIn("author", [row["visibleTo"] for row in rows])

    def test_legacy_strings_stay_players(self) -> None:
        """旧字符串身份（含大小写/空格/中文）都是玩家，不提权。"""
        project = self._project()
        for viewer in ("author", "AUTHOR", " author ", "作者"):
            rows = rr.project_result_view(project, viewer,
                                          result=self.RESULT)["rows"]
            self.assertNotIn("settle-win", [row["value"] for row in rows],
                             f"{viewer!r} 被错误提权")
            self.assertNotIn("author",
                             [row["visibleTo"] for row in rows], viewer)

    def test_no_scoring_invocations_means_empty(self) -> None:
        """没有真实 `Z.ADJUST`+`score` 调用时来源为空——不再走 `scoringRegions` 兜底。"""
        project = self._project()
        fake = json.loads(json.dumps(project))
        fake["document"]["invocations"] = []
        fake["document"]["scoringRegions"] = ["phantom"]
        self.assertEqual(rr.declared_scoring_regions(fake), [],
                         "兜底必须已删除")

    def test_zero_kept_and_isolation(self) -> None:
        """公共与 p2 的零分仍正确，p1 分数不外泄。"""
        project = self._project()
        p2 = rr.project_result_view(project, {"kind": "player",
                                              "playerId": "p2"},
                                    result=self.RESULT)["rows"]
        values = [row["value"] for row in p2]
        self.assertIn(0, values, "p2 的零分要保留")
        self.assertNotIn(1, values, "p2 看不到 p1 的分")
        public = rr.project_result_view(project, result=self.RESULT)["rows"]
        self.assertEqual([row["visibleTo"] for row in public], ["public"])


if __name__ == "__main__":
    unittest.main()
