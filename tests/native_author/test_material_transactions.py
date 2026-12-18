"""N2a v3 回归：文件事务（同文件重开 / 保存取消 / 导出取消）。

B 独立实证的场景（`b-same-file.json`）与 C 的复现（`43→47 → 内存退回 43`）：
已打开同一文件 → 改值未应用 → 选"保存并继续打开" → **磁盘是新值但内存回退到旧值且 clean**
→ 下一次普通保存把磁盘上的新值覆盖掉。

这个文件用**真实窗口方法**逐条锁住修复后的行为，不做注入。
运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402


def _package_with_cost(value: int) -> dict:
    package = md.empty_material_package("txn-pack")
    added = md.add_card_material(package, "card")
    assert added.ok, added.diagnostics
    package = added.package
    field = md.add_integer_field(package, "card", "cost", str(value))
    assert field.ok, field.diagnostics
    return field.package


class WindowFixture(unittest.TestCase):
    """创建真实窗口并把模态对话框脚本化（其余全走真实实现）。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        from native_author.material_window import MaterialWindow

        self.answers: dict = {"save": [], "open": [], "text": [], "question": []}
        self._original = {
            "input": QInputDialog.getText,
            "save": QFileDialog.getSaveFileName,
            "open": QFileDialog.getOpenFileName,
            "question": QMessageBox.question,
        }
        QInputDialog.getText = staticmethod(
            lambda *a, **k: self.answers["text"].pop(0) if self.answers["text"] else ("", False))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.answers["save"].pop(0) if self.answers["save"] else "", ""))
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.answers["open"].pop(0) if self.answers["open"] else "", ""))
        QMessageBox.question = staticmethod(
            lambda *a, **k: self.answers["question"].pop(0) if self.answers["question"] else 0)
        self.window = MaterialWindow()
        self.directory = Path(tempfile.mkdtemp(prefix="n2a_txn_"))

    def tearDown(self) -> None:
        import shutil
        from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
        self.window.close()
        # 清掉本用例的临时目录（否则每跑一次就在仓库根留下 n2a_txn_* 残留）
        shutil.rmtree(getattr(self, "directory", None), ignore_errors=True)
        QInputDialog.getText = self._original["input"]
        QFileDialog.getSaveFileName = self._original["save"]
        QFileDialog.getOpenFileName = self._original["open"]
        QMessageBox.question = self._original["question"]

    # ── 工具 ──────────────────────────────────────────────────────────────
    def _open_saved(self, package: dict, name: str = "工程.json") -> Path:
        target = self.directory / name
        self.assertTrue(md.save_material_package(package, target).ok)
        self.assertTrue(self.window.open_project(target), self.window.status_label.text())
        return target

    def _cost_on_disk(self, target: Path) -> int | None:
        reread = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(reread.ok)
        material = md.find_material(reread.package, "card") or {}
        return (material.get("body", {}).get("cardAttributes", {})
                .get("cost", {}).get("default"))

    def _cost_in_memory(self) -> int | None:
        material = md.find_material(self.window.applied, "card") or {}
        return (material.get("body", {}).get("cardAttributes", {})
                .get("cost", {}).get("default"))


