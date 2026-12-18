"""N2A 下一版物料包回归（`EC-NEXT-N2A-MATERIAL-NEXT-REVISION / 2026-12-07-v1`）。

细则：[round362/detail.md](../../../reports/codex/TASK-00-15/20261207-round362/detail.md)。

模型侧 `prepare_next_revision`：
- 只把 revision +1，其余（packageId、未知 body、依赖四数组、物料/形态/面/素材字节）原值；
- `identity()` 不因 revision 改变；
- revision 必须是非负安全整数；`SAFE_INTEGER` 明确拒、不溢出不夹值；`bool` 不当整数；
- 输入不是合法包 → 拒。

窗口侧 `save_next_revision_dialog`：
- 按钮可见、已打开工程才启用；
- 取消确认 / 取消文件选择 / 同路径 / 写失败 → applied、path、dirty、草稿、基线全不变；
- 成功 → revision+1 且**内容含当前草稿**、原文件字节不变、切换后普通保存**不再增版**；
- 拒绝借"另存"覆盖当前源文件（同路径 + samefile 两种判定）。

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

TINY_PNG = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"


def _package(package_id: str = "shop", revision: int = 0) -> dict:
    package = md.empty_material_package(package_id, revision)
    package = md.add_card_material(package, "card_a").package
    package = md.add_form(package, "card_a", "front").package
    package = md.add_face(package, "card_a", "front", "default").package
    added = md.import_image(package, "art", TINY_PNG,
                            package_path="assets/art.png")
    assert added.ok, added.diagnostics
    return md.apply_card_field_changes(
        added.package, "card_a",
        [md.FieldChange("add", "cost", "integer", integer_text="3")]).package


class PrepareNextRevisionTests(unittest.TestCase):
    """模型：只增版本，保一切原值。"""

    def setUp(self) -> None:
        self.package = _package()

    def test_revision_is_incremented(self) -> None:
        result = md.prepare_next_revision(self.package)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["revision"], 1)

    def test_input_is_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        md.prepare_next_revision(self.package)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_everything_else_preserved(self) -> None:
        result = md.prepare_next_revision(self.package)
        new = result.package
        self.assertEqual(new["packageId"], self.package["packageId"])
        self.assertEqual(new["formatVersion"], self.package["formatVersion"])
        self.assertEqual(json.dumps(new["materials"], sort_keys=True),
                         json.dumps(self.package["materials"], sort_keys=True))
        self.assertEqual(json.dumps(new["assets"], sort_keys=True),
                         json.dumps(self.package["assets"], sort_keys=True))
        self.assertEqual(json.dumps(new["files"], sort_keys=True),
                         json.dumps(self.package["files"], sort_keys=True))
        self.assertEqual(json.dumps(new["dependencies"], sort_keys=True),
                         json.dumps(self.package["dependencies"], sort_keys=True))
        # 素材原字节
        self.assertEqual(md.image_bytes_of(new, "art"),
                         md.image_bytes_of(self.package, "art"))

    def test_identity_does_not_change(self) -> None:
        result = md.prepare_next_revision(self.package)
        self.assertEqual(md.identity_of(result.package),
                         md.identity_of(self.package),
                         "revision 不参与内容摘要")

    def test_safe_integer_rejected_without_overflow(self) -> None:
        at_limit = dict(self.package)
        at_limit["revision"] = md.SAFE_INTEGER
        result = md.prepare_next_revision(at_limit)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package, "不许产出夹值/溢出候选")
        self.assertIn("上限", str(result.diagnostics[0]))

    def test_negative_revision_rejected(self) -> None:
        broken = dict(self.package)
        broken["revision"] = -1
        self.assertFalse(md.prepare_next_revision(broken).ok)

    def test_bool_is_not_an_integer(self) -> None:
        broken = dict(self.package)
        broken["revision"] = True
        self.assertFalse(md.prepare_next_revision(broken).ok)

    def test_invalid_package_rejected(self) -> None:
        self.assertFalse(md.prepare_next_revision({"format": "wrong"}).ok)

    def test_unknown_body_preserved(self) -> None:
        package = _package()
        package["materials"][0]["body"]["customField"] = {"a": [1, 2, 3]}
        result = md.prepare_next_revision(package)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["materials"][0]["body"]["customField"],
                         {"a": [1, 2, 3]})

    def test_dependencies_preserved(self) -> None:
        package = _package()
        package["dependencies"]["methods"] = ["m1"]
        result = md.prepare_next_revision(package)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["dependencies"]["methods"], ["m1"])


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self._save = QFileDialog.getSaveFileName
        self._question = QMessageBox.question
        self.B = QMessageBox.StandardButton
        self.saves: list[str] = []
        self.answer = self.B.Ok
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        QMessageBox.question = staticmethod(lambda *a, **k: self.answer)
        self.directory = Path(tempfile.mkdtemp(prefix="nextrev_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        # **先关窗、再恢复**真实模态：closeEvent → confirm_leave_pending 会用
        # QMessageBox.question，提前恢复就会弹真实模态框把测试挂死（实测踩过）。
        for window in self.windows:
            try:
                # 关窗会走 closeEvent → confirm_leave_pending；非法草稿也会被拦，
                # 只清 _unsaved_changes 不够。这里显式允许离开，
                # 避免测试在 tearDown 里弹真实模态框挂死（实测踩过）。
                window._unsaved_changes = False
                window._discard_confirmed = True
                for name in ("_allow_close", "_force_close"):
                    if hasattr(window, name):
                        setattr(window, name, True)
                window.close()
            except Exception:
                pass
        QFileDialog.getSaveFileName = self._save
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self, package: dict | None = None):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        if package is not None:
            source = self.directory / "物料 工程.json"
            self.assertTrue(md.save_material_package(package, source).ok)
            self.assertTrue(window.open_project(source))
            self.application.processEvents()
        return window


class NextRevisionWindowTests(_QtCase):
    """窗口：按钮、取消、同路径、成功、写失败、不重复增版。"""

    def test_button_visible_and_enabled_only_with_project(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [button.text() for button in window.findChildren(QPushButton)]
        self.assertIn("另存下一版…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.next_revision_button.parent())
        self.assertFalse(window.next_revision_button.isEnabled(),
                         "没打开工程时不该可点")
        window.open_project(self._write_source(_package()))
        self.application.processEvents()
        window.sections.setCurrentIndex(2)
        self.application.processEvents()
        self.assertTrue(window.next_revision_button.isVisible())
        self.assertTrue(window.next_revision_button.isEnabled())

    def _write_source(self, package: dict) -> Path:
        source = self.directory / "源物料.json"
        self.assertTrue(md.save_material_package(package, source).ok)
        return source

    def test_cancel_confirmation_changes_nothing(self) -> None:
        window = self.open_window(_package())
        before = json.dumps(window.applied, sort_keys=True)
        path_before = window.path
        self.answer = self.B.Cancel
        self.assertFalse(window.save_next_revision_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertEqual(window.path, path_before)

    def test_cancel_file_choice_changes_nothing(self) -> None:
        window = self.open_window(_package())
        before = json.dumps(window.applied, sort_keys=True)
        self.saves.clear()
        self.assertFalse(window.save_next_revision_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_same_path_rejected_and_source_untouched(self) -> None:
        window = self.open_window(_package())
        source = Path(window.path)
        bytes_before = source.read_bytes()
        before = json.dumps(window.applied, sort_keys=True)
        self.saves.append(str(source))
        self.assertFalse(window.save_next_revision_dialog())
        self.assertIn("同一个文件", window.status_label.text())
        self.assertEqual(source.read_bytes(), bytes_before, "源文件不许被覆盖")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_success_switches_to_new_file_with_next_revision(self) -> None:
        window = self.open_window(_package())
        source = Path(window.path)
        source_bytes = source.read_bytes()
        target = self.directory / "物料 工程-r1.json"
        self.saves.append(str(target))
        self.assertTrue(window.save_next_revision_dialog(),
                        window.status_label.text())
        self.assertEqual(window.applied["revision"], 1)
        self.assertEqual(window.path, target)
        self.assertEqual(source.read_bytes(), source_bytes, "源文件字节不变")
        self.assertTrue(target.exists())
        on_disk = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["revision"], 1)
        self.assertEqual(on_disk["packageId"], "shop", "不改 packageId")

    def test_draft_is_included_in_new_revision(self) -> None:
        """成功另存要包含**当前草稿**（未先 apply 也要带上）。"""
        window = self.open_window(_package())
        edit = window.integer_edits.get("cost")
        self.assertIsNotNone(edit, "要有 cost 的整数字段输入框")
        edit.setText("777")
        target = self.directory / "带草稿-r1.json"
        self.saves.append(str(target))
        self.assertTrue(window.save_next_revision_dialog(),
                        window.status_label.text())
        on_disk = json.loads(target.read_text(encoding="utf-8"))
        attributes = on_disk["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes["cost"]["default"], 777,
                         "新版本必须包含当前控件的草稿值")

    def test_normal_save_does_not_bump_again(self) -> None:
        window = self.open_window(_package())
        target = self.directory / "r1.json"
        self.saves.append(str(target))
        self.assertTrue(window.save_next_revision_dialog())
        self.assertTrue(window.save_project(), window.status_label.text())
        on_disk = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["revision"], 1, "普通保存不许再增版")

    def test_write_failure_keeps_everything(self) -> None:
        window = self.open_window(_package())
        path_before = window.path
        before = json.dumps(window.applied, sort_keys=True)
        self.saves.append(str(self.directory / "无此目录" / "x.json"))
        self.assertFalse(window.save_next_revision_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertEqual(window.path, path_before)

    def test_invalid_input_keeps_everything(self) -> None:
        window = self.open_window(_package())
        edit = window.integer_edits.get("cost")
        edit.setText("not-a-number")
        before = json.dumps(window.applied, sort_keys=True)
        path_before = window.path
        self.saves.append(str(self.directory / "r1.json"))
        self.assertFalse(window.save_next_revision_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertEqual(window.path, path_before)
        self.assertEqual(edit.text(), "not-a-number", "未应用的输入要保留")


class ProductionToConsumptionTests(unittest.TestCase):
    """生产 → 消费：GUI 产出的新版可直接被规则窗更新接受。"""

    def test_gui_style_next_revision_is_accepted_by_rule_update(self) -> None:
        from native_author import rules_document as rd
        old = _package(revision=0)
        project = rd.new_rules_project()
        imported = rd.import_material_snapshot(
            project, json.dumps(old, ensure_ascii=False))
        self.assertTrue(imported.ok, imported.diagnostics)
        import_id = imported.project["materialImports"][0]["importId"]

        prepared = md.prepare_next_revision(old)
        self.assertTrue(prepared.ok, prepared.diagnostics)
        outcome = rd.update_material_snapshot(
            imported.project, import_id,
            json.dumps(prepared.package, ensure_ascii=False))
        self.assertEqual(outcome.status, "updated", outcome.diagnostics)
        snapshot = outcome.project["materialImports"][0]
        self.assertEqual(snapshot["revision"], 1)
        self.assertEqual(snapshot["importId"], import_id, "importId 稳定")
        self.assertEqual(json.dumps(outcome.project["document"], sort_keys=True),
                         json.dumps(imported.project["document"], sort_keys=True),
                         "document 原值不变")


if __name__ == "__main__":
    unittest.main()
