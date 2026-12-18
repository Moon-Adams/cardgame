"""M030 行动者显示设置回归（M030-VISIBILITY-C430）。

两条具名：

1. **行动者过滤和切换命中** —— 勾选 `p1` 后应用到候选工程，接
   `LayoutCanvas.set_actor` 切 `p1` / `p2` 验显示与命中。
2. **保存重开与清除** —— 限制写盘后重开仍在；清除（全部可见）后
   该元素对所有行动者出现。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_visibility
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
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import layout_canvas as lc        # noqa: E402
from native_author import layout_model as lm          # noqa: E402
from native_author import rules_assembly as ra         # noqa: E402
from native_author import rules_document as rd          # noqa: E402
from native_author.layout_visibility import LayoutVisibility  # noqa: E402


def base_project() -> dict:
    """样例工程 + 两个带几何的元素 + **两个真正的玩家定义**。

    C432 `QA-M030-ACTORS01`：行动者只能来自 `definitions` 里 `kind=player`；
    样例工程没有玩家定义，所以这里显式加 `p1`/`p2`
    （摆放成员 `pawnA`/`left`/`right` 是棋子与区域，**不是**玩家）。
    """
    project = ra.load_sample_project()
    project["document"].setdefault("definitions", []).extend(
        [{"kind": "player", "id": key, "fields": []} for key in ("p1", "p2")])
    made = lm.edit_element(project, "bg", "create", kind="region",
                           geometry={"x": 0, "y": 0, "width": 10,
                                     "height": 10}, z=0)
    if not made.ok:
        raise AssertionError(made.diagnostics)
    return made.package


def actors_in(package: dict, element_id: str) -> list[str]:
    """读**顶层** `presentation.actorVisibility` 里该元素的行动者。

    注意：`layout_model.read_elements` 只返回 id/kind/几何/zIndex，
    **不含**显示条件——所以测试也必须从 `actorVisibility` 读。
    """
    presentation = package["document"].get("presentation") or {}
    for one in presentation.get("actorVisibility") or []:
        if isinstance(one, dict) and one.get("elementId") == element_id:
            return list(one.get("actors") or [])
    return []


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None, element: str = "bg"):
        widget = LayoutVisibility()
        self.addCleanup(widget.close)
        project = project if project is not None else base_project()
        self.assertTrue(widget.set_element(project, element))
        self.emitted: list[tuple[str, dict]] = []
        widget.edited.connect(
            lambda identifier, package: self.emitted.append(
                (identifier, package)))
        return widget, project


class FilterTests(Fixture):
    """具名测试 ①：行动者过滤和切换命中。"""

    def test_lists_project_actors(self) -> None:
        widget, project = self.make()
        actors = LayoutVisibility.project_actors(project)
        self.assertIn("p1", actors)
        self.assertIn("p2", actors)
        self.assertEqual(sorted(widget._checks), sorted(actors),
                         "勾选项就是工程的行动者稳定 ID")

    def test_apply_restricts_then_canvas_filters(self) -> None:
        widget, _ = self.make()
        widget.set_checked(["p1"])
        self.assertTrue(widget.apply(), widget.hint_text())
        self.assertEqual(len(self.emitted), 1)
        identifier, package = self.emitted[0]
        self.assertEqual(identifier, "bg")
        self.assertEqual(actors_in(package, "bg"), ["p1"], "只给 right 看")

        # 接画布：视角 p(right) 看得见，视角 p(left) 被滤掉
        canvas = lc.LayoutCanvas()
        self.addCleanup(canvas.close)
        canvas.set_project(package, actor_id="p1")
        self.assertIn("bg", [one["id"] for one in canvas.visible_elements()])
        canvas.set_actor("p2")
        self.assertNotIn("bg",
                         [one["id"] for one in canvas.visible_elements()],
                         "切视角后该元素被滤掉")
        # 不按行动者过滤时全显示
        canvas.set_actor(None)
        self.assertIn("bg", [one["id"] for one in canvas.visible_elements()])

    def test_hit_test_follows_actor(self) -> None:
        """**命中**也要跟着视角：被滤掉的元素点不到。"""
        from PySide6.QtCore import QPoint
        widget, _ = self.make()
        widget.set_checked(["p1"])
        self.assertTrue(widget.apply(), widget.hint_text())
        _, package = self.emitted[0]
        canvas = lc.LayoutCanvas()
        self.addCleanup(canvas.close)
        canvas.set_project(package, actor_id="p2")
        self.assertIsNone(canvas._hit(QPoint(5, 5)),
                          "视角 left 下这个元素不该被命中")
        canvas.set_actor("p1")
        hit = canvas._hit(QPoint(5, 5))
        self.assertIsNotNone(hit)
        self.assertEqual(hit["id"], "bg")

    def test_actor_changed_signal_does_not_write(self) -> None:
        """切换视角**只发信号**、不写工程。"""
        widget, project = self.make()
        seen: list = []
        widget.actor_changed.connect(lambda value: seen.append(value))
        before = json.dumps(project, sort_keys=True)
        widget.set_actor("p1")
        self.assertEqual(seen, ["p1"])
        self.assertEqual(widget.selected_actor(), "p1")
        # 下拉里第一项是「不按行动者过滤」= None
        widget.actor_box.setCurrentIndex(0)
        self.assertIn(None, seen, "切回全部视角发 None")
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "视角切换不碰工程")


class SaveAndClearTests(Fixture):
    """具名测试 ②：保存重开与清除。"""

    def test_save_reopen_keeps_restriction(self) -> None:
        widget, _ = self.make()
        widget.set_checked(["p1", "p2"])
        self.assertTrue(widget.apply(), widget.hint_text())
        _, package = self.emitted[0]
        directory = Path(tempfile.mkdtemp(prefix="m030vis_"))
        try:
            target = directory / "显示 工程.json"
            saved = rd.save_rules_project(package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(sorted(actors_in(back.package, "bg")),
                             ["p1", "p2"])
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_clear_makes_all_visible(self) -> None:
        """**清除后均可见**：空列表 → 去掉条目 → 不过滤。"""
        widget, _ = self.make()
        widget.set_checked(["p1"])
        self.assertTrue(widget.apply())
        _, restricted = self.emitted[0]
        self.assertEqual(actors_in(restricted, "bg"), ["p1"])

        # 用受限后的工程继续，清除
        widget.set_element(restricted, "bg")
        self.assertEqual(widget.checked(), ["p1"], "回显已勾选")
        self.assertTrue(widget.clear(), widget.hint_text())
        _, cleared = self.emitted[-1]
        self.assertEqual(actors_in(cleared, "bg"), [],
                         "空列表 = 全部可见")
        canvas = lc.LayoutCanvas()
        self.addCleanup(canvas.close)
        for actor in ("p1", "p2"):
            canvas.set_project(cleared, actor_id=actor)
            self.assertIn("bg", [one["id"] for one in
                                 canvas.visible_elements()],
                          f"清除后 {actor} 也看得到")

    def test_echoes_current_checks(self) -> None:
        widget, _ = self.make()
        widget.set_checked(["p2"])
        self.assertTrue(widget.apply())
        _, package = self.emitted[0]
        widget.set_element(package, "bg")
        self.assertEqual(widget.checked(), ["p2"])
        self.assertIn("p2", widget.hint_text())

    def test_unknown_element_reports(self) -> None:
        widget, _ = self.make()
        self.assertFalse(widget.set_element(base_project(), "nope"))
        self.assertIsNone(widget.element_id())
        self.assertIn("没有元素", widget.hint_text())


class C432ActorTests(Fixture):
    """C432 `QA-M030-ACTORS01`：行动者只来自 `kind=player`；已有条目里的
    其他合法 ID 仍须可见可选可保留。"""

    def test_placements_are_not_actors(self) -> None:
        """摆放成员（`pawnA`/`left`/`right`）不是玩家，不能进行动者清单。"""
        widget, project = self.make()
        actors = LayoutVisibility.project_actors(project)
        self.assertEqual(sorted(actors), ["p1", "p2"])
        for wrong in ("pawnA", "left", "right"):
            self.assertNotIn(wrong, actors, f"{wrong} 是棋子/区域，不是玩家")

    def test_existing_non_player_entry_is_kept_selectable(self) -> None:
        """已有 `actorVisibility` 里的其他 ID 不能因下拉漏项被清空。"""
        widget, project = self.make()
        presentation = project["document"].setdefault("presentation", {})
        presentation["actorVisibility"] = [
            {"elementId": "bg", "actors": ["ghost"]}]
        self.assertTrue(widget.set_element(project, "bg"))
        actors = LayoutVisibility.project_actors(project)
        self.assertIn("ghost", actors, "已有条目里的 ID 仍要可见可选")
        self.assertIn("ghost", widget.checked(),
                      "回显时那条限制要勾上，不能被清空")

    def test_apply_without_change_keeps_original(self) -> None:
        """未改动就应用：保留原限制，不改写。"""
        widget, project = self.make()
        presentation = project["document"].setdefault("presentation", {})
        presentation["actorVisibility"] = [
            {"elementId": "bg", "actors": ["p1"]}]
        self.assertTrue(widget.set_element(project, "bg"))
        self.assertTrue(widget.apply(), widget.hint_text())
        self.assertEqual(actors_in(self.emitted[0][1], "bg"), ["p1"],
                         "未改动时原限制不变")


if __name__ == "__main__":
    unittest.main()