class SameFileReopenTests(WindowFixture):
    """B/C 实证的覆盘场景。"""

    def test_save_then_reopen_same_file_keeps_new_value(self) -> None:
        """3 → 7 → 保存并继续打开同一文件：**磁盘与内存都必须是 7**。"""
        target = self._open_saved(_package_with_cost(3))
        self.assertEqual(self._cost_on_disk(target), 3)

        # 作者把 3 改成 7（未应用）
        self.window.integer_edits["cost"].setText("7")
        self.assertTrue(self.window.pending_state()["any"])

        # 选"是" = 应用并保存后继续；打开的目标就是同一个文件
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.Yes)
        self.answers["open"].append(str(target))
        reopened = self.window.open_project_dialog()

        self.assertIsNotNone(reopened)
        self.assertEqual(self._cost_on_disk(target), 7, "磁盘应当是 7")
        self.assertEqual(self._cost_in_memory(), 7,
                         "内存必须同步成 7（旧实现会退回 3）")
        self.assertFalse(self.window._unsaved_changes,
                         "重读成功后应为干净状态")

    def test_next_plain_save_does_not_shrink_disk(self) -> None:
        """覆盘的后果验证：重开后再普通保存，**不能**把磁盘从 7 改回 3。"""
        target = self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("7")
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.Yes)
        self.answers["open"].append(str(target))
        self.window.open_project_dialog()

        # 此时再点一次保存（没有新输入）
        self.assertTrue(self.window.save_project(), self.window.status_label.text())
        self.assertEqual(self._cost_on_disk(target), 7, "普通保存不得把磁盘改回旧值")
        self.assertEqual(self._cost_in_memory(), 7)

    def test_reopen_without_saving_uses_disk_content(self) -> None:
        """选"否"（放弃未应用输入）后打开同一文件：内存取自磁盘原值。"""
        target = self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("9")
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.No)
        self.answers["open"].append(str(target))
        self.window.open_project_dialog()
        self.assertEqual(self._cost_on_disk(target), 3, "放弃不应写盘")
        self.assertEqual(self._cost_in_memory(), 3)

    def test_cancel_reopen_changes_nothing(self) -> None:
        """选"取消"：不切换、不保存，输入保留。"""
        target = self._open_saved(_package_with_cost(3))
        other = self.directory / "另一个.json"
        self.assertTrue(md.save_material_package(_package_with_cost(11), other).ok)
        self.window.integer_edits["cost"].setText("5")
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.Cancel)
        opened = self.window.open_project(other)
        self.assertFalse(opened)
        self.assertEqual(self._cost_on_disk(target), 3)
        self.assertEqual(self._cost_on_disk(other), 11)
        self.assertEqual(self.window.integer_edits["cost"].text(), "5", "输入必须保留")

    def test_relative_and_absolute_paths_are_same_file(self) -> None:
        """相对路径与绝对路径指向同一文件时也要按同一文件处理。"""
        target = self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("8")
        relative = os.path.relpath(target, Path.cwd())
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.Yes)
        self.answers["open"].append(relative)
        self.window.open_project_dialog()
        self.assertEqual(self._cost_on_disk(target), 8)
        self.assertEqual(self._cost_in_memory(), 8,
                         "相对/绝对指向同一文件时内存也必须同步")

    def test_first_save_to_the_file_being_opened(self) -> None:
        """首次保存的目标就是随后要打开的文件：也算同一文件，必须重读。"""
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        try:
            window.new_project.__self__  # noqa: B018 - 只是确认绑定正常
        except Exception:
            pass
        self.answers["text"].extend([("first-pack", True)])
        self.window.new_project()
        self.answers["text"].extend([("card", True)])
        self.window.add_template_dialog()
        self.answers["text"].extend([("cost", True), ("3", True)])
        self.window.add_integer_field_dialog()
        self.window.integer_edits["cost"].setText("6")
        target = self.directory / "首次.json"
        from PySide6.QtWidgets import QMessageBox
        self.answers["question"].append(QMessageBox.StandardButton.Yes)
        self.answers["save"].append(str(target))     # 保存时选的路径
        self.answers["open"].append(str(target))     # 随后打开的就是它
        self.window.open_project_dialog()
        self.assertEqual(self._cost_on_disk(target), 6)
        self.assertEqual(self._cost_in_memory(), 6, "首次保存到同一文件也必须重读")


