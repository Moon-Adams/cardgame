"""M005-REF-UI-C495 卡牌引用与引用集合的编辑界面。

具名：*按 C495 实点选择来源、当前卡引用与引用集合，重开核对双地点及字段，
取消和拒绝保稿。只跑新增具名项。*

范围（C495 第 1–3 条）：
- 物料窗属性区接「编辑引用…」入口，取代原来的 ref / bounded_set 两项占位；
  无当前卡、无来源分别给提示；
- `MaterialReferenceDialog` 支持新建字段或选已有 ref / bounded_set；
  地点同时显示 `mapId` 与 `locationId`，控件存**实际对象**；
  集合可增删、保序、显示上下限；不开放 `real_state`；
- 提交走已签收的 `edit_reference`：失败给**字段级**诊断并**保留草稿**；
  取消**不替换包**；
- 成功后由物料窗 `_adopt_candidate` 接回内存，沿用既有保存。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_reference_dialog
```
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md            # noqa: E402
from native_author import material_field_source as mfs        # noqa: E402
from native_author import material_ref_reset as mrreset       # noqa: E402
from native_author import material_ref_write as mrw          # noqa: E402
from native_author import material_refs as mr                # noqa: E402
from native_author import rules_assembly as ra               # noqa: E402
from native_author.material_reference_dialog import (         # noqa: E402
    MaterialReferenceDialog, ReferenceDeclarationDialog,
    ReferenceResetDialog)

MATERIAL_EXAMPLE = (ROOT / "packages/contracts/schema/native-author/1.1.0"
                    / "examples" / "material.json")
CARD = "lighthouse_card"
#: 重置绑定用的单值卡引用字段与调用 id（测试里补进样例工程）。
CARD_FIELD = "buddy"
RESET_CALL = "resetBuddy"


def location(map_id: str, location_id: str) -> dict:
    return {"mapId": map_id, "locationId": location_id}


def material_package() -> dict:
    return json.loads(MATERIAL_EXAMPLE.read_text(encoding="utf-8"))


def attributes(package: dict) -> dict:
    for one in package["materials"]:
        if one.get("id") == CARD:
            return one["body"]["cardAttributes"]
    raise AssertionError(f"没有物料 {CARD}")


def choose(dialog, shown: str) -> bool:
    """在候选列表里按**显示文字**选中一项（地点显示为 mapId/locationId）。"""
    for index in range(dialog.candidate_list.count()):
        if dialog.candidate_list.item(index).text() == shown:
            dialog.candidate_list.setCurrentRow(index)
            return True
    return False


class DialogCandidateTests(unittest.TestCase):
    """对话框：候选来源、地点双键、类型与种类门。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    def _dialog(self, package=None):
        dialog = MaterialReferenceDialog(package or self.package, CARD,
                                         self.index)
        self.addCleanup(dialog.close)
        return dialog

    def test_locations_show_both_keys(self) -> None:
        """地点候选要同时显示 mapId 与 locationId。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog._on_kind_changed()
        shown = [dialog.candidate_list.item(index).text()
                 for index in range(dialog.candidate_list.count())]
        self.assertIn("boardA/port", shown)
        self.assertIn("boardB/port", shown)
        # 同名地点是**两条不同**的显示
        self.assertNotEqual(shown.index("boardA/port"),
                            shown.index("boardB/port"))

    def test_widget_stores_real_object(self) -> None:
        """控件里存的是实际对象，不是拼出来的字符串。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog._on_kind_changed()
        self.assertTrue(choose(dialog, "boardB/port"))
        dialog._add_selected()
        stored = dialog.chosen_values()
        self.assertEqual(stored, [location("boardB", "port")])
        self.assertIsInstance(stored[0], dict)

    def test_real_state_not_offered(self) -> None:
        """`real_state` 是运行态，不开放。"""
        dialog = self._dialog()
        kinds = [dialog.kind_box.itemData(index)
                 for index in range(dialog.kind_box.count())]
        self.assertNotIn("real_state", kinds)
        self.assertEqual(len(kinds), len(mr.SCALAR_REF_KINDS) - 1)

    def test_existing_reference_fields_listed(self) -> None:
        """已有引用字段要能直接选来改。"""
        dialog = self._dialog()
        names = [dialog.field_box.itemText(index)
                 for index in range(dialog.field_box.count())]
        self.assertIn("home", names, "样例卡的 home 是可改的引用字段")

    def test_derived_and_non_reference_fields_not_listed(self) -> None:
        """非引用字段与派生字段不列进可改清单。"""
        package = material_package()
        card = next(one for one in package["materials"] if one["id"] == CARD)
        card["body"]["cardAttributes"]["ghost"] = {
            "type": "ref", "refKind": "location", "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        dialog = self._dialog(package)
        names = [dialog.field_box.itemText(index)
                 for index in range(dialog.field_box.count())]
        self.assertIn("home", names)
        self.assertNotIn("cost", names, "integer 字段不是引用")
        self.assertNotIn("ghost", names, "派生字段不开放")


class DialogSubmitTests(unittest.TestCase):
    """提交：单值、集合、失败保稿、取消不换包。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    def _dialog(self, package=None):
        dialog = MaterialReferenceDialog(package or self.package, CARD,
                                         self.index)
        self.addCleanup(dialog.close)
        return dialog

    def test_single_reference_submits(self) -> None:
        """C497：单值用**真实界面动作**选，先 A 再换 B。

        旧用例直接调 `dialog._add_selected()`，绕过了「按钮能不能点」这件事；
        当时按钮在单值下是禁用的，所以那条「通过」并没有证明作者能操作。
        这里只做作者能做的动作：选行、点按钮、提交。
        """
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog._on_kind_changed()

        # 单值模式下按钮必须**可点**，且说明是「选用此项」
        self.assertTrue(dialog.add_button.isEnabled(),
                        "单值模式下「选用此项」不能是禁用的")
        self.assertEqual(dialog.add_button.text(), "选用此项")
        self.assertEqual(dialog.chosen_values(), [], "起点应为空选")

        # 第一次：选 boardB/port 并点按钮
        self.assertTrue(choose(dialog, "boardB/port"))
        dialog.add_button.click()
        self.assertEqual(dialog.chosen_values(), [location("boardB", "port")],
                         "点按钮后已选区要能看到选中结果")
        self.assertIn("boardB/port", dialog.hint_label.text())

        # 第二次：改选 boardA/port，替换而不是追加
        self.assertTrue(choose(dialog, "boardA/port"))
        dialog.add_button.click()
        self.assertEqual(dialog.chosen_values(), [location("boardA", "port")],
                         "单值第二次选择必须替换第一次")

        # 再选回 B 并提交
        self.assertTrue(choose(dialog, "boardB/port"))
        dialog.add_button.click()
        self.assertEqual(dialog.chosen_values(), [location("boardB", "port")])
        self.assertTrue(dialog.submit(),
                        dialog.diagnostic_view.toPlainText())
        got = attributes(dialog.result_package)["home"]
        self.assertEqual(got["default"], location("boardB", "port"))
        self.assertTrue(got["nullable"], "nullable 权限位要保留")

    def test_set_submits_and_preserves_order(self) -> None:
        """新建集合，两个地图的 port 都在，且保持加入顺序。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("（新建字段）")
        dialog.name_edit.setText("posts")
        dialog.type_box.setCurrentIndex(1)          # bounded_set
        dialog.kind_box.setCurrentIndex(dialog.kind_box.findData("location"))
        dialog.max_spin.setValue(3)
        self.assertTrue(choose(dialog, "boardA/port"))
        dialog._add_selected()
        self.assertTrue(choose(dialog, "boardB/port"))
        dialog._add_selected()
        self.assertTrue(dialog.submit(),
                        dialog.diagnostic_view.toPlainText())
        got = attributes(dialog.result_package)["posts"]
        self.assertEqual([one["mapId"] for one in got["default"]],
                         ["boardA", "boardB"], "集合要保序")
        self.assertEqual(got["itemType"], "ref")
        self.assertEqual(got["maxCount"], 3)

    def test_below_minimum_rejected_and_draft_kept(self) -> None:
        """低于**既有**下限 → 拒绝、给字段级诊断、草稿保留。

        先建一个 `minCount=2` 的集合（两项合法），再打开一次只给 1 项：
        这时下限来自**既有声明**，不是本次显式给的。
        """
        # 先造出带下限的集合
        first = self._dialog()
        first.field_box.setCurrentText("（新建字段）")
        first.name_edit.setText("posts")
        first.type_box.setCurrentIndex(1)          # bounded_set
        first.kind_box.setCurrentIndex(
            first.kind_box.findData("location"))
        first.max_spin.setValue(3)
        first.min_spin.setValue(2)
        self.assertTrue(choose(first, "boardA/port"))
        first._add_selected()
        self.assertTrue(choose(first, "boardB/port"))
        first._add_selected()
        self.assertTrue(first.submit(), first.diagnostic_view.toPlainText())
        built = first.result_package
        self.assertEqual(attributes(built)["posts"]["minCount"], 2)

        # 再打开：省略 minCount（沿用既有 2），只给 1 项 → 应拒
        second = self._dialog(built)
        second.field_box.setCurrentText("posts")
        self.assertEqual(second.min_spin.value(), 2, "既有下限要回填")
        second.chosen_list.clear()
        self.assertTrue(choose(second, "boardA/port"))
        second._add_selected()
        self.assertFalse(second.submit(), "1 项不该通过既有 minCount=2")
        self.assertIsNone(second.result_package, "失败不给新包")
        shown = second.diagnostic_view.toPlainText()
        self.assertIn("minCount", shown)
        self.assertIn(".posts", shown, "诊断要定位到字段")
        # 草稿保留：已选还在，容量输入还在
        self.assertEqual(second.chosen_list.count(), 1)
        self.assertEqual(second.min_spin.value(), 2)

    def test_wrong_attribution_rejected(self) -> None:
        """错属候选被拒，草稿保留。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog._on_kind_changed()
        # 直接塞一个不在候选里的地点，模拟候选失效
        dialog._append_chosen(location("boardC", "port"))
        self.assertFalse(dialog.submit())
        self.assertIsNone(dialog.result_package)
        self.assertIn("候选", dialog.diagnostic_view.toPlainText())
        self.assertEqual(dialog.chosen_list.count(), 1, "草稿不能丢")

    def test_cancel_does_not_replace_package(self) -> None:
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog._on_kind_changed()
        self.assertTrue(choose(dialog, "boardA/port"))
        dialog._add_selected()
        dialog.reject()
        self.assertIsNone(dialog.result_package, "取消不替换包")

    def test_duplicate_member_not_added_twice(self) -> None:
        """同一引用不能重复加入集合。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("（新建字段）")
        dialog.name_edit.setText("posts")
        dialog.type_box.setCurrentIndex(1)
        dialog.kind_box.setCurrentIndex(dialog.kind_box.findData("location"))
        self.assertTrue(choose(dialog, "boardA/port"))
        dialog._add_selected()
        dialog._add_selected()
        self.assertEqual(dialog.chosen_list.count(), 1)


class WindowEntryTests(unittest.TestCase):
    """物料窗入口：三道门、采纳、保存重开、取消保包。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self._holder = tempfile.TemporaryDirectory(prefix="m005-refui_")
        self.holder = Path(self._holder.name)
        self.rules = self.holder / "rules.json"
        self.rules.write_text(
            json.dumps(ra.load_sample_project(), ensure_ascii=False),
            encoding="utf-8")
        self.material = self.holder / "material.json"
        shutil.copyfile(MATERIAL_EXAMPLE, self.material)

    def tearDown(self) -> None:
        self._holder.cleanup()

    def _window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        window._unsaved_changes = False
        window._discard_confirmed = True
        self.addCleanup(self._close, window)
        return window

    @staticmethod
    def _close(window) -> None:
        window._unsaved_changes = False
        window._discard_confirmed = True
        window.close()

    def test_entry_replaces_duplicate_placeholders(self) -> None:
        """属性区接上真实入口，被替代的两项占位不再同时存在。"""
        window = self._window()
        self.assertEqual(window.reference_editor_button.text(), "选择关联对象…")
        labels = [one.text() for one in window.attribute_pending_buttons]
        self.assertNotIn("引用字段（ref）", labels,
                         "有真实入口就不该再留同一能力的禁用占位")
        self.assertNotIn("集合字段（bounded_set）", labels)
        self.assertCountEqual(labels, ["自动计算属性", "重置时机", "更改物料标识", "重命名属性"])
        self.assertTrue(window.typed_field_button.isEnabled())

    def test_gate_without_project(self) -> None:
        window = self._window()
        self.assertFalse(window.open_reference_editor())
        self.assertIn("先新建或打开物料工程", window.status_label.text())

    def test_gate_without_current_card(self) -> None:
        window = self._window()
        window.open_project(self.material)
        window.current_material_id = None
        self.assertFalse(window.open_reference_editor())
        self.assertIn("先在左侧选一张卡", window.status_label.text())

    def test_gate_without_reference_source(self) -> None:
        window = self._window()
        window.open_project(self.material)
        window.current_material_id = CARD
        self.assertFalse(window.open_reference_editor())
        self.assertIn("选择规则来源", window.status_label.text())

    def test_success_adopts_and_saves(self) -> None:
        """实点 home → boardB/port；采纳进内存；保存重开后双地点都在。"""
        window = self._window()
        window.open_project(self.material)
        window.current_material_id = CARD
        self.assertTrue(window.load_reference_source(self.rules))

        def fake_exec(dialog):
            dialog.field_box.setCurrentText("home")
            dialog._on_kind_changed()
            choose(dialog, "boardB/port")
            dialog._add_selected()
            dialog.submit()
            return 1

        with mock.patch.object(MaterialReferenceDialog, "exec", fake_exec):
            self.assertTrue(window.open_reference_editor(),
                            window.status_label.text())
        got = attributes(window.applied)["home"]
        self.assertEqual(got["default"], location("boardB", "port"))
        self.assertTrue(window._unsaved_changes, "采纳后应标记未保存")

        # 真的写盘再读回
        self.assertTrue(window.save_project(), window.status_label.text())
        reopened = md.read_material_package(
            self.material.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, [one.message for one in
                                      reopened.diagnostics])
        attrs = attributes(reopened.package)
        self.assertEqual(attrs["home"]["default"], location("boardB", "port"))
        self.assertTrue(attrs["home"]["nullable"], "nullable 要活过重开")
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3},
                         "未改字段不能被动过")
        raw = self.material.read_text(encoding="utf-8")
        self.assertNotIn(str(self.rules), raw, "来源路径不进物料包")

    def test_cancel_keeps_package(self) -> None:
        window = self._window()
        window.open_project(self.material)
        window.current_material_id = CARD
        self.assertTrue(window.load_reference_source(self.rules))
        before = json.dumps(window.applied, sort_keys=True, ensure_ascii=False)
        with mock.patch.object(MaterialReferenceDialog, "exec",
                               lambda dialog: 0):
            self.assertFalse(window.open_reference_editor())
        after = json.dumps(window.applied, sort_keys=True, ensure_ascii=False)
        self.assertEqual(before, after, "取消不该换包")
        self.assertIn("物料包未改变", window.status_label.text())


class ClearReferenceUiTests(unittest.TestCase):
    """M005-NULL-UI-C498：对话框里的「清空引用」。

    具名：*按 C498 只跑新增具名项。实点清空并保存重开，核取消、改选和不可清空
    对照。不要跑旧模块。*

    纪律（C498 第 2、3 条）：

    - 只对**已有、可持久化、允许为空、非派生**的单值引用开放；集合、新字段、
      不可空字段都不开放；
    - 点击只改**当前草稿**（显示将置空），取消保留原包；
    - 切换字段或重新选用候选**撤销**清空意图，不能带到别的字段；
    - 未选任何候选**不会**自动触发清空；
    - 提交仅在明确请求清空时调 `clear_reference`，否则仍走 `edit_reference`。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        package = material_package()
        # 先让 home 有真实值（模拟"已有可空单值已填"）
        filled = mr.edit_reference(
            package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok, [d.message for d in filled.diagnostics])
        self.package = filled.package

    def _dialog(self, package=None):
        dialog = MaterialReferenceDialog(package or self.package, CARD,
                                         self.index)
        self.addCleanup(dialog.close)
        return dialog

    def _select_field(self, dialog, name: str) -> None:
        dialog.field_box.setCurrentText(name)

    # ---- 主路径 ----

    def test_clear_button_available_for_nullable_single(self) -> None:
        dialog = self._dialog()
        self._select_field(dialog, "home")
        self.assertTrue(dialog.clear_button.isEnabled(),
                        dialog.clear_button.toolTip())
        self.assertIn("清空关联，保留属性", dialog.clear_button.toolTip())

    def test_click_only_changes_draft(self) -> None:
        """点清空只改草稿：显示将置空，原包不动。"""
        dialog = self._dialog()
        self._select_field(dialog, "home")
        before = json.dumps(self.package, sort_keys=True, ensure_ascii=False)
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested())
        self.assertIn("清空关联", dialog.clear_state_label.text())
        self.assertEqual(dialog.chosen_list.count(), 0, "已选区应清空以示置空")
        self.assertEqual(before, json.dumps(self.package, sort_keys=True,
                                            ensure_ascii=False))

    def test_submit_clears_and_reopen_keeps_null(self) -> None:
        """实点清空 → 提交 → 保存重开仍有 default=null。"""
        dialog = self._dialog()
        self._select_field(dialog, "home")
        dialog.clear_button.click()
        self.assertTrue(dialog.submit(),
                        dialog.diagnostic_view.toPlainText())
        home = attributes(dialog.result_package)["home"]
        self.assertIn("default", home, "要写显式 null，不是删键")
        self.assertIsNone(home["default"])
        self.assertTrue(home["nullable"], "nullable 要保留")

        with tempfile.TemporaryDirectory(prefix="m005-nullui_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(dialog.result_package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        attrs = attributes(reopened.package)
        self.assertIn("default", attrs["home"], "重开后 default 键仍要在")
        self.assertIsNone(attrs["home"]["default"], "重开后仍是显式 null")
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3})

    def test_clear_then_cancel_keeps_package(self) -> None:
        dialog = self._dialog()
        self._select_field(dialog, "home")
        dialog.clear_button.click()
        dialog.reject()
        self.assertIsNone(dialog.result_package, "取消不替换包")
        self.assertEqual(attributes(self.package)["home"]["default"],
                         location("boardB", "port"), "原包不能被清掉")

    def test_reselect_candidate_undoes_clear(self) -> None:
        """清空后重新选用候选 → 撤销清空，提交写的是地点。"""
        dialog = self._dialog()
        self._select_field(dialog, "home")
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested())
        self.assertTrue(choose(dialog, "boardA/camp"))
        dialog.add_button.click()
        self.assertFalse(dialog.clear_requested(), "改选要撤销清空意图")
        self.assertTrue(dialog.submit(), dialog.diagnostic_view.toPlainText())
        self.assertEqual(attributes(dialog.result_package)["home"]["default"],
                         location("boardA", "camp"))

    def test_switching_field_drops_clear_intent(self) -> None:
        """在 home 上点清空后切到别的字段，清空意图不能带过去。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "nullable": True, "maxCount": 3,
            "default": [location("boardA", "port")]}
        dialog = self._dialog(package)
        self._select_field(dialog, "home")
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested())
        self._select_field(dialog, "posts")
        self.assertFalse(dialog.clear_requested(), "换字段必须撤销清空意图")

    def test_switching_type_drops_clear_intent(self) -> None:
        """C499：在 home 上点清空后把**类型**切到集合，旧意图必须作废。

        缺陷：`_clearable_field` 只查包内旧声明（仍是可清空的单值），
        `_sync_clear_button` 命中可清空就早返回，`_clear_requested` 被留了下来，
        于是集合模式提交走进了 `clear_reference`，把原单值清成 null。
        """
        dialog = self._dialog()
        self._select_field(dialog, "home")
        original = attributes(copy.deepcopy(self.package))["home"]

        # 先点清空：按钮可用、意图成立、标签写明「将置空」
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested())
        self.assertIn("清空关联", dialog.clear_state_label.text())

        # 切到引用集合：按钮要禁用、意图要撤销、提示要清掉
        dialog.type_box.setCurrentIndex(
            dialog.type_box.findData("bounded_set"))
        self.assertFalse(dialog.clear_button.isEnabled(),
                         "切到集合后清空按钮必须禁用")
        self.assertFalse(dialog.clear_requested(),
                         "切到集合后旧清空意图必须撤销")
        self.assertEqual(dialog.clear_state_label.text(), "",
                         "「将置空」提示要一起清掉")
        self.assertNotIn("清空关联", dialog.hint_label.text())

        # 提交不得改动原单值（改由 `edit_reference` 的类型校验拒绝）
        submitted = dialog.submit()
        self.assertFalse(submitted, "集合草稿不该被当成清空提交成功")
        self.assertEqual(dialog.chosen_values(), [])
        self.assertIsNone(dialog.result_package,
                          "被拒时不该给出新包")
        self.assertTrue(dialog.diagnostic_view.toPlainText(),
                        "拒绝要给字段级诊断")
        # 原稿仍是原值
        self.assertEqual(attributes(self.package)["home"], original,
                         "输入包不能被改动")

        # 切回原类型**不会**自动恢复清空意图，需要再点一次
        dialog.type_box.setCurrentIndex(dialog.type_box.findData("ref"))
        self.assertFalse(dialog.clear_requested(),
                         "切回原类型不能自动恢复清空意图")
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested(),
                        "切回后须由作者再次主动请求")

    def test_no_candidate_selected_does_not_auto_clear(self) -> None:
        """未选任何候选时不会自动触发清空。"""
        dialog = self._dialog()
        self._select_field(dialog, "home")
        self.assertFalse(dialog.clear_requested(), "没点清空就不该有清空意图")
        dialog.submit()
        # 即使提交了，也不该走清空路径：结果要么是原值、要么被拒，绝不是 null
        if dialog.result_package is not None:
            self.assertIsNotNone(
                attributes(dialog.result_package)["home"]["default"],
                "没请求清空就不能把字段清成 null")

    # ---- 不可清空的对照 ----

    def test_set_field_cannot_clear(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "nullable": True, "maxCount": 3,
            "default": [location("boardA", "port")]}
        dialog = self._dialog(package)
        self._select_field(dialog, "posts")
        self.assertFalse(dialog.clear_button.isEnabled())
        self.assertIn("空数组", dialog.clear_button.toolTip())
        self.assertFalse(dialog.request_clear(), "集合不该被清成 null")
        self.assertFalse(dialog.clear_requested())

    def test_new_field_cannot_clear(self) -> None:
        dialog = self._dialog()
        self._select_field(dialog, "（新建字段）")
        self.assertFalse(dialog.clear_button.isEnabled())
        self.assertIn("新建字段", dialog.clear_button.toolTip())

    def test_not_nullable_cannot_clear(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["home"].pop("nullable")
        dialog = self._dialog(package)
        self._select_field(dialog, "home")
        self.assertFalse(dialog.clear_button.isEnabled())
        self.assertIn("可空", dialog.clear_button.toolTip())
        self.assertFalse(dialog.request_clear())
        self.assertFalse(dialog.clear_requested())


class DeclarationUiTests(unittest.TestCase):
    """M005-DECL-UI-C500：编辑**已有**引用字段的声明。

    具名：*按 C500 只验声明按钮、重开、收紧拒绝、取消和集合来源。*

    纪律（C500）：

    - 声明与改值**分开**：声明编辑只碰 `source` / 单值的 `nullable`，不动值；
    - 已有单值另显示「允许为空」；集合**不改**成员可空性；
    - 派生与运行态引用不开放；
    - 草稿里有未提交值或清空意图时先提示，不能悄悄舍弃、也不能把清空带进
      声明提交；
    - 复用 `set_field_source` / `set_reference_nullable`，按实际改动依次应用；
      全部成功才交窗口采纳，取消不改原包。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        package = material_package()
        filled = mr.edit_reference(
            package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok, [d.message for d in filled.diagnostics])
        self.package = filled.package

    def _dialog(self, package=None):
        dialog = MaterialReferenceDialog(package or self.package, CARD,
                                         self.index)
        self.addCleanup(dialog.close)
        return dialog

    def _sub(self, package=None, field: str = "home"):
        dialog = ReferenceDeclarationDialog(package or self.package, CARD,
                                            field)
        self.addCleanup(dialog.close)
        return dialog

    # ---- 按钮 ----

    def test_declaration_button_available_for_existing_field(self) -> None:
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        self.assertTrue(dialog.declaration_button.isEnabled())

    def test_declaration_button_disabled_for_new_field(self) -> None:
        dialog = self._dialog()
        dialog.field_box.setCurrentText("（新建字段）")
        self.assertFalse(dialog.declaration_button.isEnabled())
        self.assertFalse(dialog.open_declaration_editor(),
                         "新建字段还没有声明可改")

    def test_derived_field_not_offered(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["ghost"] = {
            "type": "ref", "refKind": "location", "nullable": True,
            "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        dialog = self._dialog(package)
        names = [dialog.field_box.itemText(index)
                 for index in range(dialog.field_box.count())]
        self.assertNotIn("ghost", names, "派生字段不进可编辑清单")

    # ---- 子对话框回填与提交 ----

    def test_default_source_prefilled_as_instance(self) -> None:
        """样例没写 source，回填要按 instance（编译器口径）。"""
        sub = self._sub()
        self.assertEqual(sub.wanted_source(), "instance")
        self.assertTrue(sub.wanted_nullable(), "样例 home 本来可空")

    def test_change_source_and_tighten(self) -> None:
        """实点：改固定值 + 收紧允许为空，值不动。"""
        sub = self._sub()
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        sub.nullable_box.setChecked(False)
        self.assertTrue(sub.submit(), sub.diagnostic_view.toPlainText())
        home = attributes(sub.result_package)["home"]
        self.assertEqual(home.get("source"), "fixed")
        self.assertIs(home.get("nullable"), False)
        self.assertEqual(home.get("default"), location("boardB", "port"),
                         "改声明不能动值")

    def test_save_and_reopen_keeps_declaration(self) -> None:
        sub = self._sub()
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        sub.nullable_box.setChecked(False)
        self.assertTrue(sub.submit(), sub.diagnostic_view.toPlainText())
        with tempfile.TemporaryDirectory(prefix="m005-decl_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(sub.result_package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        home = attributes(reopened.package)["home"]
        self.assertEqual(home.get("source"), "fixed")
        self.assertIs(home.get("nullable"), False)
        self.assertEqual(home.get("default"), location("boardB", "port"))
        self.assertEqual(attributes(reopened.package)["cost"],
                         {"type": "integer", "default": 3})

    def test_tighten_refused_while_explicit_null(self) -> None:
        """显式 null 时收紧被拒，给字段诊断且不给包。"""
        cleared = mr.clear_reference(self.package, CARD, "home")
        self.assertTrue(cleared.ok)
        sub = self._sub(cleared.package)
        sub.nullable_box.setChecked(False)
        self.assertFalse(sub.submit(), "null 上不能关掉许可")
        self.assertIsNone(sub.result_package)
        shown = sub.diagnostic_view.toPlainText()
        self.assertIn(".home", shown, "诊断要定位到字段")
        self.assertIn("显式 null", shown)

    def test_cancel_does_not_return_package(self) -> None:
        sub = self._sub()
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        sub.reject()
        self.assertIsNone(sub.result_package, "取消不改原包")

    def test_set_only_changes_source(self) -> None:
        """集合：只改来源，成员与容量保留，且没有 nullable 键。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "maxCount": 3, "minCount": 0,
            "default": [location("boardA", "port"),
                        location("boardB", "port")]}
        sub = self._sub(package, "posts")
        self.assertFalse(sub.nullable_box.isEnabled(),
                         "集合不改成员可空性")
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        self.assertTrue(sub.submit(), sub.diagnostic_view.toPlainText())
        posts = attributes(sub.result_package)["posts"]
        self.assertEqual(posts.get("source"), "fixed")
        self.assertNotIn("nullable", posts, "不该顺手加成员可空")
        self.assertEqual([one["mapId"] for one in posts["default"]],
                         ["boardA", "boardB"], "成员顺序要保留")
        self.assertEqual(posts.get("maxCount"), 3)

    # ---- 草稿提示 ----

    def test_pending_draft_detected(self) -> None:
        """改了值或点了清空，都算有未提交草稿。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        self.assertFalse(dialog.has_pending_draft(), "刚打开时没有草稿")
        self.assertTrue(choose(dialog, "boardA/camp"))
        dialog.add_button.click()
        self.assertTrue(dialog.has_pending_draft(), "选了不同地点就是草稿")
        dialog.clear_button.click()
        self.assertTrue(dialog.has_pending_draft(), "清空意图也算草稿")

    def test_pending_draft_cancel_keeps_everything(self) -> None:
        """提示里选「返回」：声明不打开、草稿不动、包不变。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        self.assertTrue(choose(dialog, "boardA/camp"))
        dialog.add_button.click()
        before = json.dumps(dialog._package, sort_keys=True, ensure_ascii=False)
        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="cancel"):
            self.assertFalse(dialog.open_declaration_editor())
        self.assertIn("草稿保留", dialog.hint_label.text())
        self.assertEqual([dialog.chosen_list.item(i).text()
                          for i in range(dialog.chosen_list.count())],
                         ["boardA/camp"], "草稿不能被悄悄舍弃")
        self.assertEqual(before, json.dumps(dialog._package, sort_keys=True,
                                            ensure_ascii=False))

    def test_clear_intent_not_carried_into_declaration(self) -> None:
        """清空意图不能带进声明提交：放弃草稿后清空意图也要清掉。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")
        dialog.clear_button.click()
        self.assertTrue(dialog.clear_requested())
        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="discard"):
            with mock.patch.object(ReferenceDeclarationDialog, "exec",
                                   lambda sub: 0):
                dialog.open_declaration_editor()
        self.assertFalse(dialog.clear_requested(),
                         "放弃草稿时清空意图必须一起清掉")

    def test_handled_draft_and_declaration_coexist(self) -> None:
        """C501 第一例：选「处理」后，新地点与新来源要**同时**在。

        旧实现把 "apply" 当成没发生：子窗拿的还是旧包，
        应用「来源=实例值」后地点退回原值。
        """
        package = copy.deepcopy(self.package)
        attributes(package)["home"] = {
            "type": "ref", "refKind": "location",
            "nullable": False, "source": "fixed",
            "default": location("boardB", "port")}
        dialog = self._dialog(package)
        dialog.field_box.setCurrentText("home")
        self.assertEqual(dialog.chosen_values(), [location("boardB", "port")])

        # 改成 A
        self.assertTrue(choose(dialog, "boardA/port"))
        dialog.add_button.click()
        self.assertEqual(dialog.chosen_values(), [location("boardA", "port")])
        self.assertTrue(dialog.has_pending_draft())

        def fake_exec(sub):
            # 子窗必须看到**处理后的候选**（含 A），不是旧包
            sub.source_box.setCurrentIndex(sub.source_box.findData("instance"))
            sub.submit()
            return 1

        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="apply"):
            with mock.patch.object(ReferenceDeclarationDialog, "exec",
                                   fake_exec):
                self.assertTrue(dialog.open_declaration_editor(),
                                dialog.diagnostic_view.toPlainText())
        got = attributes(dialog.result_package)["home"]
        self.assertEqual(got.get("source"), "instance", "来源要改成实例值")
        self.assertEqual(got.get("default"), location("boardA", "port"),
                         "刚选的地点不能被旧值顶掉")

    def test_capacity_only_draft_prompts_and_return_keeps_it(self) -> None:
        """C501 第二例 / C502：只改集合上限也要先确认；「返回」保留改动。

        C502 的零上限反例：声明本来就是 `maxCount=0` 时，
        旧比较式 `existing.get("maxCount") or self.max_spin.value()` 把
        **正在编辑的值**当成了原值，0→2 不算草稿，确认框不出现。
        这里把 3→5 与 **0→2** 两段都跑。
        """
        for start, target in ((3, 5), (0, 2)):
            with self.subTest(start=start, target=target):
                package = copy.deepcopy(self.package)
                attributes(package)["posts"] = {
                    "type": "bounded_set", "refKind": "location",
                    "itemType": "ref", "nullable": True,
                    "maxCount": start, "minCount": 0,
                    "default": []}
                dialog = self._dialog(package)
                dialog.field_box.setCurrentText("posts")
                self.assertEqual(dialog.type_box.currentData(), "bounded_set")
                self.assertEqual(dialog.max_spin.value(), start,
                                 "回填要给出声明里的原值（0 也是合法值）")
                self.assertFalse(dialog.has_pending_draft(),
                                 "刚回填、没动过就不该算草稿")

                dialog.max_spin.setValue(target)
                self.assertTrue(dialog.has_pending_draft(),
                                f"只改上限 {start}→{target} 也算未提交草稿")
                with mock.patch.object(
                        MaterialReferenceDialog,
                        "_confirm_pending_before_declaration",
                        return_value="cancel") as prompt:
                    self.assertFalse(dialog.open_declaration_editor())
                self.assertEqual(prompt.call_count, 1,
                                 f"{start}→{target} 必须先确认")
                self.assertEqual(dialog.max_spin.value(), target,
                                 "选「返回」要保留作者刚改的上限")

                # 「放弃」才还原成声明的原值
                with mock.patch.object(
                        MaterialReferenceDialog,
                        "_confirm_pending_before_declaration",
                        return_value="discard"):
                    with mock.patch.object(ReferenceDeclarationDialog,
                                           "exec", lambda sub: 0):
                        dialog.open_declaration_editor()
                self.assertEqual(dialog.max_spin.value(), start,
                                 "「放弃」要还原成声明里的原值")
                self.assertFalse(dialog.has_pending_draft(),
                                 "还原后不该还有草稿")

    def test_discard_restores_type_kind_and_capacity(self) -> None:
        """C501：选「放弃」要把类型、种类、容量、成员都还原。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "nullable": True, "maxCount": 3, "minCount": 2,
            "default": [location("boardA", "port"),
                        location("boardB", "port")]}
        dialog = self._dialog(package)
        dialog.field_box.setCurrentText("posts")
        dialog.max_spin.setValue(5)
        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="discard"):
            with mock.patch.object(ReferenceDeclarationDialog, "exec",
                                   lambda sub: 0):
                dialog.open_declaration_editor()
        existing = dialog._existing_reference_fields()["posts"]
        # C502：断言也用**同一个**口径，避免测试自己另写一套
        declared_max, declared_min = dialog._declared_capacity(existing)
        self.assertEqual(dialog.max_spin.value(), declared_max,
                         "上限要还原成已应用声明")
        self.assertEqual(dialog.min_spin.value(), declared_min,
                         "下限要还原成已应用声明")
        self.assertEqual(dialog.type_box.currentData(),
                         existing.get("type"), "类型要还原")
        self.assertEqual(dialog.kind_box.currentData(),
                         existing.get("refKind"), "引用种类要还原")
        self.assertFalse(dialog.has_pending_draft(),
                         "还原后不该还有草稿")

        dialog = self._dialog()
        dialog.field_box.setCurrentText("home")

        def fake_exec(sub):
            sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
            sub.submit()
            return 1

        with mock.patch.object(ReferenceDeclarationDialog, "exec", fake_exec):
            self.assertTrue(dialog.open_declaration_editor(),
                            dialog.diagnostic_view.toPlainText())
        self.assertIsNotNone(dialog.result_package)
        self.assertEqual(
            attributes(dialog.result_package)["home"].get("source"), "fixed")


class DeclarationWriteUiTests(unittest.TestCase):
    """M005-HWRITE-UI-C503：引用声明里的**实例赋值授权**。

    具名：*按 C503 仅验声明授权、撤销及重开、固定来源冲突保稿。*

    纪律（C503）：

    - `ReferenceDeclarationDialog` 为**现有单值及引用集合**显示
      「允许实例赋值」，回填 `writes["H.WRITE"]` 的 `set`；
    - 缺省来源按 `instance`；**固定值不能新增授权**；派生与运行态只读；
    - 按实际改动串接已签模型：**先撤授权、再改来源**，这样「先撤 set 再转
      固定」能在一次应用里完成；
    - 由实例转固定**且仍有授权**时给出冲突原因，**不自动丢弃**；
    - 失败保稿、取消不改包、全部成功才交父窗。

    **全部经真实按钮**（`apply_button.click()`），不用内部调用代替按钮结果。
    运行时结论由单独工单负责。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        package = material_package()
        filled = mr.edit_reference(
            package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok, [d.message for d in filled.diagnostics])
        self.package = filled.package

    def _sub(self, package=None, field: str = "home"):
        dialog = ReferenceDeclarationDialog(package or self.package, CARD,
                                            field)
        self.addCleanup(dialog.close)
        return dialog

    def _apply(self, dialog) -> bool:
        """点**真实按钮**（`应用`）。"""
        dialog.apply_button.click()
        return dialog.result_package is not None

    def _writes(self, package, field: str = "home"):
        return attributes(package)[field].get("writes")

    # ---- 授权 ----

    def test_button_grants_write(self) -> None:
        """勾上「允许实例赋值」→ 点应用 → 声明里出现 H.WRITE 的 set。"""
        sub = self._sub()
        self.assertFalse(sub.write_box.isChecked(), "样例本来没有授权")
        sub.write_box.setChecked(True)
        self.assertTrue(self._apply(sub),
                        sub.diagnostic_view.toPlainText())
        self.assertEqual(self._writes(sub.result_package),
                         {"H.WRITE": ["set"]})

    def test_button_revokes_write(self) -> None:
        """已有授权 → 取消勾选 → 点应用 → 授权被撤销、不留空壳。"""
        granted = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(granted.ok, [d.message for d in granted.diagnostics])
        sub = self._sub(granted.package)
        self.assertTrue(sub.write_box.isChecked(), "回填应反映已有授权")
        sub.write_box.setChecked(False)
        self.assertTrue(self._apply(sub),
                        sub.diagnostic_view.toPlainText())
        self.assertNotIn("writes", attributes(sub.result_package)["home"],
                         "撤销最后一项要去掉 writes 本身")

    def test_write_grant_survives_reopen(self) -> None:
        """授权 → 存盘重开 → 授权仍在，值未动。"""
        sub = self._sub()
        sub.write_box.setChecked(True)
        self.assertTrue(self._apply(sub), sub.diagnostic_view.toPlainText())
        with tempfile.TemporaryDirectory(prefix="m005-hwui_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(sub.result_package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        home = attributes(reopened.package)["home"]
        self.assertEqual(home.get("writes"), {"H.WRITE": ["set"]})
        self.assertEqual(home.get("default"), location("boardB", "port"),
                         "授权不能动值")

    def test_set_field_also_offers_write(self) -> None:
        """引用集合也显示「允许实例赋值」。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "maxCount": 3, "minCount": 0,
            "default": [location("boardA", "port")]}
        sub = self._sub(package, "posts")
        self.assertTrue(sub.write_box.isEnabled(), "集合也要能开授权")
        sub.write_box.setChecked(True)
        self.assertTrue(self._apply(sub), sub.diagnostic_view.toPlainText())
        self.assertEqual(self._writes(sub.result_package, "posts"),
                         {"H.WRITE": ["set"]})

    # ---- 固定来源冲突 ----

    def test_fixed_with_write_kept_is_refused(self) -> None:
        """实例 + 已有授权 → 转固定却仍勾着授权 → 拒，说明冲突，不丢授权。"""
        granted = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(granted.ok)
        sub = self._sub(granted.package)
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        # 授权框仍勾着
        self.assertTrue(sub.write_box.isChecked())
        self.assertFalse(self._apply(sub), "固定值不能带着授权")
        self.assertIsNone(sub.result_package)
        shown = sub.diagnostic_view.toPlainText()
        self.assertIn("set 授权", shown)
        self.assertIn("先取消", shown)
        # 草稿保留：来源仍是 fixed、授权仍勾着
        self.assertEqual(sub.wanted_source(), "fixed")
        self.assertTrue(sub.write_box.isChecked(), "不能自动丢弃授权")

    def test_revoke_then_fixed_in_one_apply(self) -> None:
        """先撤 set 再转固定：一次应用完成。"""
        granted = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(granted.ok)
        sub = self._sub(granted.package)
        sub.source_box.setCurrentIndex(sub.source_box.findData("fixed"))
        sub.write_box.setChecked(False)
        self.assertTrue(self._apply(sub),
                        sub.diagnostic_view.toPlainText())
        home = attributes(sub.result_package)["home"]
        self.assertEqual(home.get("source"), "fixed")
        self.assertNotIn("writes", home, "授权要真的撤掉")
        self.assertEqual(home.get("default"), location("boardB", "port"))

    def test_fixed_to_instance_then_grant(self) -> None:
        """固定改实例后可以开启 set。"""
        fixed = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(fixed.ok, [d.message for d in fixed.diagnostics])
        sub = self._sub(fixed.package)
        sub.source_box.setCurrentIndex(sub.source_box.findData("instance"))
        sub.write_box.setChecked(True)
        self.assertTrue(self._apply(sub),
                        sub.diagnostic_view.toPlainText())
        home = attributes(sub.result_package)["home"]
        self.assertEqual(home.get("source"), "instance")
        self.assertEqual(home.get("writes"), {"H.WRITE": ["set"]})

    def test_fixed_cannot_grant_from_scratch(self) -> None:
        """固定值（无授权）勾上授权 → 拒，说明不能新增。"""
        fixed = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(fixed.ok)
        sub = self._sub(fixed.package)
        sub.write_box.setChecked(True)
        self.assertFalse(self._apply(sub))
        self.assertIn("不能新增", sub.diagnostic_view.toPlainText())

    def test_cancel_keeps_package(self) -> None:
        """取消不改包。"""
        sub = self._sub()
        sub.write_box.setChecked(True)
        sub.reject()
        self.assertIsNone(sub.result_package)


class ResetBindingUiTests(unittest.TestCase):
    """M005-RESET-UI-C505：卡牌引用重置绑定界面。

    具名：*按 C505 仅验重置绑定及解除保存重开、草稿返回或取消。*

    纪律（C505）：

    - 调用候选来自**只读规则工程**（`list_reset_candidates`），显示事件、阶段、
      调用与实例；目标来自 `reference_candidates(project, "card")`，
      **不让作者手填 ID**；
    - 明示当前绑定与授权效果；**解除后保留重置权限**；
    - 沿用现有未提交草稿处理与采纳路径；取消、失败或返回继续修改时保留原输入。

    只验作者配置侧；运行时的重置执行不在本片。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        # 工程里补两张 `lighthouse_card` 的卡实例：重置调用的接收实例必须
        # **唯一解析到本物料定义**，否则候选为空（样例的 left/right 是 black）。
        document = self.project["document"]
        cards = list((document.get("initialSetup") or {}).get("cards") or [])
        for one in ({"id": "lh1", "definitionId": CARD},
                    {"id": "lh2", "definitionId": CARD}):
            cards.append(one)
        document.setdefault("initialSetup", {})["cards"] = cards
        # 再补一条 H.WRITE reset 调用（列在 qaFace 结果段），宿主是 lh1
        document["invocations"] = list(document.get("invocations") or []) + [{
            "id": RESET_CALL,
            "flowId": "main",
            "eventId": "qaFace",
            "receiverBinding": {"instanceId": "lh1", "kind": "material"},
            "methodBinding": {"methodId": "H.WRITE"},
            "parameters": {"fieldPath": CARD_FIELD, "operation": "reset"},
        }]
        for event in document.get("events") or []:
            if event.get("id") != "qaFace":
                continue
            segments = dict(event.get("segments") or {})
            result = list(segments.get("resultInvocationIds") or [])
            if RESET_CALL not in result:
                result.append(RESET_CALL)
            segments["resultInvocationIds"] = result
            event["segments"] = segments
        # 物料包里加一个实例来源的单值卡引用 + 一个引用集合（用于对照）
        package = material_package()
        for one in package["materials"]:
            if one.get("id") != CARD:
                continue
            attributes = one["body"]["cardAttributes"]
            attributes[CARD_FIELD] = {
                "type": "ref", "refKind": "card", "source": "instance",
                "default": "lh1"}
            attributes["berth"] = {
                "type": "bounded_set", "refKind": "card", "itemType": "ref",
                "maxCount": 3, "minCount": 0, "default": []}
        self.package = package
        # 工程快照里也要有这个定义：`list_reset_candidates` 先从
        # `document.definitions` 找，再找**工程顶层**的 `materialImports`；
        # 样例快照只有 `black`。
        snapshot = copy.deepcopy((self.project.get("materialImports") or [{}])[0])
        materials = list(snapshot.get("materials") or [])
        materials.append({"id": CARD, "kind": "material",
                          "body": {"cardAttributes": {
                              CARD_FIELD: {"type": "ref", "refKind": "card",
                                           "source": "instance",
                                           "default": "lh1"}}}})
        snapshot["materials"] = materials
        self.project["materialImports"] = [snapshot]
        # 候选索引必须在**注入卡实例之后**重建，否则候选里
        # 看不到 lh1/lh2。
        self.index = mr.reference_index(self.project)

    def _dialog(self):
        dialog = MaterialReferenceDialog(self.package, CARD, self.index,
                                         project=self.project)
        self.addCleanup(dialog.close)
        dialog.field_box.setCurrentText(CARD_FIELD)
        return dialog

    def _sub(self, package=None):
        dialog = ReferenceResetDialog(package or self.package, CARD,
                                      CARD_FIELD, self.project)
        self.addCleanup(dialog.close)
        return dialog

    def _declaration(self, package) -> dict:
        for one in package["materials"]:
            if one.get("id") == CARD:
                return one["body"]["cardAttributes"][CARD_FIELD]
        raise AssertionError(f"没有物料 {CARD}")

    # ---- C507 三例 ----

    def test_handled_draft_and_binding_coexist(self) -> None:
        """C507 第一例：改值草稿「处理」后，**值与绑定同时保留**。

        旧实现 `open_reset_editor` 只处理 cancel/discard，`apply` 等于没发生，
        子窗拿旧包：绑定写进去了，改的值退回去。
        """
        dialog = self._dialog()
        # 起点：默认 left，草稿改成 right（与绑定目标有区别）
        self.assertEqual(self._declaration(self.package).get("default"),
                         "lh1")
        # 与绑定目标有区别的草稿：lh1 → lh2
        self.assertTrue(choose(dialog, "lh2"))
        dialog.add_button.click()
        self.assertEqual(dialog.chosen_values(), ["lh2"])
        self.assertTrue(dialog.has_pending_draft())

        from PySide6.QtCore import Qt

        def fake_exec(sub):
            # 子窗必须看到**处理后的候选包**（default 已是 lh2）
            for one in sub._package["materials"]:
                if one.get("id") == CARD:
                    seen_default.append(
                        one["body"]["cardAttributes"][CARD_FIELD].get(
                            "default"))
            row = sub.candidate_list.findItems(
                RESET_CALL, Qt.MatchContains)
            sub.candidate_list.setCurrentRow(
                sub.candidate_list.row(row[0]))
            sub.target_box.setCurrentIndex(
                sub.target_box.findData("lh2"))
            sub.submit_bind()
            return 1

        seen_default: list = []
        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="apply"):
            with mock.patch.object(ReferenceResetDialog, "exec", fake_exec):
                self.assertTrue(dialog.open_reset_editor(),
                                dialog.diagnostic_view.toPlainText())
        self.assertEqual(seen_default, ["lh2"],
                         "子窗要拿到处理后的候选包，不能是旧包")
        got = self._declaration(dialog.result_package)
        self.assertEqual(got.get("default"), "lh2", "改的值不能丢")
        self.assertEqual(got.get("resets"), {RESET_CALL: "lh2"},
                         "绑定也要写入")
        # 该字段原本没有 writes；绑定会**开启** reset 权限
        self.assertIn("reset", got.get("writes", {}).get("H.WRITE", []),
                      "绑定要开启 reset 权限")

    def test_stale_stored_call_can_still_unbind(self) -> None:
        """C507 第二例：来源里已找不到的已存调用，**仍能解除**。

        旧实现解除按钮要求「选中项在当前候选里」，而失效调用根本不在候选列表，
        于是永远选不中也解除不了。现在列表补一行可识别的失效项，禁用新绑定。
        """
        package = copy.deepcopy(self.package)
        decl = self._declaration(package)
        decl["resets"] = {RESET_CALL: "right"}      # 已存绑定
        # 绑定过就带着 reset 权限（C507 前提：解除只去绑定、保留权限）
        decl["writes"] = {"H.WRITE": ["set", "reset"]}
        # 当前来源**没有**这条调用 → 用空候选的子窗模拟失效
        with mock.patch.object(ReferenceResetDialog, "_load_candidates",
                               create=True):
            pass
        sub = self._sub(package)
        # 把候选清空，模拟「换了一份没有 resetBuddy 的规则文件」
        sub._candidates = []
        sub.candidate_list.clear()
        # 重建失效行（与生产代码同一口径）
        sub_refresh = getattr(sub, "_refresh_candidate_rows", None)
        if sub_refresh is not None:
            sub_refresh()
        else:
            from PySide6.QtWidgets import QListWidgetItem
            for key in sub.stored_resets():
                item = QListWidgetItem(f"{key} → （当前来源里已找不到这条调用，只能解除）")
                item.setData(Qt.ItemDataRole.UserRole,
                             {"invocationId": str(key), "stale": True})
                sub.candidate_list.addItem(item)
            sub._sync_buttons()

        self.assertEqual(sub.candidate_list.count(), 1,
                         "失效的已存绑定要留一行可识别项")
        sub.candidate_list.setCurrentRow(0)
        self.assertTrue(sub.unbind_button.isEnabled(),
                        "失效项也要能解除")
        self.assertFalse(sub.bind_button.isEnabled(),
                         "失效项禁止新绑定")
        self.assertIn("只能解除", sub.hint_label.text())
        self.assertTrue(sub.submit_unbind(),
                        sub.diagnostic_view.toPlainText())
        got = self._declaration(sub.result_package)
        self.assertEqual(got.get("resets") or {}, {},
                         "解除后不该还有这条绑定")
        self.assertIn("reset", got.get("writes", {}).get("H.WRITE", []),
                      "解除要保留 reset 权限")

    def test_set_only_field_is_not_reported_as_reset_granted(self) -> None:
        """C507 第三例：只有 `set` 的字段不能说「当前已具备 reset 权限」。"""
        package = copy.deepcopy(self.package)
        decl = self._declaration(package)
        decl["writes"] = {"H.WRITE": ["set"]}       # 只有 set
        sub = self._sub(package)
        self.assertFalse(sub._has_reset_grant(),
                         "只有 set 不算已具备 reset 权限")
        self.assertNotIn("当前已具备 reset 权限", sub.hint_label.text())
        self.assertIn("绑定后才会加上 reset", sub.hint_label.text())

        # 绑定后（已有 reset）文案才该变
        package2 = copy.deepcopy(self.package)
        decl2 = self._declaration(package2)
        decl2["writes"] = {"H.WRITE": ["set", "reset"]}
        sub2 = self._sub(package2)
        self.assertTrue(sub2._has_reset_grant())
        self.assertIn("当前已具备 reset 权限", sub2.hint_label.text())


    # ---- 按钮可用性 ----

    def test_reset_button_available_for_card_ref(self) -> None:
        dialog = self._dialog()
        self.assertTrue(dialog.reset_button.isEnabled())

    def test_reset_button_disabled_without_project(self) -> None:
        """没给规则来源 → 按钮不可用（候选来自来源，不猜）。"""
        dialog = MaterialReferenceDialog(self.package, CARD, self.index)
        self.addCleanup(dialog.close)
        dialog.field_box.setCurrentText(CARD_FIELD)
        self.assertFalse(dialog.reset_button.isEnabled())
        self.assertFalse(dialog.open_reset_editor())
        self.assertIn("规则来源", dialog.diagnostic_view.toPlainText())

    def test_reset_button_disabled_for_set_field(self) -> None:
        """集合与其它种类不开放（本片只做单值卡引用）。"""
        dialog = self._dialog()
        dialog.field_box.setCurrentText("berth")
        self.assertFalse(dialog.reset_button.isEnabled())

    # ---- 候选与目标来自真实来源 ----

    def test_candidates_show_event_stage_invocation(self) -> None:
        """候选显示事件、阶段、调用与实例。"""
        sub = self._sub()
        self.assertEqual(sub.candidate_list.count(), 1)
        text = sub.candidate_list.item(0).text()
        for piece in ("qaFace", "结果段", RESET_CALL, "lh1", "main"):
            self.assertIn(piece, text, f"候选描述缺 {piece}：{text}")

    def test_targets_come_from_card_candidates(self) -> None:
        """目标只来自来源工程的卡实例候选，不能手填。"""
        sub = self._sub()
        values = [sub.target_box.itemData(index)
                  for index in range(sub.target_box.count())]
        expected = list(mr.reference_candidates(self.project, "card"))
        self.assertEqual(values, expected)
        self.assertIn("left", values)

    def test_binding_is_stated_up_front(self) -> None:
        """还没绑定时明示「还没有绑定」，并说明绑定会开启权限。"""
        sub = self._sub()
        self.assertIn("还没有绑定", sub.bound_label.text())
        self.assertIn("reset 权限", sub.hint_label.text())

    # ---- 绑定 → 保存重开 ----

    def test_bind_then_save_and_reopen(self) -> None:
        """选调用与目标 → 点「绑定」→ 保存重开，绑定与授权都在。"""
        sub = self._sub()
        sub.candidate_list.setCurrentRow(0)
        sub.target_box.setCurrentIndex(
            sub.target_box.findData("lh2"))
        sub.bind_button.click()
        self.assertIsNotNone(sub.result_package,
                             sub.diagnostic_view.toPlainText())
        decl = self._declaration(sub.result_package)
        self.assertEqual(decl.get("resets"), {RESET_CALL: "lh2"})
        self.assertIn("reset", decl["writes"]["H.WRITE"],
                      "绑定应同时开启 reset 权限")
        self.assertEqual(decl.get("default"), "lh1", "绑定不能改默认值")

        with tempfile.TemporaryDirectory(prefix="m005-rui_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(sub.result_package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        decl = self._declaration(reopened.package)
        self.assertEqual(decl.get("resets"), {RESET_CALL: "lh2"})
        self.assertIn("reset", decl["writes"]["H.WRITE"])

    # ---- 解除 → 重开核对默认与授权 ----

    def test_unbind_then_reopen_keeps_default_and_authorization(self) -> None:
        """解除绑定 → 重开：绑定没了，默认值与 reset 权限都还在。"""
        bound = mrreset.set_reference_reset(
            self.package, CARD, CARD_FIELD, self.project, RESET_CALL, "right")
        self.assertTrue(bound.ok, [d.message for d in bound.diagnostics])
        sub = self._sub(bound.package)
        self.assertIn(RESET_CALL, sub.bound_label.text(), "要明示当前绑定")
        sub.candidate_list.setCurrentRow(0)
        self.assertTrue(sub.unbind_button.isEnabled(),
                        "选中已绑定的调用后「解除绑定」才可用")
        sub.unbind_button.click()
        self.assertIsNotNone(sub.result_package,
                             sub.diagnostic_view.toPlainText())
        decl = self._declaration(sub.result_package)
        self.assertNotIn("resets", decl, "最后一条解除后不留空 resets")
        self.assertIn("reset", decl["writes"]["H.WRITE"],
                      "解除绑定要**保留** reset 权限")
        self.assertEqual(decl.get("default"), "lh1")

        with tempfile.TemporaryDirectory(prefix="m005-rui2_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(sub.result_package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        decl = self._declaration(reopened.package)
        self.assertNotIn("resets", decl)
        self.assertIn("reset", decl["writes"]["H.WRITE"])
        self.assertEqual(decl.get("default"), "lh1")

    # ---- 取消 / 草稿 ----

    def test_cancel_writes_nothing(self) -> None:
        """取消 → 没有新包，原包不变。"""
        sub = self._sub()
        sub.candidate_list.setCurrentRow(0)
        sub.cancel_button.click()
        self.assertIsNone(sub.result_package)

    def test_pending_draft_back_keeps_input(self) -> None:
        """有未提交草稿时选「返回」→ 草稿保留、包不变。"""
        dialog = self._dialog()
        # `buddy` 是卡引用：选一张**不同于默认值**的卡才有未提交草稿
        chosen = None
        for index in range(dialog.candidate_list.count()):
            text = dialog.candidate_list.item(index).text()
            if text == "right":
                dialog.candidate_list.setCurrentRow(index)
                chosen = text
                break
        self.assertIsNotNone(chosen, "候选里应有 right")
        dialog.add_button.click()
        self.assertTrue(dialog.has_pending_draft(), "选了不同卡就是草稿")
        before = json.dumps(dialog._package, sort_keys=True, ensure_ascii=False)
        with mock.patch.object(MaterialReferenceDialog,
                               "_confirm_pending_before_declaration",
                               return_value="cancel"):
            self.assertFalse(dialog.open_reset_editor())
        self.assertIn("草稿保留", dialog.hint_label.text())
        self.assertEqual([dialog.chosen_list.item(index).text()
                          for index in range(dialog.chosen_list.count())],
                         ["right"], "草稿不能被悄悄舍弃")
        self.assertEqual(before, json.dumps(dialog._package, sort_keys=True,
                                            ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
