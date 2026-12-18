"""C359 回归：打开候选失败**不得先保存旧工程**。

`EC-NEXT-N2B-RULES-WINDOW / 2026-12-06-v3`；细则
[round359/detail.md](../../../reports/codex/TASK-00-15/20261206-round359/detail.md)。

精确完成门：
1. `open_project` 先 `Path → _read_text → read_rules_project` 预检；
   **任一失败就返回，不调 `_confirm_replace`**（不弹保存、不写盘），
   旧 applied/path/dirty/选中槽/图片/磁盘全不变。
2. 候选合法才问未保存门；返回/保存失败 → 保旧。
3. 确认通过后**重读实际目标**并再校验，成功才采用；
   同文件 dirty 选保存会改变目标，**必须读保存后的新内容**，不能采用预检旧值。
4. 第二次读取失败 → 保当前工程，不回滚用户已成功的保存、不谎称磁盘未写。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

TINY_PNG = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"


def _package_with_image() -> dict:
    package = md.empty_material_package("shop")
    package = md.add_card_material(package, "card_a").package
    package = md.add_form(package, "card_a", "front").package
    package = md.add_face(package, "card_a", "front", "default").package
    added = md.import_image(package, "art", TINY_PNG,
                            package_path="assets/art.png")
    assert added.ok, added.diagnostics
    styled = md.set_face_style(added.package, "card_a", "front", "default",
                               {"text": "牌面", "imageAssetId": "art"})
    assert styled.ok, styled.diagnostics
    return styled.package


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        self.B = QMessageBox.StandardButton
        self._question = QMessageBox.question
        self.asked: list[str] = []
        self.answer = self.B.Discard
        QMessageBox.question = staticmethod(self._recorded)
        self.directory = Path(tempfile.mkdtemp(prefix="c359_"))
        self.windows = []

    def _recorded(self, *args, **kwargs):
        self.asked.append(str(args[1]) if len(args) > 1 else "")
        return self.answer

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.question = self._question
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        shutil.rmtree(self.directory, ignore_errors=True)

    def make_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def dirty_project(self, window, name: str = "旧工程.json") -> Path:
        """建一个"磁盘空槽、内存有快照、dirty"的旧工程。"""
        window.new_project()
        target = self.directory / name
        self.assertTrue(window._save_to(target))
        window.import_material_text(json.dumps(_package_with_image(),
                                               ensure_ascii=False))
        self.assertTrue(window._unsaved_changes)
        return target


class BadCandidatePrecheckTests(_QtCase):
    """第 1 步：坏候选在任何提示之前就被拒。"""

    def _assert_rejected_without_prompt(self, window, target: Path,
                                        disk: Path) -> None:
        disk_before = disk.read_bytes()
        model_before = json.dumps(window.applied, sort_keys=True)
        path_before = window.path
        self.asked.clear()
        self.assertFalse(window.open_project(target),
                         f"{target.name} 应该被拒")
        self.assertEqual(self.asked, [],
                         "坏候选不许弹未保存门（那会先保存旧工程）")
        self.assertEqual(disk.read_bytes(), disk_before, "不许写盘")
        self.assertTrue(window._unsaved_changes, "dirty 必须保持")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), model_before)
        self.assertEqual(window.path, path_before)

    def test_bad_json_does_not_save_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        bad = self.directory / "invalid.json"
        bad.write_text("{not json", encoding="utf-8")
        self.answer = self.B.Save          # 故意选"保存"来暴露旧顺序
        self._assert_rejected_without_prompt(window, bad, old)

    def test_bad_encoding_does_not_save_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        bad = self.directory / "非utf8.json"
        bad.write_bytes(b"\xff\xfe\x00A\x00")
        self.answer = self.B.Save
        self._assert_rejected_without_prompt(window, bad, old)
        self.assertIn("UTF-8", window.status_label.text())

    def test_oversized_integer_does_not_save_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        project = rd.new_rules_project()
        project["document"]["revision"] = 9007199254740992
        bad = self.directory / "超大.json"
        bad.write_text(json.dumps(project), encoding="utf-8")
        self.answer = self.B.Save
        self._assert_rejected_without_prompt(window, bad, old)
        self.assertIn("2^53-1", window.status_label.text())

    def test_missing_file_does_not_save_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        self.answer = self.B.Save
        self._assert_rejected_without_prompt(
            window, self.directory / "不存在.json", old)

    def test_unsupported_version_does_not_save_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        project = rd.new_rules_project()
        project["document"]["schemaVersion"] = "0.2.7"
        bad = self.directory / "旧版本.json"
        bad.write_text(json.dumps(project), encoding="utf-8")
        self.answer = self.B.Save
        self._assert_rejected_without_prompt(window, bad, old)


class GateAfterPrecheckTests(_QtCase):
    """第 2 步：候选合法才问门；返回/取消都保旧。"""

    def test_gate_is_asked_for_valid_candidate(self) -> None:
        window = self.make_window()
        self.dirty_project(window)
        valid = self.directory / "合法.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), valid).ok)
        self.answer = self.B.Discard
        self.asked.clear()
        self.assertTrue(window.open_project(valid))
        self.assertTrue(self.asked, "合法候选应当弹未保存门")
        self.assertEqual(window.path, valid)
        self.assertFalse(window._unsaved_changes)

    def test_cancel_keeps_old_project(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        valid = self.directory / "合法.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), valid).ok)
        self.answer = self.B.Cancel
        model_before = json.dumps(window.applied, sort_keys=True)
        self.asked.clear()
        self.assertFalse(window.open_project(valid))
        self.assertTrue(self.asked)
        self.assertEqual(json.dumps(window.applied, sort_keys=True), model_before)
        self.assertEqual(window.path, old)
        self.assertTrue(window._unsaved_changes)
        self.assertIn("已返回", window.status_label.text())

    def test_save_then_open_writes_old_then_adopts_new(self) -> None:
        window = self.make_window()
        old = self.dirty_project(window)
        valid = self.directory / "合法.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), valid).ok)
        self.answer = self.B.Save
        self.assertTrue(window.open_project(valid))
        # 旧工程被明确保存（这是用户选择的结果）
        self.assertEqual(len(json.loads(old.read_text(encoding="utf-8"))
                             ["materialImports"]), 1)
        self.assertEqual(window.path, valid)

    def test_save_to_unwritable_path_does_not_switch(self) -> None:
        window = self.make_window()
        window.new_project()
        window.import_material_text(json.dumps(_package_with_image(),
                                               ensure_ascii=False))
        window.path = self.directory / "无此目录" / "x.json"
        window._unsaved_changes = True
        valid = self.directory / "合法.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), valid).ok)
        self.answer = self.B.Save
        self.assertFalse(window.open_project(valid), "保存失败就不该切换")
        self.assertNotEqual(window.path, valid)
        self.assertTrue(window._unsaved_changes)


class RereadAfterConfirmTests(_QtCase):
    """第 3 步：确认通过后重读实际目标，不能采用预检旧值。"""

    def test_same_file_save_then_open_reads_new_disk_content(self) -> None:
        """同文件 dirty 选保存：磁盘与内存都必须是**保存后的新内容**。"""
        window = self.make_window()
        window.new_project()
        same = self.directory / "同文件.json"
        self.assertTrue(window._save_to(same))
        # 磁盘此刻是空槽
        self.assertEqual(len(json.loads(same.read_text(encoding="utf-8"))
                             ["materialImports"]), 0)
        window.import_material_text(json.dumps(_package_with_image(),
                                               ensure_ascii=False))
        self.assertTrue(window._unsaved_changes)
        self.answer = self.B.Save
        self.assertTrue(window.open_project(same))
        on_disk = json.loads(same.read_text(encoding="utf-8"))
        self.assertEqual(len(on_disk["materialImports"]), 1, "磁盘应是保存后的新内容")
        self.assertEqual(len(window.applied["materialImports"]), 1,
                         "不能采用预检时的空槽旧值")
        self.assertEqual(json.dumps(window.applied, sort_keys=True),
                         json.dumps(on_disk, sort_keys=True))
        self.assertFalse(window._unsaved_changes)

    def test_precheck_value_is_not_used_when_disk_changed(self) -> None:
        """确认门期间目标被外部改写 → 要读新内容，不是预检那份。"""
        window = self.make_window()
        self.dirty_project(window)
        target = self.directory / "会被改.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), target).ok)

        original_question = QMessageBox_question = None
        # 在"确认门"这一刻改写目标文件，模拟确认期间磁盘变化
        def question_with_side_effect(*args, **kwargs):
            replacement = rd.new_rules_project("改过的")
            rd.save_rules_project(replacement, target)
            return self.B.Discard

        from PySide6.QtWidgets import QMessageBox
        QMessageBox.question = staticmethod(question_with_side_effect)
        try:
            self.assertTrue(window.open_project(target))
        finally:
            QMessageBox.question = staticmethod(self._recorded)
        self.assertEqual(window.applied["document"]["packageId"], "改过的",
                         "必须采用确认后重读的内容，而不是预检时的 pkg-demo")


class PreservedBehaviourTests(_QtCase):
    """C 已通过的范围不许被本次改动破坏。"""

    def test_placeholders_still_disabled(self) -> None:
        window = self.make_window()
        self.assertFalse(window.update_snapshot_button.isEnabled())
        self.assertFalse(window.playtest_button.isEnabled())

    def test_clean_window_opens_without_gate(self) -> None:
        window = self.make_window()
        valid = self.directory / "干净.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), valid).ok)
        self.asked.clear()
        self.assertTrue(window.open_project(valid))
        self.assertEqual(self.asked, [], "没有未保存改动就不该弹门")


if __name__ == "__main__":
    unittest.main()