class SaveCancelTests(WindowFixture):
    """保存取消/失败不得改变内存应用基线。"""

    def test_cancel_save_keeps_applied_baseline(self) -> None:
        """首次保存（还没有 path）时取消文件框：不得留下隐式应用。

        注意：工程已有 path 时保存**不弹框**、直接写盘（正确行为），
        所以取消只可能发生在"首次保存"。
        """
        self.answers["text"].extend([("cancel-pack", True), ("card", True),
                                     ("cost", True), ("3", True)])
        self.window.new_project()
        self.window.add_template_dialog()
        self.window.add_integer_field_dialog()
        self.assertIsNone(self.window.path, "新工程还没有 path")
        self.window.integer_edits["cost"].setText("7")
        self.answers["save"].append("")              # 文件框取消
        saved = self.window.save_project()
        self.assertFalse(saved)
        self.assertIsNone(self.window.path, "取消后不得提交 path")
        self.assertEqual(self._cost_in_memory(), 3,
                         "取消保存不得改动已应用基线（旧实现会留下隐式应用）")
        self.assertEqual(self.window.integer_edits["cost"].text(), "7", "输入必须保留")
        self.assertTrue(self.window.pending_state()["any"], "取消后仍应有待保存内容")

    def test_validation_failure_keeps_baseline(self) -> None:
        target = self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("true")
        saved = self.window.save_project()
        self.assertFalse(saved)
        self.assertEqual(self._cost_in_memory(), 3, "校验失败不得改动已应用基线")
        self.assertEqual(self._cost_on_disk(target), 3)
        self.assertEqual(self.window.integer_edits["cost"].text(), "true", "非法输入必须保留")

    def test_export_cancel_keeps_baseline(self) -> None:
        self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("7")
        self.answers["save"].append("")              # 导出时取消
        exported = self.window.export_package_dialog()
        self.assertIsNone(exported)
        self.assertEqual(self._cost_in_memory(), 3, "取消导出不得改动已应用基线")
        self.assertEqual(self.window.integer_edits["cost"].text(), "7")

    def test_export_success_keeps_unsaved_mark(self) -> None:
        """导出成功后，工程文件仍未保存 → 不能清掉未保存标记。"""
        self._open_saved(_package_with_cost(3))
        self.window.integer_edits["cost"].setText("7")
        export_target = self.directory / "导出包.json"
        self.answers["save"].append(str(export_target))
        exported = self.window.export_package_dialog()
        self.assertEqual(exported, str(export_target))
        self.assertTrue(export_target.exists())
        self.assertTrue(self.window._unsaved_changes,
                        "导出成功不等于工程已保存，未保存标记必须保留")

    def test_prepare_candidate_has_no_side_effects(self) -> None:
        self._open_saved(_package_with_cost(3))
        before_applied = json.dumps(self.window.applied, sort_keys=True)
        before_path = self.window.path
        before_dirty = self.window._unsaved_changes
        self.window.integer_edits["cost"].setText("42")
        prepared = self.window.prepare_current_candidate()
        self.assertTrue(prepared.ok, prepared.diagnostics)
        self.assertEqual((md.find_material(prepared.package, "card") or {})["body"]
                         ["cardAttributes"]["cost"]["default"], 42)
        self.assertEqual(json.dumps(self.window.applied, sort_keys=True), before_applied,
                         "准备候选不得改动已应用模型")
        self.assertEqual(self.window.path, before_path)
        self.assertEqual(self.window._unsaved_changes, before_dirty)
        self.assertEqual(self.window.integer_edits["cost"].text(), "42")


