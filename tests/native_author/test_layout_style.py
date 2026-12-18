"""M030 布局样式与图片回归（M030-STYLE-C437）。

两条具名：

1. **样式与图片应用、清除和重开** —— 五属性与图片写入后可保存重开，
   清除只删相应键，其他样式/绑定/未编辑扩展保留。
2. **无效输入拒绝** —— 非法颜色、非法字号、非法形状、未声明素材都拒绝，
   且**保留输入**、不发信号。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_style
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

from native_author import layout_model as lm         # noqa: E402
from native_author import rules_document as rd        # noqa: E402
from native_author.layout_style import LayoutStyle    # noqa: E402

SNAPSHOT = (ROOT / "packages" / "contracts" / "schema" / "native-author"
            / "1.1.0" / "examples" / "rules-snapshot.json")


def sample() -> dict:
    """样例 + 一个带既有扩展样式与绑定的元素。"""
    project = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    project["document"]["presentation"] = {
        "canvas": {"width": 610, "height": 400},
        "elements": [{
            "id": "a", "kind": "material", "x": 0, "y": 0,
            "width": 10, "height": 10, "zIndex": 0,
            "binding": {"regionRef": {"id": "table"}},
            "style": {"note": "保留我"},
        }],
    }
    return project


def element_of(package: dict, element_id: str = "a") -> dict:
    return next(one for one in lm.read_elements(package)
                if one["id"] == element_id)


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, project: dict | None = None):
        widget = LayoutStyle()
        self.addCleanup(widget.close)
        project = project if project is not None else sample()
        self.assertTrue(widget.set_element(project, "a"))
        self.emitted: list[tuple[str, dict]] = []
        widget.edited.connect(
            lambda identifier, package: self.emitted.append(
                (identifier, package)))
        return widget, project


class ApplyTests(Fixture):
    """具名 ①：样式与图片应用、清除和重开。"""

    def test_apply_five_style_keys(self) -> None:
        """五属性一次写入。

        **字号用整数**：`fontSize` 的十进制只在**面**里有放行，元素样式的字号
        小数会被写门按「decimal outside material face fontSize」拒掉——
        这正是 C437 说的「不能把面字号或几何的放行范围套到布局样式」。
        见 `test_decimal_font_size_refused_by_gate`。
        """
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        widget, _ = self.make()
        widget.set_style(text="标签", color="#ff0000",
                         backgroundColor="#ffffff", fontSize="12",
                         shape="ellipse")
        QTest.mouseClick(widget.style_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(self.emitted), 1, widget.hint_text())
        style = element_of(self.emitted[0][1])["style"]
        self.assertEqual(style["text"], "标签")
        self.assertEqual(style["color"], "#ff0000")
        self.assertEqual(style["fontSize"], 12)
        self.assertEqual(style["shape"], "ellipse")
        self.assertEqual(style["note"], "保留我",
                         "未编辑的扩展键要保留")

    def test_decimal_font_size_refused_by_gate(self) -> None:
        """元素样式字号的小数由**写门**拒（1.1.0 不放行）。"""
        widget, _ = self.make()
        widget.set_style(text="t", color="#000000",
                         backgroundColor="#ffffff", fontSize="12.5",
                         shape="rectangle")
        self.assertFalse(widget.apply_style(), "写门要拒元素样式的小数字号")
        self.assertIn("decimal outside material face fontSize",
                      widget.hint_text())
        self.assertEqual(self.emitted, [])

    def test_text_not_trimmed(self) -> None:
        widget, _ = self.make()
        widget.set_style(text="  前后有空格\n第二行", color="#000000",
                         backgroundColor="#ffffff", fontSize="10",
                         shape="rectangle")
        self.assertTrue(widget.apply_style(), widget.hint_text())
        style = element_of(self.emitted[0][1])["style"]
        self.assertEqual(style["text"], "  前后有空格\n第二行",
                         "text 原样，不 trim")

    def test_image_written_into_style_and_cleared(self) -> None:
        """`imageAssetId` 在 **style** 里，不在 binding；清除只删该键。"""
        widget, _ = self.make()
        assets = LayoutStyle.asset_candidates(widget._project)
        self.assertTrue(assets, "样例应有素材")
        widget.set_image(assets[0])
        self.assertTrue(widget.apply_image(), widget.hint_text())
        element = element_of(self.emitted[-1][1])
        self.assertEqual(element["style"]["imageAssetId"], assets[0])
        self.assertEqual(element["binding"], {"regionRef": {"id": "table"}},
                         "binding 不该被写成图片")

        widget.set_element(self.emitted[-1][1], "a")
        widget.set_image("")
        self.assertTrue(widget.apply_image(), widget.hint_text())
        element = element_of(self.emitted[-1][1])
        self.assertNotIn("imageAssetId", element["style"],
                         "清除 = 删键")
        self.assertEqual(element["binding"], {"regionRef": {"id": "table"}},
                         "其他绑定保留")

    def test_save_reopen_keeps_style_and_extensions(self) -> None:
        widget, _ = self.make()
        widget.set_style(text="标题", color="#123456",
                         backgroundColor="#abcdef", fontSize="14",
                         shape="rectangle")
        self.assertTrue(widget.apply_style(), widget.hint_text())
        assets = LayoutStyle.asset_candidates(widget.project)
        widget.set_element(widget.project, "a")
        widget.set_image(assets[0])
        self.assertTrue(widget.apply_image(), widget.hint_text())

        directory = Path(tempfile.mkdtemp(prefix="m030st_"))
        try:
            target = directory / "样式 工程.json"
            saved = rd.save_rules_project(widget.project, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            style = element_of(back.package)["style"]
            self.assertEqual(style["text"], "标题")
            self.assertEqual(style["color"], "#123456")
            self.assertEqual(style["imageAssetId"], assets[0])
            self.assertEqual(style["note"], "保留我", "扩展键重开后还在")
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_echoes_existing_style(self) -> None:
        project = sample()
        project["document"]["presentation"]["elements"][0]["style"] = {
            "text": "旧", "color": "#010203", "backgroundColor": "#040506",
            "fontSize": 9, "shape": "ellipse", "note": "保留我"}
        widget = LayoutStyle()
        self.addCleanup(widget.close)
        self.assertTrue(widget.set_element(project, "a"))
        self.assertEqual(widget.style_values()["text"], "旧")
        self.assertEqual(widget.style_values()["fontSize"], "9")
        self.assertEqual(widget.style_values()["shape"], "ellipse")

    def test_project_attribute_returns_latest(self) -> None:
        widget, _ = self.make()
        widget.set_style(text="x", color="#000000",
                         backgroundColor="#ffffff", fontSize="8",
                         shape="rectangle")
        self.assertTrue(widget.apply_style())
        self.assertEqual(element_of(widget.project)["style"]["text"], "x")


class RefuseTests(Fixture):
    """具名 ②：无效输入拒绝。"""

    def _refuse(self, widget, **values) -> None:
        widget.set_style(**values)
        before = widget.style_values()
        self.assertFalse(widget.apply_style(), f"{values} 应被拒")
        self.assertEqual(self.emitted, [], "被拒不发信号")
        self.assertEqual(widget.style_values(), before,
                         "**保留作者输入**")

    def test_bad_color_refused(self) -> None:
        widget, _ = self.make()
        for bad in ("red", "#abc", "#gggggg", "", "#1234567"):
            self._refuse(widget, text="t", color=bad,
                         backgroundColor="#ffffff", fontSize="10",
                         shape="rectangle")

    def test_bad_font_size_refused(self) -> None:
        widget, _ = self.make()
        for bad in ("", "0", "-1", "abc", "nan", "inf"):
            self._refuse(widget, text="t", color="#000000",
                         backgroundColor="#ffffff", fontSize=bad,
                         shape="rectangle")

    def test_bad_shape_refused(self) -> None:
        """非法形状要被拒。

        `set_style` 用 `findData`，非法值设不进去（组合框里没有这一项），
        所以这里**直接往组合框加一项**再选中，模拟"作者选了个非法值"。
        """
        widget, _ = self.make()
        widget.set_style(text="t", color="#000000",
                         backgroundColor="#ffffff", fontSize="10")
        widget.shape_box.addItem("triangle", "triangle")
        widget.shape_box.setCurrentIndex(widget.shape_box.count() - 1)
        self.assertEqual(widget.style_values()["shape"], "triangle")
        before = widget.style_values()
        self.assertFalse(widget.apply_style())
        self.assertIn("形状只能是", widget.hint_text())
        self.assertEqual(self.emitted, [])
        self.assertEqual(widget.style_values(), before, "保留作者输入")

    def test_unknown_asset_refused(self) -> None:
        widget, _ = self.make()
        widget.set_image("no-such-asset")
        self.assertFalse(widget.apply_image())
        self.assertIn("库里没有这张图片", widget.hint_text())
        self.assertEqual(self.emitted, [])

    def test_unknown_element_reports(self) -> None:
        widget, _ = self.make()
        self.assertFalse(widget.set_element(sample(), "nope"))
        self.assertIsNone(widget.element_id())
        self.assertIn("没有元素", widget.hint_text())


if __name__ == "__main__":
    unittest.main()
