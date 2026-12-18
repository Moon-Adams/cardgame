"""M030 布局属性区回归（M030-FIELDS-C428）。

两条具名：

1. **小数回显与应用** —— 用 Qt 实点把 `10.5` 改成 `-0.5`、宽改成 `40.25`，
   应用后 `edited` 发出候选工程，`canvas` 扩展键保留，**调用方原件不被改**。
2. **旧版和宽零拒绝** —— 1.0.0/1.1.0 工程填小数、宽填 0 都**不发信号**，
   就地显示原因；旧版还要提示需要另存升级。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_fields
```
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import layout_model as lm        # noqa: E402
from native_author.layout_fields import LayoutFields  # noqa: E402

SAMPLE = (ROOT / "packages" / "contracts" / "schema" / "native-author"
          / "1.2.0" / "geometry.json")


def project_of(version: str = "1.2.0") -> dict:
    project = json.loads(SAMPLE.read_text(encoding="utf-8"))
    project["formatVersion"] = version
    if version != "1.2.0":
        for element in project["document"]["presentation"]["elements"]:
            for key in ("x", "y", "width", "height"):
                if isinstance(element[key], float):
                    element[key] = int(element[key])
    return project


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def make(self, version: str = "1.2.0"):
        widget = LayoutFields()
        self.addCleanup(widget.close)
        project = project_of(version)
        self.assertTrue(widget.set_element(project, "a"))
        self.emitted: list[tuple[str, dict]] = []
        widget.edited.connect(
            lambda identifier, package: self.emitted.append(
                (identifier, package)))
        return widget, project


class EchoTests(Fixture):
    """具名测试 ①：小数回显与应用。"""

    def test_echoes_decimal_original_value(self) -> None:
        """**原值回显**：`10.5` 显示成 `"10.5"`，不取整、不截断。"""
        widget, _ = self.make()
        self.assertEqual(widget.values()["x"], "10.5")
        self.assertEqual(widget.values()["z"], "1", "图层是整数")

    def test_apply_decimal_via_real_click(self) -> None:
        """具名 ①：Qt **实点**把 `10.5` 改成 `-0.5`、宽改成 `40.25`。"""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        widget, project = self.make()
        before_x = project["document"]["presentation"]["elements"][0]["x"]

        widget._boxes["x"].clear()
        QTest.keyClicks(widget._boxes["x"], "-0.5")
        widget._boxes["width"].clear()
        QTest.keyClicks(widget._boxes["width"], "40.25")
        QTest.mouseClick(widget.apply_button, Qt.MouseButton.LeftButton)

        self.assertEqual(len(self.emitted), 1, "应用成功要发一次 edited")
        identifier, package = self.emitted[0]
        self.assertEqual(identifier, "a")
        element = next(one for one in lm.read_elements(package)
                       if one["id"] == "a")
        self.assertEqual(element["x"], -0.5)
        self.assertEqual(element["width"], 40.25)
        self.assertEqual(
            package["document"]["presentation"]["canvas"]["extra"], "keep",
            "canvas 扩展键保留")
        self.assertEqual(
            project["document"]["presentation"]["elements"][0]["x"], before_x,
            "**调用方原件不得被改**")

    def test_apply_keeps_integer_layer(self) -> None:
        widget, _ = self.make()
        widget.set_values(z="3")
        self.assertTrue(widget.apply(), widget.hint_text())
        _, package = self.emitted[0]
        element = next(one for one in lm.read_elements(package)
                       if one["id"] == "a")
        self.assertEqual(element["zIndex"], 3)


class RefuseTests(Fixture):
    """具名测试 ②：旧版和宽零拒绝。"""

    def test_old_version_decimal_refused_with_upgrade_hint(self) -> None:
        for version in ("1.0.0", "1.1.0"):
            widget, _ = self.make(version)
            self.assertIn("另存升级", widget.hint_text(),
                          "旧版要提示需要另存升级")
            widget.set_values(x="0.5")
            self.assertFalse(widget.apply(), f"{version} 不放宽小数")
            self.assertEqual(self.emitted, [], "被拒**不发信号**")
            self.assertIn("只接受整数", widget.hint_text())

    def test_width_zero_refused(self) -> None:
        for version in ("1.2.0", "1.1.0"):
            widget, _ = self.make(version)
            widget.set_values(width="0")
            self.assertFalse(widget.apply(), f"{version} 宽必须为正")
            self.assertEqual(self.emitted, [], "被拒不发信号")
            self.assertIn("大于 0", widget.hint_text())

    def test_decimal_layer_refused(self) -> None:
        widget, _ = self.make()
        widget.set_values(z="1.5")
        self.assertFalse(widget.apply())
        self.assertEqual(self.emitted, [])
        self.assertIn("整数", widget.hint_text())

    def test_blank_and_non_numeric_input_refused(self) -> None:
        widget, _ = self.make()
        widget.set_values(x="")
        self.assertFalse(widget.apply())
        self.assertIn("不能为空", widget.hint_text())
        widget.set_values(x="abc")
        self.assertFalse(widget.apply())
        self.assertIn("不是数", widget.hint_text())
        self.assertEqual(self.emitted, [])

    def test_unknown_element_clears(self) -> None:
        widget, _ = self.make()
        self.assertFalse(widget.set_element(project_of(), "nope"))
        self.assertIsNone(widget.element_id())
        self.assertEqual(widget.values()["x"], "")


class C429PrecisionTests(unittest.TestCase):
    """C429 `QA-M030-PRECISION01`：超精度原文要拒、合法小数要过。"""

    def test_over_precise_text_is_refused(self) -> None:
        """`10.50000000000000000001` 不能静默折成 10.5。

        修前 `float(raw)` 会把它折成 10.5 直接应用——作者写的精度被悄悄改值。
        """
        from native_author import layout_fields as lf
        with self.assertRaises(ValueError) as caught:
            lf.LayoutFields._number("10.50000000000000000001", "X")
        message = str(caught.exception)
        self.assertIn("X", message)
        self.assertTrue("往返" in message or "精度" in message, message)

    def test_legal_decimals_pass(self) -> None:
        """合法对照：`-0.5` 与 `40.25` 都能过，且保持小数。"""
        from native_author import layout_fields as lf
        self.assertEqual(lf.LayoutFields._number("-0.5", "X"), -0.5)
        self.assertEqual(lf.LayoutFields._number("40.25", "宽"), 40.25)

    def test_integer_text_still_returns_int(self) -> None:
        """整数仍回整数（下游按类型判版本接受度）。"""
        from native_author import layout_fields as lf
        self.assertEqual(lf.LayoutFields._number("10", "X"), 10)
        self.assertIsInstance(lf.LayoutFields._number("10", "X"), int)

    def test_non_number_is_refused(self) -> None:
        from native_author import layout_fields as lf
        with self.assertRaises(ValueError):
            lf.LayoutFields._number("abc", "X")


if __name__ == "__main__":
    unittest.main()