class PlaceholderZoneTests(WindowFixture):
    """QA-N2A-PLACEHOLDER01：按功能分区检查预留入口和已交付按钮。"""

    def _zone_of(self, button) -> str:
        from PySide6.QtWidgets import QGroupBox
        parent = button.parent()
        while parent is not None and not isinstance(parent, QGroupBox):
            parent = parent.parent()
        return parent.title() if isinstance(parent, QGroupBox) else ""

    #: C508：属性区**常驻**的待实现形态。
    #: 布尔与枚举已由真实入口「编辑所选卡字段…」承担（`typedFieldButton`），
    #: 引用与引用集合由「选择关联对象…」承担（`referenceEditorButton`），
    #: 所以四类旧占位全部移除，只剩派生来源与通用重置时点两项。
    ATTRIBUTE_PLACEHOLDER_NAMES = ("自动计算属性", "重置时机")
    #: C496：引用单值与引用集合由**同一个**真实入口承担
    REFERENCE_EDITOR_NAME = "referenceEditorButton"
    #: C508：整数/布尔/枚举由**同一个**真实入口承担
    TYPED_FIELD_EDITOR_NAME = "typedFieldButton"

    def _typed_field_editor(self):
        """C508：按 `objectName` 找真实的「编辑所选卡字段…」入口。"""
        from PySide6.QtWidgets import QPushButton

        found = [one for one in self.window.findChildren(QPushButton)
                 if one.objectName() == self.TYPED_FIELD_EDITOR_NAME]
        self.assertEqual(len(found), 1,
                         f"应有且只有一个 {self.TYPED_FIELD_EDITOR_NAME}，"
                         f"实际 {len(found)}")
        return found[0]

    def _reference_editor(self):
        """C496：按 `objectName` 找真实的「选择关联对象…」入口（不按按钮文字猜）。"""
        from PySide6.QtWidgets import QPushButton

        found = [one for one in self.window.findChildren(QPushButton)
                 if one.objectName() == self.REFERENCE_EDITOR_NAME]
        self.assertEqual(len(found), 1,
                         f"应有且只有一个 {self.REFERENCE_EDITOR_NAME}，"
                         f"实际 {len(found)}")
        return found[0]

    def test_attribute_items_live_in_attribute_zone(self) -> None:
        """C508：属性区按**具名集合**校验常驻占位，并核**两个**真实入口。

        旧断言固定要求 6 个占位；引用单值/集合接通后移除两个，剩 4 个；
        C508 布尔与枚举接通后**再移除两个**，实际常驻 2 个（派生、重置）。

        C510：入口功能已接通，但**说明**还停在「其余待实现」，
        作者找不到能用的入口。这里再核可见标题与布尔/枚举的指引。
        """
        buttons = self.window.attribute_pending_buttons
        names = [one.text() for one in buttons]
        self.assertCountEqual(names, self.ATTRIBUTE_PLACEHOLDER_NAMES)
        for wanted in self.ATTRIBUTE_PLACEHOLDER_NAMES:
            self.assertTrue(any(one.startswith(wanted) for one in names),
                            f"{wanted} 的禁用占位不该消失，实际 {names}")

        # --- C510：可见组标题不能再说「其余待实现」 ---
        title = self.window.integer_group.title()
        self.assertIn("属性", title, f"分组标题要保留「属性」字样，实际 {title!r}")
        self.assertNotIn("待实现", title,
                         f"布尔/枚举/引用都已接通，标题不该还说待实现：{title!r}")
        self.assertNotIn("整数字段可编辑", title,
                         f"标题只写整数会误导，实际 {title!r}")

        # 真实引用入口：在属性区、可用，且**同时**承担单值与集合
        editor = self._reference_editor()
        zone = self._zone_of(editor)
        self.assertIn("属性", zone, f"引用入口应在属性区，实际在 {zone!r}")
        self.assertTrue(editor.isEnabled(), "已接通的引用入口必须可用")
        self.assertNotIn(editor, buttons,
                         "真实入口不能同时算作禁用占位")

        # C508：整数/布尔/枚举的真实入口也要在属性区、可用、不算占位
        typed = self._typed_field_editor()
        typed_zone = self._zone_of(typed)
        self.assertIn("属性", typed_zone,
                      f"字段入口应在属性区，实际在 {typed_zone!r}")
        self.assertTrue(typed.isEnabled(), "已接通的字段入口必须可用")
        self.assertNotIn(typed, buttons,
                         "真实字段入口不能同时算作禁用占位")

        # --- C510：按钮提示要写明整数、布尔和枚举都能在这里编 ---
        tooltip = typed.toolTip()
        self.assertTrue(tooltip, "字段入口不能没有提示（作者靠它找入口）")
        for wanted in ("整数", "布尔", "枚举"):
            self.assertIn(wanted, tooltip,
                          f"提示里要写明{wanted}字段，实际 {tooltip!r}")
        self.assertEqual(typed.text(), "编辑属性表…",
                         "按钮应直接说明会打开表格")

        # 四类旧占位**都不得**再出现（各自已有真实入口承担）
        for gone in ("引用字段", "集合字段", "布尔字段", "枚举字段"):
            self.assertFalse(
                any(one.startswith(gone) for one in names),
                f"真实入口已在，{gone} 的旧占位不该还在（实际 {names}）")

    def test_face_items_live_in_face_zone(self) -> None:
        """三个牌面维护操作均已接入，在原来分区保持可达。"""
        buttons = self.window.face_management_buttons
        self.assertEqual(len(buttons), 3)
        self.assertEqual({b.text().rstrip("…") for b in buttons},
                         {"更改牌面标识", "删除形态", "重建牌面"})
        self.assertTrue(all(b.isEnabled() for b in buttons))
        self.assertFalse(self.window.face_pending_buttons)
        zones = {self._zone_of(one) for one in buttons}
        self.assertEqual(len(zones), 1)
        self.assertIn("牌面", zones.pop())

        # 布局入口：在牌面区、**可用**、且**不在**待实现列表里
        layout_button = self.window.layout_position_button
        self.assertEqual(layout_button.objectName(), "materialLayoutEntry")
        self.assertIn("牌面", self._zone_of(layout_button),
                      "布局入口应在牌面区")
        self.assertTrue(layout_button.isEnabled(),
                        "布局入口已实装，必须可用")
        self.assertNotIn(layout_button, self.window.face_pending_buttons,
                         "已实装的布局入口不该再被当作待实现占位")

    def test_capability_item_lives_in_capability_zone(self) -> None:
        button = self.window.bind_capability_button
        zone = self._zone_of(button)
        self.assertIn("能力", zone, f"能力绑定应在能力区，实际在 {zone!r}")
        self.assertNotIn("属性", zone)

    def test_three_zones_are_distinct(self) -> None:
        """三个区必须是**不同**的 QGroupBox（这是 v4 的核心要求）。"""
        zones = {
            self._zone_of(self.window.attribute_pending_buttons[0]),
            self._zone_of(self.window.face_management_buttons[0]),
            self._zone_of(self.window.bind_capability_button),
        }
        self.assertEqual(len(zones), 3, f"三区应互不相同，实际 {zones}")

    def test_all_pending_buttons_disabled(self) -> None:
        """C508：合计**从三组具名预期推导**，并检查唯一性。

        当前形态：物料与属性 4 + 牌面 3 + 能力 1 = **8**。
        整数/布尔/枚举由 `typedFieldButton` 承担，引用单值与集合由
        `referenceEditorButton` 承担，四类旧占位都已移除，
        所以旧形态的 6+3+1=10、C496 的 4+3+1=8 都不再适用。
        三处共用同一份判定，不各写一套。
        """
        attribute = self.window.attribute_pending_buttons
        face = self.window.face_pending_buttons
        capability = self.window.capability_pending_buttons

        expected = (len(self.ATTRIBUTE_PLACEHOLDER_NAMES), 0, 1)
        actual = (len(attribute), len(face), len(capability))
        self.assertEqual(
            actual, expected,
            f"各区待实现入口应为 {expected}（属性/牌面/能力），实际 {actual}")

        pending = attribute + face + capability
        self.assertEqual(len(pending), sum(expected),
                         f"合计应为 {sum(expected)}，实际 {len(pending)}")
        # 唯一性：不能同一个按钮被算进两个区
        self.assertEqual(len({id(one) for one in pending}), len(pending),
                         "待实现入口在三组里有重复计数")

        # 三处共用同一套逐项判定：区域、禁用、说明
        self.assertTrue(all(not one.isEnabled() for one in pending),
                        "待实现入口必须全部禁用")
        self.assertTrue(all(one.toolTip() for one in pending),
                        "每项都要有就地说明")
        for one in pending:
            self.assertTrue(self._zone_of(one),
                            f"{one.text()} 应属于一个具名分区")

        # 已实装的入口不能混进待实现清单
        self.assertNotIn(self.window.layout_position_button, pending,
                         "已实装的布局入口不能混进待实现清单")
        self.assertNotIn(self._reference_editor(), pending,
                         "已接通的引用入口不能混进待实现清单")

    def test_reference_entries_are_either_real_or_placeholder(self) -> None:
        """C495：属性区的**引用**与**集合**入口按「二选一」检查。

        这两个入口会被逐片接通。检查口径是「可用真实入口 **或** 禁用占位」：
        不能两者同时存在（会让作者看到重复入口），也不能都不在（入口消失）。

        C496：真实入口是**同一个** `referenceEditorButton`（文字「选择关联对象…」），
        同时承担引用单值与引用集合。旧写法按「引用字段」「集合字段」前缀找按钮，
        漏掉了这个入口，实际报 0 个。这里改为按 `objectName` 查。
        """
        from PySide6.QtWidgets import QPushButton

        names = [one.text() for one in self.window.attribute_pending_buttons]
        old_forms = ("引用字段", "集合字段")
        placeholders = {label: [one for one
                                in self.window.attribute_pending_buttons
                                if one.text().startswith(label)]
                        for label in old_forms}

        editors = [one for one in self.window.findChildren(QPushButton)
                   if one.objectName() == self.REFERENCE_EDITOR_NAME]
        self.assertLessEqual(len(editors), 1,
                             f"{self.REFERENCE_EDITOR_NAME} 不该重复")
        real = editors[0] if editors else None

        if real is not None:
            # 形态一：真实入口在场 —— 它要在属性区、可用，**两个旧占位都不得出现**
            self.assertIn("属性", self._zone_of(real),
                          "引用入口应在属性区")
            self.assertTrue(real.isEnabled(), "已接通的引用入口必须可用")
            for label in old_forms:
                self.assertEqual(
                    placeholders[label], [],
                    f"真实入口已在，{label} 的旧占位不该还在（实际 {names}）")
        else:
            # 形态二：还没接通 —— 旧形态**各**要有一个带说明的禁用占位
            for label in old_forms:
                self.assertEqual(
                    len(placeholders[label]), 1,
                    f"未接入时 {label} 应有一个禁用占位（实际 {names}）")
                self.assertFalse(placeholders[label][0].isEnabled(),
                                 f"{label} 的占位必须是禁用状态")
                self.assertTrue(placeholders[label][0].toolTip(),
                                f"{label} 的占位要有就地说明")
            # 两种形态都不满足时不能因按钮不见而静默通过
            self.fail("既没有真实引用入口、也没有成对的禁用占位")

    def test_enabled_actions_still_available(self) -> None:
        """已接通的动作不能被分区改动弄坏。"""
        self.assertTrue(self.window.add_integer_field_button.isEnabled())
        self.assertTrue(self.window.add_form_button.isEnabled())
        self.assertTrue(self.window.add_face_button.isEnabled())
        self.assertTrue(self.window.import_image_button.isEnabled())

    def test_pending_clicks_change_nothing(self) -> None:
        """点禁用项不得改模型/草稿/状态（Qt 对 disabled 按钮不派发点击）。"""
        before = json.dumps(self.window.applied, sort_keys=True) if self.window.applied else None
        before_status = self.window.status_label.text()
        for button in (self.window.attribute_pending_buttons
                       + self.window.face_pending_buttons
                       + self.window.capability_pending_buttons):
            button.click()
        after = json.dumps(self.window.applied, sort_keys=True) if self.window.applied else None
        self.assertEqual(before, after)
        self.assertEqual(self.window.status_label.text(), before_status)

    # ---- C508：真实入口承担布尔/枚举，占位只剩派生与重置 ----------

    def test_typed_field_entry_offers_bool_and_enum(self) -> None:
        """实点「编辑所选卡字段…」：能看到布尔与枚举的入口，取消不改包。

        C508：布尔、枚举已由 `typedFieldButton` 承担，所以属性区不再留
        它们的禁用占位；这里核对**真实入口**确实提供这两类编辑。
        模态表用替身 `exec` 驱动（只读查看后返回取消），其余走真实实现。
        """
        from unittest import mock

        from native_author.card_table_dialog import CardTableDialog

        # 先真的打开一份工程并选中一张卡，否则入口会因为"没有当前卡"直接返回
        example = (Path(__file__).resolve().parents[2]
                   / "packages/contracts/schema/native-author/1.1.0"
                   / "examples" / "material.json")
        self._open_saved(json.loads(example.read_text(encoding="utf-8")))
        if self.window.current_material_id is None:
            self.window.current_material_id = "lighthouse_card"

        typed = self._typed_field_editor()
        before = (json.dumps(self.window.applied, sort_keys=True)
                  if self.window.applied else None)
        seen: dict = {}

        def fake_exec(dialog):
            seen["bool_entry"] = dialog.typed_field_button
            seen["enum_entry"] = dialog.add_enum_field_button
            seen["draft"] = dialog.has_draft()
            return 0                      # 取消

        with mock.patch.object(CardTableDialog, "exec", fake_exec):
            typed.click()

        self.assertTrue(seen, "字段入口应真的打开了制牌表")
        self.assertTrue(seen["bool_entry"].isEnabled(),
                        "制牌表应能编辑布尔字段")
        self.assertTrue(seen["enum_entry"].isEnabled(),
                        "制牌表应能编辑枚举字段")
        self.assertIn("bool", seen["bool_entry"].toolTip().lower(),
                      "布尔入口要自述其类型")
        self.assertIn("单选", seen["enum_entry"].text(),
                      "枚举入口要自述其类型")
        self.assertFalse(seen["draft"], "刚打开不该有草稿")
        after = (json.dumps(self.window.applied, sort_keys=True)
                 if self.window.applied else None)
        self.assertEqual(before, after, "取消不得改动物料包")

    def test_derived_and_reset_placeholders_explained(self) -> None:
        """保留的两个占位要有**具体**说明，不是笼统「没有可用功能」。"""
        by_name = {one.text(): one for one in
                   self.window.attribute_pending_buttons}
        derived = by_name.get("自动计算属性")
        reset = by_name.get("重置时机")
        self.assertIsNotNone(derived, f"派生占位应保留，实际 {list(by_name)}")
        self.assertIsNotNone(reset, f"重置占位应保留，实际 {list(by_name)}")
        self.assertFalse(derived.isEnabled())
        self.assertFalse(reset.isEnabled())
        self.assertIn("表达式", derived.toolTip(), "派生占位要说明待接表达式编辑")
        self.assertIn("未开放", reset.toolTip(), "重置占位要说明通用时点未开放")
        # 重置占位还要指出单值卡引用的真实配置路径
        self.assertIn("选择关联对象", reset.toolTip(),
                      "重置占位应指出经「选择关联对象…」配置已有调用的绑定")


if __name__ == "__main__":
    unittest.main()
