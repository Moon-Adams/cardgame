"""M030 命名面绑定回归（M030-FACEUI-C432）。

具名：**双元素同面与单项解绑保存重开**。

用同面例（`1.1.0/examples/rules-snapshot.json` 的 `lighthouse_card/front/default`）
把两个元素指向同一面，再把其中一个解绑，保存重开后另一个仍可解析、
**无关绑定保留**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_face_binding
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

from native_author import layout_assets as la        # noqa: E402
from native_author import layout_model as lm          # noqa: E402
from native_author import rules_document as rd         # noqa: E402
from native_author.layout_face_binding import LayoutFaceBinding  # noqa: E402

SNAPSHOT = (ROOT / "packages" / "contracts" / "schema" / "native-author"
            / "1.1.0" / "examples" / "rules-snapshot.json")

FACE = {"definitionRef": {"id": "lighthouse_card"},
        "formId": "front", "faceId": "default"}


def two_elements() -> dict:
    """两个元素指向**同一个**命名面；`rightCard` 另有 `regionRef` 需保留。"""
    project = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    project["document"]["presentation"] = {
        "canvas": {"width": 610, "height": 400},
        "elements": [
            {"id": "leftCard", "kind": "material", "x": 30, "y": 50,
             "width": 130, "height": 140, "zIndex": 1,
             "binding": {"appearance": json.loads(json.dumps(FACE))}},
            {"id": "rightCard", "kind": "material", "x": 250, "y": 50,
             "width": 130, "height": 140, "zIndex": 1,
             "binding": {"regionRef": {"id": "table"},
                         "appearance": json.loads(json.dumps(FACE))}},
        ],
    }
    return project


def binding_of(package: dict, element_id: str) -> dict:
    element = next(one for one in package["document"]["presentation"]
                   ["elements"] if one["id"] == element_id)
    return element.get("binding") or {}


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, element: str = "leftCard"):
        widget = LayoutFaceBinding()
        self.addCleanup(widget.close)
        project = two_elements()
        self.assertTrue(widget.set_element(project, element))
        self.emitted: list[tuple[str, dict]] = []
        widget.edited.connect(
            lambda identifier, package: self.emitted.append(
                (identifier, package)))
        return widget, project


class SameFaceTests(Fixture):
    """具名：双元素同面与单项解绑保存重开。"""

    def test_lists_three_levels_from_project(self) -> None:
        widget, _ = self.make()
        self.assertEqual(widget.material_box.currentData(), "lighthouse_card")
        self.assertEqual(widget.form_box.currentData(), "front")
        self.assertEqual(widget.face_box.currentData(), "default")
        self.assertEqual(widget.current_ids(),
                         {"materialId": "lighthouse_card",
                          "formId": "front", "faceId": "default"},
                         "显示名给人看，存的是**稳定 ID**")

    def test_two_elements_share_one_face(self) -> None:
        project = two_elements()
        left = lm.resolve_element_face(project, "leftCard")
        right = lm.resolve_element_face(project, "rightCard")
        self.assertIsNotNone(left)
        self.assertIsNotNone(right)
        self.assertEqual(
            (left["materialId"], left["formId"], left["faceId"]),
            (right["materialId"], right["formId"], right["faceId"]),
            "两个元素指向同一命名面")

    def test_bind_via_real_click_keeps_other_bindings(self) -> None:
        """应用绑定只换 `appearance`，`regionRef` 保留。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        widget, _ = self.make("rightCard")
        QTest.mouseClick(widget.bind_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(self.emitted), 1, widget.hint_text())
        identifier, package = self.emitted[0]
        self.assertEqual(identifier, "rightCard")
        binding = binding_of(package, "rightCard")
        self.assertEqual(binding["appearance"], FACE)
        self.assertEqual(binding["regionRef"], {"id": "table"},
                         "其他绑定必须保留")

    def test_unbind_one_then_save_reopen(self) -> None:
        """**解绑一个后保存重开，另一个仍可解析且无关绑定保留**。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        widget, _ = self.make("rightCard")
        self.assertEqual(len(self.emitted), 0)
        QTest.mouseClick(widget.unbind_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(self.emitted), 1, widget.hint_text())
        _, unbound = self.emitted[0]
        binding = binding_of(unbound, "rightCard")
        self.assertNotIn("appearance", binding, "解绑只去掉 appearance")
        self.assertEqual(binding["regionRef"], {"id": "table"},
                         "无关绑定保留")

        directory = Path(tempfile.mkdtemp(prefix="m030face_"))
        try:
            target = directory / "同面 工程.json"
            saved = rd.save_rules_project(unbound, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            package = back.package
            self.assertIsNone(lm.resolve_element_face(package, "rightCard"),
                              "解绑的那个不再解析到面")
            left = lm.resolve_element_face(package, "leftCard")
            self.assertIsNotNone(left, "另一个仍可解析")
            self.assertEqual((left["materialId"], left["formId"],
                              left["faceId"]),
                             ("lighthouse_card", "front", "default"))
            self.assertEqual(binding_of(package, "rightCard")["regionRef"],
                             {"id": "table"})
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_unknown_reference_refused(self) -> None:
        """解析不到的引用要拒——**三项都选满**之后才到解析这一步。"""
        widget, _ = self.make()
        # 三项都有值，但面 ID 不存在
        widget.face_box.addItem("不存在（nopeFace）", "nopeFace")
        widget.face_box.setCurrentIndex(widget.face_box.count() - 1)
        self.assertEqual(widget.current_ids()["faceId"], "nopeFace")
        self.assertFalse(widget.bind(), "解析不到的引用要拒")
        # 模型比本控件的 `resolve_face` 预检更严（LAYOUT-023），提示更具体。
        # 这里只要求"被拒且有定位"，不锁定由谁拦下。
        self.assertIn("没有命名面 nopeFace", widget.hint_text())
        self.assertEqual(self.emitted, [], "被拒不发信号")

    def test_incomplete_selection_refused(self) -> None:
        """三项没选满时先拦在选满这一步（与解析不到分开报）。"""
        widget, _ = self.make()
        widget.form_box.clear()
        self.assertFalse(widget.bind())
        self.assertIn("三项都要选", widget.hint_text())
        self.assertEqual(self.emitted, [])

    def test_echoes_after_binding(self) -> None:
        widget, _ = self.make("leftCard")
        self.assertTrue(widget.bind(), widget.hint_text())
        _, package = self.emitted[0]
        widget.set_element(package, "leftCard")
        self.assertEqual(widget.current_ids()["faceId"], "default")

    def test_unknown_element_reports(self) -> None:
        widget, _ = self.make()
        self.assertFalse(widget.set_element(two_elements(), "nope"))
        self.assertIsNone(widget.element_id())
        self.assertIn("没有元素", widget.hint_text())


class C433ExtrasTests(unittest.TestCase):
    """C433 `QA-M030-FACEKEEP01`：同面重绑要保住扩展键；解绑保留其他绑定。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    @staticmethod
    def _merge(binding: dict, ids):
        """直接调 `_binding_with_appearance`（它只用 `_find` 与 `_element_id`）。"""
        from native_author.layout_face_binding import LayoutFaceBinding

        class _Probe:
            _element_id = "e"

            def _find(self, _identifier):
                return {"binding": binding}

        return LayoutFaceBinding._binding_with_appearance(_Probe(), ids)

    def test_same_face_keeps_appearance_extras(self) -> None:
        """`appearance` 与 `definitionRef` 上的 `note`/`tag` 不能丢。"""
        binding = {
            "appearance": {
                "definitionRef": {"id": "old", "tag": "keep"},
                "formId": "oldForm", "faceId": "oldFace",
                "note": "keep",
            },
            "regionRef": {"id": "table"},
        }
        merged = self._merge(binding, {"materialId": "matA",
                                       "formId": "formA", "faceId": "faceA"})
        self.assertEqual(merged["appearance"].get("note"), "keep")
        self.assertEqual(merged["appearance"]["definitionRef"].get("tag"),
                         "keep")
        self.assertEqual(merged["appearance"]["definitionRef"]["id"], "matA")
        self.assertEqual(merged["appearance"]["formId"], "formA")
        self.assertEqual(merged["appearance"]["faceId"], "faceA")
        self.assertEqual(merged["regionRef"], {"id": "table"})

    def test_unbind_keeps_region_ref(self) -> None:
        """解绑只移除 `appearance`，`regionRef` 保留。"""
        binding = {"appearance": {"definitionRef": {"id": "x"},
                                  "formId": "f", "faceId": "a"},
                   "regionRef": {"id": "table"}}
        merged = self._merge(binding, None)
        self.assertNotIn("appearance", merged)
        self.assertEqual(merged["regionRef"], {"id": "table"})


if __name__ == "__main__":
    unittest.main()
