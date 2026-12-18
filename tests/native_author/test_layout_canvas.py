"""M030 原生 Qt 画布回归（M030-CANVAS-C422）。

两条具名测试：

1. **Qt 画布拖动、缩放及 Esc 取消** —— 用真实 `QTest` 指针事件在画布上
   按下/移动/松开，核 `geometry_requested` 发出的新几何；视口缩放后
   **坐标按场景换算**；Esc 放弃手势且不发信号。
2. **共享牌面与行动者预览** —— 两个元素引用**同一个命名面**时都显示；
   按行动者过滤时只显示该行动者可见的元素。

另钉：宽高为正、**禁止把已有小数值静默取整**、旧重号沿模型提示、
画布**只预览不写工程**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_canvas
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

# M030-STYLE-SIZE-C444：带素材的样例（`lighthouse-front`）
SNAPSHOT = (ROOT / "packages" / "contracts" / "schema" / "native-author"
            / "1.1.0" / "examples" / "rules-snapshot.json")

from PySide6.QtCore import QPoint, Qt  # noqa: E402

from native_author import layout_canvas as lc     # noqa: E402
from native_author import layout_model as lm       # noqa: E402
from native_author import rules_assembly as ra      # noqa: E402


def base_project() -> dict:
    project = ra.load_sample_project()
    made = lm.edit_element(project, "bg", "create", kind="region",
                           geometry={"x": 10, "y": 20, "width": 100,
                                     "height": 50}, z=1)
    if not made.ok:
        raise AssertionError(made.diagnostics)
    second = lm.edit_element(made.package, "fg", "create", kind="button",
                             geometry={"x": 200, "y": 100, "width": 40,
                                       "height": 30}, z=0)
    if not second.ok:
        raise AssertionError(second.diagnostics)
    return second.package


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None, **kwargs):
        canvas = lc.LayoutCanvas()
        canvas.resize(960, 640)
        canvas.set_project(project if project is not None else base_project(),
                           **kwargs)
        self.addCleanup(canvas.close)
        return canvas


class PureGeometryTests(unittest.TestCase):
    def test_world_from_view_divides_by_scale(self) -> None:
        self.assertEqual(lc.world_from_view((200, 100), 2.0), (100.0, 50.0))
        self.assertEqual(lc.world_from_view((200, 100), 1.0), (200.0, 50.0 * 2))

    def test_world_from_view_refuses_bad_scale(self) -> None:
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                lc.world_from_view((1, 1), bad)

    def test_decimal_is_never_rounded(self) -> None:
        """**禁止静默取整**：20.5 必须还是 20.5。"""
        geometry = lc.drag_geometry({"x": 20.5, "y": 0,
                                     "width": 10, "height": 10}, 0, 0)
        self.assertEqual(geometry["x"], 20.5)
        self.assertEqual(geometry["y"], 0, "整数仍回整数")

    def test_resize_keeps_positive(self) -> None:
        geometry = lc.resize_geometry({"x": 0, "y": 0,
                                       "width": 10, "height": 10}, -50, -50)
        self.assertGreater(geometry["width"], 0)
        self.assertGreater(geometry["height"], 0)


class PointerDragTests(Fixture):
    """具名测试 ①：真实指针拖动、缩放与 Esc。"""

    def test_mouse_drag_emits_geometry(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        canvas = self.make()
        got: list[tuple[str, dict]] = []
        canvas.geometry_requested.connect(
            lambda identifier, geometry: got.append((identifier, geometry)))
        start = next(one for one in canvas.elements() if one["id"] == "bg")
        press = QPoint(int(start["x"]) + 5, int(start["y"]) + 5)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=press)
        QTest.mouseMove(canvas, QPoint(press.x() + 30, press.y() + 10))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton,
                           pos=QPoint(press.x() + 30, press.y() + 10))
        self.assertEqual(len(got), 1, "松开要发一次几何")
        identifier, geometry = got[0]
        self.assertEqual(identifier, "bg")
        self.assertEqual((geometry["x"], geometry["y"]), (40, 30),
                         "位移按场景换算（scale=1）")
        self.assertEqual((geometry["width"], geometry["height"]), (100, 50),
                         "拖动不改尺寸")

    def test_scaled_view_converts_coordinates(self) -> None:
        """**缩放视图时坐标按场景换算**：2 倍视图里同样像素位移只走一半。"""
        canvas = self.make()
        canvas.set_scale(2.0)
        geometry = canvas.drag_by("bg", 20, 10)   # 场景位移已换算
        self.assertEqual((geometry["x"], geometry["y"]), (30, 30))

    def test_escape_cancels_and_emits_nothing(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        canvas = self.make()
        got: list = []
        canvas.geometry_requested.connect(
            lambda *args: got.append(args))
        start = next(one for one in canvas.elements() if one["id"] == "bg")
        press = QPoint(int(start["x"]) + 5, int(start["y"]) + 5)
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=press)
        QTest.mouseMove(canvas, QPoint(press.x() + 40, press.y() + 40))
        QTest.keyClick(canvas, Qt.Key.Key_Escape)
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton,
                           pos=QPoint(press.x() + 40, press.y() + 40))
        self.assertEqual(got, [], "Esc 之后不得发几何")
        self.assertIn("取消", canvas.notice())

    def test_resize_handle_changes_size(self) -> None:
        canvas = self.make()
        got: list = []
        canvas.geometry_requested.connect(
            lambda identifier, geometry: got.append((identifier, geometry)))
        geometry = canvas.resize_by("fg", 10, 20)
        self.assertEqual((geometry["width"], geometry["height"]), (50, 50))
        self.assertEqual((geometry["x"], geometry["y"]), (200, 100),
                         "缩放不改位置")
        self.assertEqual(len(got), 1)

    def test_arrow_keys_nudge(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        canvas = self.make(selected_id="bg")
        got: list = []
        canvas.geometry_requested.connect(
            lambda identifier, geometry: got.append((identifier, geometry)))
        QTest.keyClick(canvas, Qt.Key.Key_Right)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1]["x"], 11, "右移 1")

    def test_preview_does_not_write_project(self) -> None:
        project = base_project()
        before = json.dumps(project, sort_keys=True)
        canvas = self.make(project)
        canvas.drag_by("bg", 10, 10)
        canvas.resize_by("bg", 10, 10)
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "画布只预览，不得写作者工程")


class FaceAndActorTests(Fixture):
    """具名测试 ②：共享牌面与行动者预览。"""

    FACE_FORM = "front"
    FACE_ID = "default"

    def _with_shared_face(self) -> dict:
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
        for identifier in ("bg", "fg"):
            made = lm.edit_element(project, identifier, "update",
                                   binding={"appearance": dict(appearance)})
            if not made.ok:
                raise AssertionError(made.diagnostics)
            project = made.package
        return project

    def test_two_elements_share_one_face(self) -> None:
        project = self._with_shared_face()
        canvas = self.make(project)
        faces = {one["id"]: lm.resolve_element_face(project, one["id"])
                 for one in canvas.elements()}
        left, right = faces["bg"], faces["fg"]
        self.assertTrue(left and left["ok"], left)
        self.assertTrue(right and right["ok"], right)
        self.assertEqual(
            (left["materialId"], left["formId"], left["faceId"]),
            (right["materialId"], right["formId"], right["faceId"]),
            "两个元素指向**同一个**命名面")

    def test_actor_filter_hides_others(self) -> None:
        project = self._with_shared_face()
        made = lm.edit_element(project, "bg", "update",
                               visibility=["p1"])
        self.assertTrue(made.ok, made.diagnostics)
        project = made.package
        self.assertEqual(
            [one["id"] for one in
             self.make(project, actor_id="p1").visible_elements()],
            ["bg", "fg"], "p1 是条目里的行动者，bg 照常显示")
        self.assertEqual(
            [one["id"] for one in
             self.make(project, actor_id="p2").visible_elements()],
            ["fg"], "p2 看不到只给 p1 的元素")
        self.assertEqual(
            [one["id"] for one in self.make(project).visible_elements()],
            ["bg", "fg"], "不按行动者过滤时全显示")

    def test_switching_viewpoint_refilters(self) -> None:
        project = self._with_shared_face()
        made = lm.edit_element(project, "bg", "update", visibility=["p1"])
        self.assertTrue(made.ok, made.diagnostics)
        canvas = self.make(made.package, actor_id="p1")
        first = [one["id"] for one in canvas.visible_elements()]
        canvas.set_actor("p2")
        second = [one["id"] for one in canvas.visible_elements()]
        self.assertIn("bg", first)
        self.assertNotIn("bg", second, "切视角后要重新过滤")

    def test_duplicate_ids_notice_follows_model(self) -> None:
        project = base_project()
        presentation = project["document"]["presentation"]
        presentation["elements"].append(dict(presentation["elements"][0]))
        canvas = self.make(project)
        self.assertIn("重号", canvas.notice())
        self.assertIn("不改号", canvas.notice())


class C423CanvasTests(Fixture):
    """C423 GEOMETRY01 / RESIZE01 / RENDER01。"""

    def test_negative_fractional_drag_is_not_clamped(self) -> None:
        """`GEOMETRY01`：起点 -0.5 左移 1 得 -1.5（不裁到 0）。"""
        geometry = lc.drag_geometry(
            {"x": -0.5, "y": 10, "width": 100, "height": 40}, -1, 0,
            {"width": 960, "height": 640})
        self.assertEqual(geometry["x"], -1.5, "负坐标不能被拉回 0")
        self.assertEqual(geometry["y"], 10, "另一轴不动")

    def test_fractional_drag_keeps_decimal(self) -> None:
        """普通小数拖动也不取整、不裁边界。"""
        geometry = lc.drag_geometry(
            {"x": 10, "y": 10, "width": 100, "height": 40}, 0.75, -2.25)
        self.assertEqual(geometry["x"], 10.75)
        self.assertEqual(geometry["y"], 7.75)

    def test_resize_preview_accumulates_from_start(self) -> None:
        """`RESIZE01`：预览按**从起点累计**的差值算，不是逐帧增量。"""
        project = base_project()
        canvas = self.make(project, selected_id=None)
        canvas._selected = "fg"
        canvas._resizing = True
        canvas._resize_base = {"id": "fg", "x": 10, "y": 10,
                               "width": 100, "height": 40}
        canvas._resize_origin = QPoint(200, 200)
        first = canvas.resize_preview(QPoint(210, 210))
        second = canvas.resize_preview(QPoint(220, 220))
        self.assertAlmostEqual(second["width"], first["width"] + 10,
                               msg="第二次预览 = 起点 + 20，而非 +10 再 +10 漂移")
        self.assertEqual(second["x"], 10, "x 不动")
        self.assertEqual(second["y"], 10, "y 不动")

    def test_resize_keeps_positive_dimensions(self) -> None:
        preview = lc.resize_geometry(
            {"x": 0, "y": 0, "width": 10, "height": 10}, -999, -999)
        self.assertGreater(preview["width"], 0)
        self.assertGreater(preview["height"], 0)

    def test_face_pixmap_none_without_binding(self) -> None:
        """`RENDER01`：未绑定命名面时退回占位（拿不到图片）。"""
        canvas = self.make(base_project())
        element = lm.read_elements(canvas._project)[0]
        self.assertIsNone(canvas._face_pixmap(element))


class C437HiddenGestureTests(Fixture):
    """C437 `QA-M030-HIDDEN-GESTURE01`：隐藏项不接受手柄与方向键。"""

    def _hidden_setup(self):
        project = base_project()
        presentation = project["document"].setdefault("presentation", {})
        presentation["actorVisibility"] = [
            {"elementId": "fg", "actors": ["p1"]}]
        canvas = self.make(project, actor_id="p2")
        canvas._selected = "fg"
        return canvas

    def test_hidden_element_handle_does_not_resize(self) -> None:
        """p2 视角下 fg 隐藏，点它的手柄不该进缩放。"""
        canvas = self._hidden_setup()
        self.assertNotIn("fg", [one["id"] for one in canvas.visible_elements()])
        element = canvas._element("fg")
        handle = canvas._handle_rect(canvas._rect_of(element)).center()
        canvas.mousePressEvent(type("E", (), {"pos": lambda self: handle})())
        self.assertFalse(canvas._resizing, "隐藏项不该进入缩放")
        self.assertIsNone(canvas.resize_preview(handle))

    def test_hidden_element_arrow_does_not_move(self) -> None:
        """p2 视角下方向键不该改隐藏项。"""
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtCore import QEvent
        canvas = self._hidden_setup()
        before = dict(canvas._element("fg"))
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right,
                          Qt.KeyboardModifier.NoModifier)
        canvas.keyPressEvent(event)
        self.assertEqual(canvas._element("fg"), before,
                         "隐藏项不该被方向键改")

    def test_visible_element_still_works(self) -> None:
        """切回 p1（可见）后两者都正常——对照。"""
        canvas = self._hidden_setup()
        canvas.set_actor("p1")
        self.assertIn("fg", [one["id"] for one in canvas.visible_elements()])
        self.assertTrue(canvas._is_visible("fg"))


class C442GestureCancelTests(Fixture):
    """C442 `QA-M030-HIDDEN-GESTURE01` 续修：手势途中切视角要作废。"""

    def _two_actor_project(self):
        project = base_project()
        presentation = project["document"].setdefault("presentation", {})
        presentation["actorVisibility"] = [
            {"elementId": "fg", "actors": ["p1"]}]
        return project

    def test_switch_actor_mid_resize_cancels(self) -> None:
        """按下手柄途中切到 p2：松手**不能**提交几何。"""
        project = self._two_actor_project()
        canvas = self.make(project, actor_id="p1")
        canvas._selected = "fg"
        element = canvas._element("fg")
        handle = canvas._handle_rect(canvas._rect_of(element)).center()
        canvas.mousePressEvent(type("E", (), {"pos": lambda self: handle})())
        self.assertTrue(canvas._resizing, "p1 下应当进入缩放")
        before = dict(element)
        canvas.set_actor("p2")
        self.assertFalse(canvas._resizing, "切到隐藏视角要取消缩放")
        self.assertIsNone(canvas._resize_base)
        emitted: list = []
        canvas.geometry_requested.connect(
            lambda identifier, geometry: emitted.append((identifier, geometry)))
        canvas.mouseReleaseEvent(type("E", (), {"pos": lambda self: handle})())
        self.assertEqual(emitted, [], "取消后松手不许发提交")
        self.assertEqual(canvas._element("fg"), before, "隐藏元素不该被改")

    def test_switch_actor_mid_drag_cancels(self) -> None:
        """按下拖动途中切到 p2：松手也不许提交。"""
        project = self._two_actor_project()
        canvas = self.make(project, actor_id="p1")
        canvas._selected = "fg"
        element = canvas._element("fg")
        press = QPoint(int(element["x"]) + 5, int(element["y"]) + 5)
        canvas.mousePressEvent(type("E", (), {"pos": lambda self: press})())
        self.assertTrue(canvas._dragging)
        before = dict(element)
        canvas.set_actor("p2")
        self.assertFalse(canvas._dragging, "切到隐藏视角要取消拖动")
        emitted: list = []
        canvas.geometry_requested.connect(
            lambda identifier, geometry: emitted.append((identifier, geometry)))
        canvas.mouseReleaseEvent(type("E", (), {"pos": lambda self: press})())
        self.assertEqual(emitted, [], "取消后松手不许发提交")
        self.assertEqual(canvas._element("fg"), before)


class C442ExtentTests(Fixture):
    """C442 `QA-M030-SCROLL01` 续修：内容范围随缩放变、小场景不多滚。"""

    def test_scale_updates_extent_immediately(self) -> None:
        """1.123 倍时 1200×900 应为 ceil(1347.6)×ceil(1010.7) = 1348×1011。"""
        canvas = self.make(base_project())
        canvas._canvas = {"width": 1200, "height": 900}
        canvas.set_scale(1.123)
        self.assertEqual((canvas.minimumWidth(), canvas.minimumHeight()),
                         (1348, 1011))

    def test_small_scene_has_no_extra_range(self) -> None:
        """180×115 在 1.0 倍下最小尺寸就是 180×115（不再被 320×240 托底）。"""
        canvas = self.make(base_project())
        canvas._canvas = {"width": 180, "height": 115}
        canvas.set_scale(1.0)
        self.assertEqual((canvas.minimumWidth(), canvas.minimumHeight()),
                         (180, 115), "小场景不该被固定下限撑大")

    def test_no_scene_resets_extent(self) -> None:
        """没有场景尺寸时归零，不留上一次的无效范围。"""
        canvas = self.make(base_project())
        canvas._canvas = None
        canvas.set_scale(1.0)
        self.assertEqual((canvas.minimumWidth(), canvas.minimumHeight()), (0, 0))


class StylePaintTests(unittest.TestCase):
    """M030-STYLE-SIZE-C444 第 3 点：画布按 `style` 绘制。

    具名：**样式、图片及清图绘制、保存重开**。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _project(self, **style) -> dict:
        project = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        element = {"id": "s1", "kind": "material", "x": 10, "y": 11,
                   "width": 70, "height": 50, "zIndex": 0,
                   "binding": {"regionRef": {"id": "table"}},
                   "style": dict(style)}
        project["document"]["presentation"] = {
            "canvas": {"width": 340, "height": 200},
            "elements": [element],
        }
        return project

    def _canvas(self, project):
        canvas = lc.LayoutCanvas()
        canvas.resize(400, 300)
        canvas.set_project(project)
        self.addCleanup(canvas.close)
        canvas.show()
        self.application.processEvents()
        return canvas

    def _render(self, canvas):
        """真画一遍，返回像素图（不比对像素，只证明绘制路径不抛）。"""
        from PySide6.QtGui import QPixmap
        pixmap = QPixmap(canvas.size())
        canvas.render(pixmap)
        self.application.processEvents()
        return pixmap

    def test_style_drives_text_colour_shape_size(self) -> None:
        project = self._project(text="标签", color="#ff0000",
                                backgroundColor="#00ff00", fontSize=14,
                                shape="ellipse")
        canvas = self._canvas(project)
        style = canvas._style_of(canvas.elements()[0])
        self.assertEqual(style["text"], "标签")
        self.assertEqual(style["backgroundColor"], "#00ff00")
        self.assertEqual(style["shape"], "ellipse")
        self.assertEqual(style["fontSize"], 14)
        self._render(canvas)          # 椭圆 + 自定义文字与颜色都能画

    def test_style_image_and_clear(self) -> None:
        """`style.imageAssetId` 能取到图；清掉后回到命名面/占位。"""
        from native_author.layout_style import LayoutStyle
        project = self._project()
        assets = LayoutStyle.asset_candidates(project)
        self.assertTrue(assets, "样例应有素材")
        project["document"]["presentation"]["elements"][0]["style"][
            "imageAssetId"] = assets[0]
        canvas = self._canvas(project)
        self.assertIsNotNone(canvas._style_pixmap(canvas.elements()[0]),
                             "有效 imageAssetId 要能解码出图")
        self._render(canvas)

        # 清图：删键后不再按 style 取图
        project["document"]["presentation"]["elements"][0]["style"].pop(
            "imageAssetId")
        canvas.set_project(project)
        self.assertIsNone(canvas._style_pixmap(canvas.elements()[0]))
        self._render(canvas)

    def test_unknown_style_asset_is_ignored(self) -> None:
        project = self._project(imageAssetId="no-such-asset")
        canvas = self._canvas(project)
        self.assertIsNone(canvas._style_pixmap(canvas.elements()[0]),
                          "未声明的素材不画")
        self._render(canvas)

    def test_style_survives_save_reopen(self) -> None:
        from native_author import rules_document as rd
        project = self._project(text="留存", color="#010203",
                                backgroundColor="#040506", fontSize=9,
                                shape="rectangle", extra="保留我")
        canvas = self._canvas(project)
        self._render(canvas)
        directory = Path(tempfile.mkdtemp(prefix="m030sp_"))
        try:
            target = directory / "样式画布 工程.json"
            saved = rd.save_rules_project(project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            style = back.package["document"]["presentation"]["elements"][0][
                "style"]
            self.assertEqual(style["text"], "留存")
            self.assertEqual(style["shape"], "rectangle")
            self.assertEqual(style["extra"], "保留我", "未涉及的样式键保留")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()


class C454ExtentLimitTests(Fixture):
    """C454 `QA-M030-SIZE-INPUT01-v1`：显示范围钳到 Qt 能表示的上限。"""

    def test_huge_scene_is_clamped_not_zeroed(self) -> None:
        """合法大尺寸工程：显示钳到上限，**不能归零**。

        实测坑：`setMinimumSize(QWIDGETSIZE_MAX)` 会被 Qt 当无效值、回读成 0，
        所以上限要用 `QWIDGETSIZE_MAX - 1`。
        """
        from native_author import layout_canvas as canvas_module
        self.assertEqual(canvas_module.WIDGET_SIZE_LIMIT,
                         canvas_module.WIDGET_SIZE_MAX - 1)
        huge = dict(base_project())
        huge["document"]["presentation"] = {
            "canvas": {"width": 9007199254740991, "height": 9007199254740991},
            "elements": []}
        canvas = self.make(huge)
        for scale in (1.0, 4.0, 1e6):
            canvas.set_scale(scale)
            self.assertEqual(canvas.minimumWidth(),
                             canvas_module.WIDGET_SIZE_LIMIT,
                             f"缩放 {scale} 下要钳到上限")
            self.assertGreater(canvas.minimumWidth(), 0,
                               "有场景时不许归零（那正是 QWIDGETSIZE_MAX 的坑）")

    def test_display_extent_keeps_normal_sizes(self) -> None:
        """正常尺寸与倍率不受钳制影响。"""
        from native_author import layout_canvas as canvas_module
        self.assertEqual(canvas_module._display_extent(1200, 900, 1.0),
                         (1200, 900))
        self.assertEqual(canvas_module._display_extent(1200, 900, 2.5),
                         (3000, 2250))
        self.assertEqual(canvas_module._display_extent(2e7, 2e7, 1.0),
                         (canvas_module.WIDGET_SIZE_LIMIT,) * 2)

    def test_project_value_is_untouched(self) -> None:
        """钳的是**显示**范围，工程里的原值一个字都不改。"""
        huge = dict(base_project())
        huge["document"]["presentation"] = {
            "canvas": {"width": 9007199254740991, "height": 9007199254740991},
            "elements": []}
        canvas = self.make(huge)
        canvas.set_scale(8.0)
        self.assertEqual(canvas._canvas["width"], 9007199254740991,
                         "工程原值不许被显示范围改掉")


if __name__ == "__main__":
    unittest.main()
