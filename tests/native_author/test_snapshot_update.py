"""N2b 快照显式更新回归（`EC-NEXT-N2B-SNAPSHOT-UPDATE / 2026-12-06-v1`）。

细则：[round360/detail.md](../../../reports/codex/TASK-00-15/20261206-round360/detail.md)。

模型侧：
- 按**完整 importId** 唯一命中；更高 revision → `updated`（**即使 digest 相同也算更新**）；
  同版同摘要 → `unchanged`；同版异摘要 / 回退 / 错 packageId / 旧槽有依赖 / 候选非空依赖 → 拒且保旧。
- 只替换选中槽：其他槽、顺序、`document` 原值、选中槽 `importId` 全部不变。
- 双槽时改第二槽，第一槽原值不变、顺序不变、选中仍是第二槽。

窗口侧：
- 「更新物料快照…」仅在有合法选中槽时启用；「试玩…」始终禁用。
- 确认才采用并标 dirty；取消（文件或确认）保 applied/path/dirty/选择/磁盘。
- `unchanged` 不新增 dirty、不弹假确认。
- 更新不自动保存；保存后重开得到新快照，`document` 原值不变。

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


def _package(revision: int = 0, package_id: str = "shop",
             extra_card: str | None = None) -> dict:
    package = md.empty_material_package(package_id)
    package["revision"] = revision
    package = md.add_card_material(package, "card_a").package
    if extra_card:
        package = md.add_card_material(package, extra_card).package
    return package


def _text(package: dict) -> str:
    return json.dumps(package, ensure_ascii=False)


class UpdateModelTests(unittest.TestCase):
    """模型：单个明确 importId 的原子更新。"""

    def setUp(self) -> None:
        base = rd.import_material_snapshot(rd.new_rules_project(), _text(_package(0)))
        self.assertTrue(base.ok, base.diagnostics)
        self.project = base.project
        self.import_id = self.project["materialImports"][0]["importId"]
        self.document = json.dumps(self.project["document"], sort_keys=True)

    def test_higher_revision_updates(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(1, extra_card="card_b")))
        self.assertEqual(outcome.status, "updated")
        self.assertTrue(outcome.ok)
        self.assertTrue(outcome.changed)
        snapshot = outcome.project["materialImports"][0]
        self.assertEqual(snapshot["revision"], 1)
        self.assertEqual(len(snapshot["materials"]), 2)

    def test_import_id_is_stable(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(1)))
        self.assertEqual(outcome.project["materialImports"][0]["importId"],
                         self.import_id, "更新必须沿用原 importId")

    def test_document_unchanged(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(1, extra_card="x")))
        self.assertEqual(json.dumps(outcome.project["document"], sort_keys=True),
                         self.document, "更新不改 document")

    def test_same_revision_same_digest_is_unchanged(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(0)))
        self.assertEqual(outcome.status, "unchanged")
        self.assertTrue(outcome.ok)
        self.assertFalse(outcome.changed)

    def test_same_revision_different_content_rejected(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(0, extra_card="zz")))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("同 revision", str(outcome.diagnostics[0]))

    def test_revision_rollback_rejected(self) -> None:
        higher = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(2)))
        self.assertEqual(higher.status, "updated")
        outcome = rd.update_material_snapshot(
            higher.project, self.import_id, _text(_package(1)))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("回退", str(outcome.diagnostics[0]))

    def test_higher_revision_same_digest_is_still_updated(self) -> None:
        """细则明确：更高 revision 即使 digest 相同也是真版本更新。"""
        first = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(1)))
        second = rd.update_material_snapshot(
            first.project, self.import_id, _text(_package(2)))
        self.assertEqual(second.status, "updated",
                         "不能把同 digest 的新 revision 误判成无操作")
        self.assertEqual(second.project["materialImports"][0]["revision"], 2)

    def test_wrong_package_id_rejected(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(3, "other")))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("packageId", str(outcome.diagnostics[0]))

    def test_unknown_import_id_rejected(self) -> None:
        outcome = rd.update_material_snapshot(
            self.project, "00000000-0000-4000-8000-000000000000",
            _text(_package(1)))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("没有按 importId 唯一定位", str(outcome.diagnostics[0]))

    def test_selected_slot_with_dependencies_rejected_but_readable(self) -> None:
        package = _package(0)
        package["dependencies"]["methods"] = ["legacy"]
        snapshot = rd.build_snapshot(package)
        project = rd.new_rules_project()
        project["materialImports"] = [snapshot]
        self.assertEqual(rd.validate_rules_project(project), [],
                         "含未解析依赖的历史工程仍要能读取")
        outcome = rd.update_material_snapshot(project, snapshot["importId"],
                                              _text(_package(1)))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("尚未解析的依赖", str(outcome.diagnostics[0]))

    def test_candidate_with_dependencies_rejected(self) -> None:
        package = _package(1)
        package["dependencies"]["events"] = ["e1"]
        outcome = rd.update_material_snapshot(self.project, self.import_id,
                                              _text(package))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("未接依赖", str(outcome.diagnostics[0]))

    def test_broken_candidate_rejected(self) -> None:
        outcome = rd.update_material_snapshot(self.project, self.import_id,
                                              "{not json")
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(json.dumps(outcome.project, sort_keys=True),
                         json.dumps(self.project, sort_keys=True))

    def test_rejection_keeps_original_project(self) -> None:
        before = json.dumps(self.project, sort_keys=True)
        rd.update_material_snapshot(self.project, self.import_id,
                                    _text(_package(0, extra_card="q")))
        self.assertEqual(json.dumps(self.project, sort_keys=True), before,
                         "被拒不修改传入的工程对象")

    def test_two_slots_only_selected_one_changes(self) -> None:
        second = rd.build_snapshot(_package(0, "slot2"))
        project = md._deep_copy(self.project)
        project["materialImports"].append(second)
        self.assertEqual(rd.validate_rules_project(project), [])
        first_before = json.dumps(project["materialImports"][0], sort_keys=True)
        outcome = rd.update_material_snapshot(
            project, second["importId"],
            _text(_package(1, "slot2", extra_card="card_z")))
        self.assertEqual(outcome.status, "updated")
        self.assertEqual(len(outcome.project["materialImports"]), 2)
        self.assertEqual(
            json.dumps(outcome.project["materialImports"][0], sort_keys=True),
            first_before, "另一个槽必须原值不变")
        self.assertEqual([one["packageId"] for one in
                          outcome.project["materialImports"]],
                         ["shop", "slot2"], "槽顺序不变")

    def test_diff_summary(self) -> None:
        higher = rd.update_material_snapshot(
            self.project, self.import_id, _text(_package(1, extra_card="card_b")))
        diff = rd._snapshot_diff(self.project["materialImports"][0],
                                 higher.project["materialImports"][0])
        self.assertEqual(diff["materialsAdded"], ["card_b"])
        self.assertEqual(diff["materialsRemoved"], [])
        self.assertEqual(diff["materialsChanged"], [])

    def test_import_still_rejects_higher_revision(self) -> None:
        """旧的“导入”入口对更高版本仍要拒（本单不改它的语义）。"""
        outcome = rd.import_material_snapshot(self.project, _text(_package(1)))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("较新版本", str(outcome.diagnostics[0]))


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self._open = QFileDialog.getOpenFileName
        self._save = QFileDialog.getSaveFileName
        self._question = QMessageBox.question
        self.opens: list[str] = []
        self.saves: list[str] = []
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.opens.pop(0) if self.opens else "", ""))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        self.directory = Path(tempfile.mkdtemp(prefix="snapupd_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        QFileDialog.getOpenFileName = self._open
        QFileDialog.getSaveFileName = self._save
        QMessageBox.question = self._question
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        shutil.rmtree(self.directory, ignore_errors=True)

    def make_window(self, path=None):
        from native_author.rules_window import RulesWindow
        window = RulesWindow(path)
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def material_file(self, package: dict, name: str) -> Path:
        path = self.directory / name
        path.write_text(_text(package), encoding="utf-8")
        return path

    def project_with_slot(self, revision: int = 0):
        window = self.make_window()
        window.new_project()
        window.import_material_text(_text(_package(revision)))
        self.application.processEvents()
        return window


class UpdateWindowTests(_QtCase):
    """窗口：按钮条件、确认、取消、unchanged、保存重开。"""

    def test_button_enabled_only_with_selected_slot(self) -> None:
        window = self.make_window()
        window.new_project()
        self.application.processEvents()
        self.assertFalse(window.update_snapshot_button.isEnabled(),
                         "没有槽时不许更新")
        self.assertFalse(window.playtest_button.isEnabled(), "试玩始终禁用")
        window.import_material_text(_text(_package(0)))
        self.application.processEvents()
        self.assertTrue(window.update_snapshot_button.isEnabled(),
                        "有合法槽时应启用")

    def test_playtest_always_disabled(self) -> None:
        window = self.project_with_slot()
        self.assertFalse(window.playtest_button.isEnabled())

    def test_confirm_updates_and_marks_dirty(self) -> None:
        window = self.project_with_slot()
        import_id = window.applied["materialImports"][0]["importId"]
        document = json.dumps(window.applied["document"], sort_keys=True)
        window._confirm_snapshot_update = lambda old, new, diff: True
        self.opens.append(str(self.material_file(_package(1, extra_card="card_b"),
                                                 "v1.json")))
        self.assertTrue(window.update_material_dialog())
        snapshot = window.applied["materialImports"][0]
        self.assertEqual(snapshot["revision"], 1)
        self.assertEqual(snapshot["importId"], import_id, "importId 要稳定")
        self.assertEqual(json.dumps(window.applied["document"], sort_keys=True),
                         document, "document 原值不变")
        self.assertTrue(window._unsaved_changes, "更新后要标未保存")

    def test_cancel_confirmation_keeps_everything(self) -> None:
        window = self.project_with_slot()
        window._confirm_snapshot_update = lambda old, new, diff: False
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.append(str(self.material_file(_package(1), "v1.json")))
        self.assertFalse(window.update_material_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("已取消", window.status_label.text())

    def test_cancel_file_choice_keeps_everything(self) -> None:
        window = self.project_with_slot()
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.clear()
        self.assertFalse(window.update_material_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_unchanged_does_not_dirty_or_prompt(self) -> None:
        window = self.project_with_slot()
        window._unsaved_changes = False
        prompts: list = []
        window._confirm_snapshot_update = lambda old, new, diff: (
            prompts.append(1) or True)
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.append(str(self.material_file(_package(0), "same.json")))
        self.assertTrue(window.update_material_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertFalse(window._unsaved_changes, "unchanged 不许标脏")
        self.assertEqual(prompts, [], "unchanged 不许弹假确认")
        self.assertIn("没有改动", window.status_label.text())

    def test_changed_content_explains_next_revision(self):
        window = self.project_with_slot()
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.append(str(self.material_file(_package(0, extra_card="new"), "changed.json")))
        self.assertFalse(window.update_material_dialog())
        self.assertIn("另存下一版", window.status_label.text())
        self.assertIn("更新物料快照", window.status_label.text())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_rejected_candidate_keeps_project(self) -> None:
        window = self.project_with_slot()
        before = json.dumps(window.applied, sort_keys=True)
        bad = self.directory / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        self.opens.append(str(bad))
        self.assertFalse(window.update_material_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_wrong_package_id_keeps_project(self) -> None:
        window = self.project_with_slot()
        before = json.dumps(window.applied, sort_keys=True)
        self.opens.append(str(self.material_file(_package(4, "other"), "w.json")))
        self.assertFalse(window.update_material_dialog())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_update_does_not_auto_save(self) -> None:
        window = self.project_with_slot()
        target = self.directory / "已保存.json"
        self.assertTrue(window._save_to(target))
        disk_before = target.read_bytes()
        window._confirm_snapshot_update = lambda old, new, diff: True
        self.opens.append(str(self.material_file(_package(1), "v1.json")))
        self.assertTrue(window.update_material_dialog())
        self.assertEqual(target.read_bytes(), disk_before,
                         "更新不许自动保存")

    def test_save_then_reopen_gets_new_snapshot(self) -> None:
        window = self.project_with_slot()
        window._confirm_snapshot_update = lambda old, new, diff: True
        self.opens.append(str(self.material_file(
            _package(5, extra_card="card_final"), "v5.json")))
        self.assertTrue(window.update_material_dialog())
        target = self.directory / "规则 工程.json"
        self.assertTrue(window._save_to(target))
        fresh = self.make_window()
        self.assertTrue(fresh.open_project(target))
        snapshot = fresh.applied["materialImports"][0]
        self.assertEqual(snapshot["revision"], 5)
        self.assertEqual(len(snapshot["materials"]), 2)
        self.assertEqual(fresh.applied["document"]["packageId"], "pkg-demo",
                         "document 原值要跨进程保持")

    def test_selection_restored_by_import_id(self) -> None:
        """双槽：更新第二槽后选中仍是第二槽，不回第 0 槽。"""
        window = self.make_window()
        window.new_project()
        window.import_material_text(_text(_package(0, "slot1")))
        second = rd.build_snapshot(_package(0, "slot2"))
        window.applied["materialImports"].append(second)
        window._refresh_all()
        self.application.processEvents()
        window.slot_list.setCurrentRow(1)
        self.application.processEvents()
        window._confirm_snapshot_update = lambda old, new, diff: True
        self.opens.append(str(self.material_file(_package(1, "slot2"), "s2.json")))
        self.assertTrue(window.update_material_dialog())
        self.assertEqual(window.slot_list.currentRow(), 1, "要回到原槽，不是第 0 槽")
        self.assertEqual(window.applied["materialImports"][0]["packageId"], "slot1")
        self.assertEqual(window.applied["materialImports"][1]["revision"], 1)

    def test_free_body_survives_update(self) -> None:
        """自由 body 数据在更新后保存不丢。"""
        window = self.make_window()
        window.new_project()
        free = _package(0)
        snapshot = rd.build_snapshot(free)
        snapshot["materials"][0]["body"]["cardAttributes"] = {"label": "Ace",
                                                             "points": 3}
        probe = {"format": "cardgame-material-package", "formatVersion": "1.0.0",
                 "packageId": snapshot["packageId"],
                 "revision": snapshot["revision"],
                 "materials": snapshot["materials"],
                 "assets": snapshot["assets"], "files": snapshot["files"],
                 "dependencies": snapshot["dependencies"]}
        snapshot["contentDigest"] = md.identity_of(probe)
        window.applied["materialImports"] = [snapshot]
        window._refresh_all()
        window._mark_unsaved()
        self.application.processEvents()
        target = self.directory / "自由 body.json"
        self.assertTrue(window._save_to(target))
        fresh = self.make_window(target)
        self.assertIsNotNone(fresh.applied)
        attributes = fresh.applied["materialImports"][0]["materials"][0]["body"][
            "cardAttributes"]
        self.assertEqual(attributes, {"label": "Ace", "points": 3},
                         "自由 body 不能被重建丢掉")


if __name__ == "__main__":
    unittest.main()
