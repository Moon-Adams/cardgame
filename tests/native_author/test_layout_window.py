"""M030 布局工作台回归（M030-UI-C419）。

三条具名测试：

1. **布局元素选择、拖放与图层** —— 拖动只改 `x/y` 且只收整数、夹在画布内；
   层级只改 `zIndex`、不小于 0；选中项在列表里能定位。
2. **稳定命名面和视角** —— 元素按 `binding.appearance` 的三个稳定 ID 解析命名面；
   没有绑定时页面明说，不假装解析成功。
3. **应用、取消与保存重开** —— 应用后 `changed` 为真；**取消保留打开时那份**；
   保存重开后元素几何与层级仍在。

模型层 `layout_model.py` 由返修独写，这里只读其公开接口。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_window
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

from native_author import layout_model as lm      # noqa: E402
from native_author import layout_window as lw     # noqa: E402
from native_author import rules_assembly as ra     # noqa: E402


# M030-STYLE-SIZE-C444：1.2.0 原版几何样例（canvas 带 `extra`）
SNAPSHOT_120 = (ROOT / "packages" / "contracts" / "schema" / "native-author"
                / "1.2.0" / "geometry.json")


def lw_actors(package: dict, element_id: str) -> list[str]:
    """读**顶层** `presentation.actorVisibility` 里该元素的行动者。

    `layout_model.read_elements` 只返回 id/kind/几何/zIndex，**不含**显示条件——
    这个坑我在 M030-VISIBILITY 那次已经踩过一次。
    """
    presentation = package["document"].get("presentation") or {}
    for one in presentation.get("actorVisibility") or []:
        if isinstance(one, dict) and one.get("elementId") == element_id:
            return list(one.get("actors") or [])
    return []


def base_project() -> dict:
    """样例 + 两个元素（含 zIndex 与几何），便于拖动/层级/取消验证。"""
    project = ra.load_sample_project()
    made = lm.edit_element(project, "bg", "create", kind="region",
                           geometry={"x": 10, "y": 20, "width": 100,
                                     "height": 50}, z=1)
    if not made.ok:
        raise AssertionError(made.diagnostics)
    second = lm.edit_element(made.package, "fg", "create", kind="button",
                             geometry={"x": 0, "y": 0, "width": 40,
                                       "height": 30}, z=0)
    if not second.ok:
        raise AssertionError(second.diagnostics)
    return second.package


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None):
        window = lw.LayoutWindow(project if project is not None
                                 else base_project())
        self.addCleanup(window.close)
        return window

    def select(self, window, element_id: str) -> None:
        from PySide6.QtCore import Qt
        for row in range(window.element_list.count()):
            item = window.element_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == element_id:
                window.element_list.setCurrentRow(row)
                return
        raise AssertionError(f"列表里没有 {element_id}")


class PureGeometryTests(unittest.TestCase):
    """拖动与层级是纯数，先钉住口径。"""

    def test_drag_moves_by_integer_delta(self) -> None:
        element = {"x": 10, "y": 20, "width": 100, "height": 50}
        self.assertEqual(
            lw.drag_geometry(element, 10, -5),
            {"x": 20, "y": 15, "width": 100, "height": 50})

    def test_drag_clamps_into_canvas(self) -> None:
        element = {"x": 10, "y": 20, "width": 100, "height": 50}
        canvas = {"width": 200, "height": 100}
        moved = lw.drag_geometry(element, 500, 500, canvas)
        self.assertEqual((moved["x"], moved["y"]), (100, 50),
                         "不能拖出画布（宽高仍要放得下）")
        back = lw.drag_geometry(element, -500, -500, canvas)
        self.assertEqual((back["x"], back["y"]), (0, 0), "不小于 0")

    def test_drag_refuses_non_integer(self) -> None:
        element = {"x": 0, "y": 0, "width": 10, "height": 10}
        for bad in (1.5, True, "3"):
            with self.assertRaises(ValueError):
                lw.drag_geometry(element, bad, 0)

    def test_layer_step_is_integer_and_non_negative(self) -> None:
        element = {"zIndex": 2}
        self.assertEqual(lw.layer_step(element, 1), 3)
        self.assertEqual(lw.layer_step(element, -5), 0, "不小于 0")
        with self.assertRaises(ValueError):
            lw.layer_step(element, 1.5)


class SelectionDragLayerTests(Fixture):
    """具名测试 ①：布局元素选择、拖放与图层。"""

    def test_lists_elements_with_geometry(self) -> None:
        window = self.make()
        self.assertEqual(window.element_list.count(), 2)
        first = window.element_list.item(0).text()
        self.assertIn("fg", first, "按 zIndex 由低到高，fg z=0 在前")
        self.assertIn("z=0", first)

    def test_select_then_drag_updates_position(self) -> None:
        window = self.make()
        self.select(window, "bg")
        self.assertTrue(window.drag(10, 0), window.hint.text())
        element = next(one for one in lm.read_elements(window.project)
                       if one["id"] == "bg")
        self.assertEqual(element["x"], 20)
        self.assertEqual(element["y"], 20, "未给的轴不动")

    def test_drag_refused_at_boundary(self) -> None:
        window = self.make()
        self.select(window, "fg")
        self.assertFalse(window.drag(-10, 0), "x=0 已在左边界")
        self.assertIn("边界", window.hint.text())
        self.assertFalse(window.changed, "被拒不得标脏")

    def test_layer_up_and_down(self) -> None:
        window = self.make()
        self.select(window, "fg")
        self.assertTrue(window.change_layer(1), window.hint.text())
        element = next(one for one in lm.read_elements(window.project)
                       if one["id"] == "fg")
        self.assertEqual(element["zIndex"], 1)
        self.assertEqual(element["x"], 0, "层级不动几何")

    def test_layer_refused_at_zero(self) -> None:
        window = self.make()
        self.select(window, "fg")
        self.assertFalse(window.change_layer(-1), "z 已在 0")
        self.assertFalse(window.changed)

    def test_add_element_appends_and_selects(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        answers = iter([("extra", True), ("button", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        window = self.make()
        self.assertTrue(window.add_element(), window.hint.text())
        self.assertEqual(window.element_list.count(), 3)

    def test_add_lower_element_keeps_selection_on_new_one(self) -> None:
        """C422 `QA-M030-SELECT01`：新增 z 更低的元素后，选中的必须是**新增项**。

        修前 `add_element` 在 `_adopt` 之后又 `setCurrentRow(count()-1)`，
        把按稳定 ID 定位好的选择覆盖成"最后一行"；列表按 `(zIndex, id)` 排序，
        新加的低层元素根本不在最后一行。
        """
        from PySide6.QtWidgets import QInputDialog
        window = self.make()
        # 先加 zLast 并升一层，让它排到后面
        answers = iter([("zLast", True), ("region", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertTrue(window.add_element(), window.hint.text())
        self.assertTrue(window.change_layer(1), window.hint.text())
        # 再加一个 z=0 的低层元素
        answers = iter([("aNew", True), ("region", True)])
        QInputDialog.getText = staticmethod(lambda *a, **k: next(answers))
        self.assertTrue(window.add_element(), window.hint.text())
        self.assertEqual(window._current_id(), "aNew",
                         "选中的应是刚加的低层元素，不是列表最后一行")
        # 右移作用在 aNew 上，zLast 不动
        self.assertTrue(window.drag(10, 0), window.hint.text())
        xs = {one["id"]: one["x"] for one in
              lm.read_elements(window.project)}
        self.assertEqual(xs["aNew"], 10)
        self.assertEqual(xs["zLast"], 0)

    def test_add_same_layer_reverse_order_still_selects_new(self) -> None:
        """同层逆字典序新增（`aa` 排在 `zz` 前面）仍选中新增项。"""
        from PySide6.QtWidgets import QInputDialog
        window = self.make()
        for name in ("zz", "aa"):
            answers = iter([(name, True), ("region", True)])
            QInputDialog.getText = staticmethod(
                lambda *a, **k: next(answers))
            self.assertTrue(window.add_element(), window.hint.text())
            self.assertEqual(window._current_id(), name,
                             f"加完 {name} 要选中 {name}")


class FaceTests(Fixture):
    """具名测试 ②：稳定命名面和视角。"""

    FACE_FORM = "front"
    FACE_ID = "default"

    def _with_face(self) -> dict:
        project = base_project()
        project["document"].setdefault("definitions", []).append({
            "id": "matFace", "kind": "material",
            "body": {"appearance": {"forms": [{
                "formId": self.FACE_FORM,
                "faces": [{"faceId": self.FACE_ID,
                           "displayName": "正面",
                           "style": {"fontSize": 12}}],
            }]}},
        })
        appearance = {"definitionRef": {"id": "matFace"},
                      "formId": self.FACE_FORM, "faceId": self.FACE_ID}
        made = lm.edit_element(project, "bg", "update",
                               binding={"appearance": appearance})
        self.assertTrue(made.ok, made.diagnostics)
        return made.package

    def test_face_resolved_by_three_stable_ids(self) -> None:
        window = self.make(self._with_face())
        self.select(window, "bg")
        self.assertTrue(window.show_face(), window.hint.text())
        text = window.hint.text()
        self.assertIn("matFace", text)
        self.assertIn(self.FACE_FORM, text)
        self.assertIn(self.FACE_ID, text)
        self.assertIn("正面", text)

    def test_no_face_says_so_instead_of_pretending(self) -> None:
        window = self.make()
        self.select(window, "fg")
        self.assertFalse(window.show_face())
        self.assertIn("没有绑定命名面", window.hint.text())

    def test_absent_face_is_refused_by_model_before_window(self) -> None:
        """**指向不存在的面在模型层就被拒**（返修 `QA-M030-FACE01` 的 `LAYOUT-023`）。

        页面因此拿不到"假装解析成功"的元素——这是页面的前提，不是页面的功劳；
        这里钉住依赖，免得模型哪天放宽了而页面还在按老假设走。
        """
        project = base_project()
        made = lm.edit_element(project, "bg", "update", binding={
            "appearance": {"definitionRef": {"id": "ghost"},
                           "formId": "f", "faceId": "x"}})
        self.assertFalse(made.ok, "模型应拒绝指向不存在的命名面")
        self.assertIn("LAYOUT-023", [one["code"] for one in made.diagnostics])
        # 原件保留：bg 仍没有命名面绑定
        window = self.make(made.package)
        self.select(window, "bg")
        self.assertFalse(window.show_face())
        self.assertIn("没有绑定命名面", window.hint.text())


class ApplyCancelReopenTests(Fixture):
    """具名测试 ③：应用、取消与保存重开。"""

    def test_apply_marks_changed(self) -> None:
        window = self.make()
        self.select(window, "bg")
        window.drag(10, 0)
        self.assertTrue(window.changed)
        self.assertTrue(window.apply())

    def test_cancel_keeps_opened_project(self) -> None:
        window = self.make()
        before = json.dumps(window.project, sort_keys=True)
        self.select(window, "bg")
        window.drag(10, 0)
        window.reject()
        self.assertEqual(json.dumps(window.project, sort_keys=True), before,
                         "取消要保留打开时那份")
        self.assertFalse(window.changed)

    def test_save_reopen_keeps_geometry_and_layer(self) -> None:
        window = self.make()
        self.select(window, "bg")
        window.drag(10, 10)
        window.change_layer(1)
        directory = Path(tempfile.mkdtemp(prefix="m030win_"))
        try:
            target = directory / "布局 工作台.json"
            self.assertTrue(window.save_reopen(str(target)), window.hint.text())
            element = next(one for one in lm.read_elements(window.project)
                           if one["id"] == "bg")
            self.assertEqual((element["x"], element["y"]), (20, 30))
            self.assertEqual(element["zIndex"], 2)
            self.assertEqual(lm.read_elements(window.project).__len__(), 2,
                             "另一个元素还在")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_duplicate_ids_warned_on_open(self) -> None:
        project = base_project()
        presentation = project["document"]["presentation"]
        presentation["elements"].append(
            dict(presentation["elements"][0]))
        window = self.make(project)
        self.assertIn("重号", window.hint.text())
        self.assertIn("不改号", window.hint.text())


class WorkbenchAssemblyTests(unittest.TestCase):
    """M030-WORKBENCH-C435：工作台首次装配。

    两条具名：**规则窗进入、画布拖动缩放与小数应用** 与
    **绑定、视角、采用重开和取消**。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _project(self) -> dict:
        """样例 + 两个元素；给上物料定义与**玩家定义**，便于绑定与视角验证。

        两处都是 C432 `QA-M030-ACTORS01` 之后的口径：
        - `players` **不是** 0.2.9 的 `document` 合法键（`additionalProperties:false`）；
        - 行动者来自 `document.definitions` 里 **`kind == "player"`** 的定义，
          **摆放成员本身不能证明是玩家**（返修把这个口径改正了）。
        """
        project = ra.load_sample_project()
        definitions = project["document"].setdefault("definitions", [])
        definitions.append({"id": "p1", "kind": "player", "body": {}})
        definitions.append({"id": "p2", "kind": "player", "body": {}})
        definitions.append({
            "id": "cardA", "kind": "material",
            "body": {"appearance": {"version": "1.0.0", "forms": [{
                "formId": "front",
                "faces": [{"faceId": "default", "displayName": "正面",
                           "style": {"fontSize": 12}}],
            }]}},
        })
        for identifier, x in (("bg", 10), ("fg", 200)):
            made = lm.edit_element(project, identifier, "create",
                                   kind="region",
                                   geometry={"x": x, "y": 20, "width": 100,
                                             "height": 50}, z=1)
            self.assertTrue(made.ok, made.diagnostics)
            project = made.package
        return project

    def _window(self):
        window = lw.LayoutWindow(self._project())
        self.addCleanup(window.close)
        return window

    def test_assembly_has_canvas_and_tabs(self) -> None:
        window = self._window()
        self.assertEqual([window.tabs.tabText(index) for index in range(window.tabs.count())],
                         ["几何", "样式与图片", "命名面", "显示设置", "行动入口"])
        self.assertEqual(len(window.canvas.elements()), 2)
        self.assertIsNotNone(window._current_id(), "开页要自动选中一个元素")
        self.assertTrue(window.fields.values()["x"], "属性区要回显")

    def test_canvas_drag_applies_geometry(self) -> None:
        """画布手势 → 模型，且属性区同步刷新。

        小数只在 **1.2.0** 工程放行（M030-DECIMAL-C424）；0.2.9 会**拒绝并恢复原几何**，
        见 `test_old_version_decimal_restores_geometry`。
        """
        window = self._window()
        window._sync_selection("bg", from_list=True)
        before = window.fields.values()["x"]
        self.assertEqual(before, "10")
        window.canvas.geometry_requested.emit(
            "bg", {"x": 40, "y": 20, "width": 100, "height": 50})
        self.assertEqual(window.fields.values()["x"], "40",
                         "整数几何要回显")
        self.assertTrue(window.changed)

    def test_1210_decimal_applied_via_canvas(self) -> None:
        """**1.2.0** 工程上的小数几何要原样应用，不取整。"""
        project = self._project()
        project["formatVersion"] = "1.2.0"
        window = lw.LayoutWindow(project)
        self.addCleanup(window.close)
        window._sync_selection("bg", from_list=True)
        window.canvas.geometry_requested.emit(
            "bg", {"x": 40.5, "y": 20, "width": 100.25, "height": 50})
        self.assertEqual(window.fields.values()["x"], "40.5")
        self.assertEqual(window.fields.values()["width"], "100.25")

    def test_old_version_decimal_restores_geometry(self) -> None:
        """旧版小数被拒时**恢复原几何**并提示另存升级（C435 第 2 点）。"""
        window = self._window()          # 0.2.9
        window._sync_selection("bg", from_list=True)
        window.canvas.geometry_requested.emit(
            "bg", {"x": 40.5, "y": 20, "width": 100, "height": 50})
        self.assertEqual(window.fields.values()["x"], "10",
                         "被拒后要恢复原几何，不静默取整")
        element = next(one for one in lm.read_elements(window.project)
                       if one["id"] == "bg")
        self.assertEqual(element["x"], 10)

    def test_canvas_select_backsyncs_list(self) -> None:
        """画布反选列表，且不循环发信号。"""
        window = self._window()
        window.canvas.selected.emit("fg")
        self.assertEqual(window._current_id(), "fg")
        self.assertEqual(window.fields.values()["x"], "200")

    def test_fields_edit_shares_latest_candidate(self) -> None:
        """三个属性区共用**同一份最新候选**，上一项修改不被旧副本覆盖。"""
        window = self._window()
        window._sync_selection("bg", from_list=True)
        window.fields.set_values(x="55")
        self.assertTrue(window.fields.apply(), window.fields.hint_text())
        window.visibility.set_checked(["p1"])
        self.assertTrue(window.visibility.apply(),
                        window.visibility.hint_text())
        element = next(one for one in lm.read_elements(window.project)
                       if one["id"] == "bg")
        self.assertEqual(element["x"], 55, "几何的修改没被旧副本覆盖")
        # 显示条件在**顶层** `actorVisibility`，不在元素对象上
        actors = lw_actors(window.project, "bg")
        self.assertEqual(actors, ["p1"])

    def test_actor_switch_does_not_write(self) -> None:
        window = self._window()
        before = json.dumps(window.project, sort_keys=True)
        window.visibility.set_actor("p1")
        self.assertEqual(window.canvas.actor_id(), "p1")
        self.assertEqual(json.dumps(window.project, sort_keys=True), before,
                         "切换视角不写工程")

    def test_adopt_then_save_reopen(self) -> None:
        """采用并保存重开后几何与绑定都在。"""
        from native_author import rules_document as rd
        project = self._project()
        # 小数要 1.2.0 才放行（同 `test_1210_decimal_applied_via_canvas`）
        project["formatVersion"] = "1.2.0"
        window = lw.LayoutWindow(project)
        self.addCleanup(window.close)
        window._sync_selection("bg", from_list=True)
        window.fields.set_values(x="40.5")
        self.assertTrue(window.fields.apply(), window.fields.hint_text())
        window.face_binding.set_element(window.project, "bg")
        self.assertTrue(window.face_binding.bind(),
                        window.face_binding.hint_text())
        self.assertTrue(window.apply(), "有改动才 apply")

        directory = Path(tempfile.mkdtemp(prefix="m030wb_"))
        try:
            target = directory / "工作台 工程.json"
            saved = rd.save_rules_project(window.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            element = next(one for one in lm.read_elements(back.package)
                           if one["id"] == "bg")
            self.assertEqual(element["x"], 40.5)
            face = lm.resolve_element_face(back.package, "bg")
            self.assertIsNotNone(face, "绑定要一起保存")
            self.assertEqual(face["faceId"], "default")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_cancel_keeps_opened(self) -> None:
        window = self._window()
        before = json.dumps(window._opened, sort_keys=True)
        window._sync_selection("bg", from_list=True)
        window.fields.set_values(x="99")
        self.assertTrue(window.fields.apply())
        window.reject()
        self.assertEqual(json.dumps(window._opened, sort_keys=True), before)
        self.assertFalse(window.changed)


class C437ScrollTests(unittest.TestCase):
    """C437 `QA-M030-SCROLL01`：大画布在窄视口里可滚到右下。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_scroll_area_exists_and_extent_follows_scene(self) -> None:
        """画布在 `QScrollArea` 里，最小内容尺寸 = 场景 × 缩放（向上取整）。"""
        from PySide6.QtWidgets import QScrollArea
        from native_author import layout_window as lw
        window = lw.LayoutWindow(base_project())
        self.addCleanup(window.close)
        self.assertIsInstance(window.canvas_scroll, QScrollArea)
        self.assertIs(window.canvas_scroll.widget(), window.canvas)
        window.canvas._canvas = {"width": 1200, "height": 900}
        window._sync_canvas_extent()
        scale = window.canvas.scale()
        self.assertEqual(window.canvas.minimumWidth(),
                         int(__import__("math").ceil(1200 * scale)))
        self.assertEqual(window.canvas.minimumHeight(),
                         int(__import__("math").ceil(900 * scale)))

    def test_no_invalid_extent_without_scene(self) -> None:
        """没有场景尺寸时不留无效滚动范围。"""
        from native_author import layout_window as lw
        window = lw.LayoutWindow(base_project())
        self.addCleanup(window.close)
        window.canvas._canvas = None
        window._sync_canvas_extent()
        self.assertEqual(window.canvas.minimumWidth(), 0)
        self.assertEqual(window.canvas.minimumHeight(), 0)


class CanvasSizeEntryTests(unittest.TestCase):
    """M030-STYLE-SIZE-C444 第 2 点：工作台的画布尺寸入口。

    具名：**画布尺寸改动后滚动范围对应，非法及无布局保旧**。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _window(self, project: dict):
        window = lw.LayoutWindow(project)
        self.addCleanup(window.close)
        return window

    def test_echo_and_apply_changes_scroll_extent(self) -> None:
        """改尺寸 → 回显更新、滚动范围跟着变。"""
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        window = self._window(project)
        self.assertEqual(window.canvas_width_box.text(), "800")
        self.assertEqual(window.canvas_height_box.text(), "600")
        window.canvas_width_box.setText("1200")
        window.canvas_height_box.setText("900")
        self.assertTrue(window._apply_canvas_size(), window.hint.text())
        canvas = lm.canvas_size(window._candidate)
        self.assertEqual((canvas["width"], canvas["height"]), (1200, 900))
        # `canvas_size` 只回宽高，扩展键要直接读工程
        raw = window._candidate["document"]["presentation"]["canvas"]
        self.assertEqual(raw["extra"], "keep", "扩展键保留")
        self.assertEqual(window.canvas_width_box.text(), "1200",
                         "回显跟着更新")
        # 滚动范围按场景尺寸 × 缩放
        window.canvas.set_scale(1.0)
        self.assertEqual(window.canvas.minimumWidth(), 1200)
        self.assertEqual(window.canvas.minimumHeight(), 900)

    def test_illegal_values_refused_and_kept(self) -> None:
        """非法值拒绝、**保留输入**、工程不变。"""
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        window = self._window(project)
        before = json.dumps(window._candidate, sort_keys=True)
        for width, height in (("0", "600"), ("abc", "600"), ("-5", "600"),
                              ("800", "0"), ("1.5", "600"), ("", "600")):
            window.canvas_width_box.setText(width)
            window.canvas_height_box.setText(height)
            self.assertFalse(window._apply_canvas_size(),
                             f"({width!r},{height!r}) 应被拒")
            self.assertEqual(json.dumps(window._candidate, sort_keys=True),
                             before, "被拒不改工程")
            self.assertEqual(window.canvas_width_box.text(), width,
                             "保留作者输入")

    def test_no_layout_refused(self) -> None:
        """无布局时拒绝并提示先创建布局（`QA-M030-CANVAS-CREATE01`）。"""
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        project["document"].pop("presentation", None)
        window = self._window(project)
        self.assertEqual(window.canvas_width_box.text(), "")
        window.canvas_width_box.setText("300")
        window.canvas_height_box.setText("200")
        self.assertFalse(window._apply_canvas_size())
        self.assertIn("被拒", window.hint.text())
        self.assertNotIn("presentation", window._candidate["document"],
                         "无布局不自动新建")

    def test_cancel_keeps_original(self) -> None:
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        window = self._window(project)
        before = json.dumps(window._opened, sort_keys=True)
        window.canvas_width_box.setText("1200")
        window.canvas_height_box.setText("900")
        self.assertTrue(window._apply_canvas_size())
        window.reject()
        self.assertEqual(json.dumps(window._opened, sort_keys=True), before)
        self.assertFalse(window.changed)


class StyleTabTests(unittest.TestCase):
    """M030-STYLE-SIZE-C444 第 1 点：工作台接入 `LayoutStyle`。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def test_style_tab_shares_latest_candidate(self) -> None:
        """样式改完后几何/画布同步，且**保留未涉及的样式键**。"""
        project = json.loads(SNAPSHOT_120.read_text(encoding="utf-8"))
        project["document"]["presentation"]["elements"][0]["style"] = {
            "note": "保留我"}
        window = lw.LayoutWindow(project)
        self.addCleanup(window.close)
        element_id = window._current_id()
        self.assertIsNotNone(element_id)
        window.style.set_style(text="标签", color="#ff0000",
                               backgroundColor="#ffffff", fontSize="12",
                               shape="rectangle")
        self.assertTrue(window.style.apply_style(),
                        window.style.hint_text())
        element = next(one for one in lm.read_elements(window.project)
                       if one["id"] == element_id)
        self.assertEqual(element["style"]["text"], "标签")
        self.assertEqual(element["style"]["note"], "保留我",
                         "未涉及的样式键保留")
        self.assertTrue(window.changed)
        # 画布同步收到新候选
        painted = next(one for one in window.canvas.elements()
                       if one["id"] == element_id)
        self.assertEqual(painted["style"]["text"], "标签")


class C454SizeInputTests(Fixture):
    """C454 `QA-M030-SIZE-INPUT01-v1`：尺寸输入的可表示性与可用范围提示。"""

    def test_unicode_digits_are_refused_with_named_hint(self) -> None:
        """`'²'.isdigit()` 是 True 但 `int('²')` 抛错——必须给具名提示。

        原来靠 `isdigit()` 判断，`ValueError` 原文
        （`invalid literal for int() with base 10`）直接漏成用户提示。
        """
        for bad in ("²", "³", "１２", "١٢"):
            problems: list[str] = []
            got = lw.LayoutWindow._parse_size(bad, "宽", problems)
            self.assertIsNone(got, f"{bad!r} 不该被接受")
            self.assertTrue(problems, f"{bad!r} 要给诊断")
            self.assertNotIn("invalid literal", problems[0],
                             f"{bad!r} 不许漏内部异常原文")

    def test_overlong_input_is_refused(self) -> None:
        """超长数字串要在**转换之前**被挡住，不给转换异常。"""
        problems: list[str] = []
        got = lw.LayoutWindow._parse_size("9" * 5000, "宽", problems)
        self.assertIsNone(got)
        self.assertIn("太长", problems[0])
        self.assertLess(len(problems[0]), 120, "提示不该被超长原文撑爆")

    def test_over_limit_keeps_text_and_project(self) -> None:
        """超限：提示可用范围、保留输入原文、工程原值不变。"""
        dialog = self.make()
        before = json.dumps(dialog._candidate, sort_keys=True,
                            ensure_ascii=False)
        dialog.canvas_width_box.setText("2147483648")
        dialog.canvas_height_box.setText("200")
        self.assertFalse(dialog._apply_canvas_size())
        hint = dialog.hint.text()
        self.assertIn("上限", hint, f"要给出可用范围：{hint}")
        self.assertIn("缩放", hint, "要说明范围与缩放相关")
        self.assertEqual(dialog.canvas_width_box.text(), "2147483648",
                         "原文要保留")
        self.assertEqual(
            json.dumps(dialog._candidate, sort_keys=True,
                       ensure_ascii=False), before, "工程原值不许改")

    def test_normal_size_still_applies(self) -> None:
        """正常 1200 照常生效（原来能用的不许被新校验误伤）。"""
        dialog = self.make()
        dialog.canvas_width_box.setText("1200")
        dialog.canvas_height_box.setText("200")
        self.assertTrue(dialog._apply_canvas_size(), dialog.hint.text())
        self.assertEqual(dialog.canvas.minimumWidth(), 1200)


class C456BenchWidthTests(Fixture):
    """C456 `QA-M030-BENCH-WIDTH01-v1`：放进 1024×576、键盘可达、提示跟调色板。"""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialogButtonBox
        cls.QColor = QColor
        cls.QPalette = QPalette
        cls.QTest = QTest
        cls.QDialogButtonBox = QDialogButtonBox

    def test_dialog_fits_1024x576(self) -> None:
        """最小宽度必须放得进 1024 逻辑工作区（原来六个按钮一行撑到 1186）。"""
        dialog = self.make()
        dialog.resize(1024, 576)
        dialog.show()
        self.application.processEvents()
        self.assertLessEqual(dialog.minimumSizeHint().width(), 1024,
                             "最小宽度要能放进 1024")
        self.assertLessEqual(dialog.minimumSizeHint().height(), 576,
                             "最小高度要能放进 576")

    def test_ok_and_cancel_inside_workspace(self) -> None:
        """确定与取消的完整矩形要落在 1024×576 内。"""
        dialog = self.make()
        dialog.resize(1024, 576)
        dialog.show()
        self.application.processEvents()
        box = dialog.findChild(self.QDialogButtonBox)
        self.assertIsNotNone(box)
        for role in (self.QDialogButtonBox.StandardButton.Ok,
                     self.QDialogButtonBox.StandardButton.Cancel):
            button = box.button(role)
            self.assertIsNotNone(button)
            top_left = button.mapTo(dialog, button.rect().topLeft())
            bottom_right = button.mapTo(dialog, button.rect().bottomRight())
            self.assertGreaterEqual(top_left.x(), 0)
            self.assertGreaterEqual(top_left.y(), 0)
            self.assertLessEqual(bottom_right.x(), 1024,
                                 f"{button.text()} 右边界越界")
            self.assertLessEqual(bottom_right.y(), 576,
                                 f"{button.text()} 下边界越界")

    def test_keyboard_can_reach_and_apply(self) -> None:
        """Tab 到「改画布尺寸」、空格应用——键盘可完成录入。"""
        dialog = self.make()
        dialog.show()
        self.application.processEvents()
        dialog.canvas_width_box.setFocus()
        dialog.canvas_width_box.setText("1200")
        from PySide6.QtCore import Qt as _Qt
        self.QTest.keyClick(dialog.canvas_width_box, _Qt.Key.Key_Tab)
        self.QTest.keyClick(self.application.focusWidget(), _Qt.Key.Key_Tab)
        self.assertIs(self.application.focusWidget(),
                      dialog.canvas_apply_button,
                      "Tab 要能落到应用按钮")
        self.QTest.keyClick(dialog.canvas_apply_button, _Qt.Key.Key_Space)
        self.application.processEvents()
        self.assertEqual(dialog.canvas.minimumWidth(), 1200)

    def test_hint_follows_palette_not_hardcoded(self) -> None:
        """提示色跟随调色板：黑底白字主题下仍是可读的前景色。"""
        application = self.application
        original = application.palette()
        try:
            themed = self.QPalette(original)
            themed.setColor(self.QPalette.ColorRole.Window, self.QColor("black"))
            themed.setColor(self.QPalette.ColorRole.WindowText,
                            self.QColor("white"))
            application.setPalette(themed)
            dialog = self.make()
            dialog._say("被拒：宽 只接受十进制整数", error=True)
            self.assertEqual(
                dialog.hint.palette().color(
                    self.QPalette.ColorRole.WindowText).name(), "#ffffff",
                "错误提示也要用调色板前景色，不能是硬编码红")
            dialog._say("已改画布为 1200×600（草稿）", error=False)
            self.assertEqual(
                dialog.hint.palette().color(
                    self.QPalette.ColorRole.WindowText).name(), "#ffffff")
        finally:
            application.setPalette(original)

    def test_say_still_uses_words_not_color_only(self) -> None:
        """拒绝与成功用**文字**表达（不靠颜色区分）。"""
        dialog = self.make()
        dialog._say("被拒：宽 必须大于 0", error=True)
        self.assertIn("被拒", dialog.hint.text())
        dialog._say("已改画布为 1200×600（草稿）", error=False)
        self.assertIn("已", dialog.hint.text())


if __name__ == "__main__":
    unittest.main()
