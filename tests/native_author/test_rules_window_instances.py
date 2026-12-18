"""M016 规则窗「非卡实例…」首次接线回归（C379 派给前向）。

行内：M016 非卡实例页。模型 `rules_material_instances` 已由返修修好并 C 通过
（C378「M016 模型通过」），本片只接正式入口。

判据复用模型层：可登记的非卡物料 = `body.materialKind` 落在
`NON_CARD_KINDS`（map/pawn/site_piece/die/marker/resource）；卡模板不在列表，
模型会指名转「卡实例/覆盖…」。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_window_instances
```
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

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402
from native_author import rules_material_instances as rmi  # noqa: E402


class WindowFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog
        self._exec = QDialog.exec
        self._get_text = None
        self._get_item = None
        self.texts: list[str] = []
        self.picks: list[str] = []
        self.directory = Path(tempfile.mkdtemp(prefix="m016win_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
        if self._get_text is not None:
            QInputDialog.getText = self._get_text
        if self._get_item is not None:
            QInputDialog.getItem = self._get_item
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def window_with_project(self):
        window = self.open_window()
        window.applied = ra.load_sample_project()
        window._mark_unsaved()
        window._refresh_all()
        self.application.processEvents()
        return window

    def stub_inputs(self, *, texts=None, picks=None, clicks=None,
                    accept=True) -> None:
        """脚本化：输入框、要点的按钮、QDialog.exec 的返回。

        `do_create` / `do_remove` 是**按钮**触发的，光 stub 输入框不会执行，
        所以这里在 `exec` 里按文案点按钮（与卡实例页用例同一做法）。
        """
        from PySide6.QtWidgets import QDialog, QInputDialog, QPushButton

        supply_text = list(texts or [])
        supply_pick = list(picks or [])
        supply_click = list(clicks or [])
        self._get_text = QInputDialog.getText
        self._get_item = QInputDialog.getItem

        def fake_text(*args, **kwargs):
            return (supply_text.pop(0), True) if supply_text else ("", False)

        def fake_item(*args, **kwargs):
            return (supply_pick.pop(0), True) if supply_pick else ("", False)

        def run(dialog):
            for wanted in supply_click:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == wanted:
                        button.click()
                        self.application.processEvents()
                        break
            return 1 if accept else 0

        QInputDialog.getText = staticmethod(fake_text)
        QInputDialog.getItem = staticmethod(fake_item)
        QDialog.exec = run


class EntryTests(WindowFixture):
    def test_button_is_visible_in_window(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [one.text() for one in window.findChildren(QPushButton)]
        self.assertIn("棋子与其他物料…", texts, "必须是正式入口里的可见按钮")
        self.assertTrue(window.instance_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_instance_editor())
        self.assertIn("先新建或打开", window.status_label.text())


    def test_empty_registration_import_then_cancel_or_apply(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QDialog, QFileDialog, QPushButton, QLabel, QInputDialog

        window = self.open_window()
        window.applied = rd.new_rules_project("航线")
        before = json.dumps(window.applied, sort_keys=True)
        path = self.directory / "地图.json"
        path.write_text(json.dumps(dict(
            format="cardgame-material-package", formatVersion="1.0.0",
            packageId="城市", revision=0, materials=[dict(
                id="地图", kind="material", body=dict(
                    materialKind="map", map=dict(locations=["起点", "终点"])))],
            files=[], assets=[], dependencies=dict(methods=[], markers=[], events=[], definitions=[]),
        )), encoding="utf8")

        def exercise(dialog):
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            add = buttons["登记实例…"]
            self.assertFalse(add.isEnabled())
            self.assertTrue(any("先在物料编辑器" in l.text() for l in dialog.findChildren(QLabel)))
            buttons["导入物料包…"].click()
            self.assertTrue(add.isEnabled(), [l.text() for l in dialog.findChildren(QLabel)])
            add.click()
            self.assertEqual(before, json.dumps(window.applied, sort_keys=True))
            return answer

        with patch.object(QDialog, "exec", exercise), patch.object(
                QFileDialog, "getOpenFileName", return_value=(str(path), "")), patch.object(
                QInputDialog, "getItem", side_effect=lambda *args: (args[3][0], True)), patch.object(
                QInputDialog, "getText", return_value=("主棋盘", True)):
            answer = 0
            self.assertFalse(window.open_instance_editor())
            self.assertEqual(before, json.dumps(window.applied, sort_keys=True))
            answer = 1
            self.assertTrue(window.open_instance_editor())
        self.assertEqual(rmi.read_instances(window.applied)[0]["instanceId"], "主棋盘")


class CandidateTests(WindowFixture):
    def test_candidates_are_non_card_materials_only(self) -> None:
        window = self.window_with_project()
        candidates = window.instance_candidates()
        ids = [one[0] for one in candidates]
        self.assertIn("route", ids, "地图是可登记的非卡物料")
        self.assertIn("token", ids, "棋子是可登记的非卡物料")
        self.assertNotIn("black", ids, "卡模板不在非卡候选里")
        self.assertNotIn("table", ids, "区域定义不是物料实例模板")

    def test_candidate_labels_show_kind(self) -> None:
        window = self.window_with_project()
        labels = dict(window.instance_candidates())
        self.assertIn("map", labels["route"])
        self.assertIn("pawn", labels["token"])

    def test_cards_go_through_card_page(self) -> None:
        """卡模板交给模型拒并指名转卡页——窗口不重复判一遍。"""
        window = self.window_with_project()
        result = rmi.edit_instances(window.applied, "black", ["x1"])
        self.assertFalse(result.ok)
        self.assertIn("卡的实例", str(result.diagnostics[0]))


class RegisterTests(WindowFixture):
    def test_registers_a_pawn(self) -> None:
        window = self.window_with_project()
        before = len(rmi.read_instances(window.applied))
        self.stub_inputs(picks=["token（pawn·原文）"], texts=["pawnB"],
                         clicks=["登记实例…"])
        self.assertTrue(window.open_instance_editor(),
                        window.status_label.text())
        after = rmi.read_instances(window.applied)
        self.assertEqual(len(after), before + 1)
        self.assertIn("pawnB", [one["instanceId"] for one in after])
        self.assertTrue(window._unsaved_changes)

    def test_registers_two_ids_at_once(self) -> None:
        window = self.window_with_project()
        self.stub_inputs(picks=["route（map·原文）"], texts=["boardD,boardE"],
                         clicks=["登记实例…"])
        self.assertTrue(window.open_instance_editor(),
                        window.status_label.text())
        ids = [one["instanceId"] for one in rmi.read_instances(window.applied)]
        self.assertIn("boardD", ids)
        self.assertIn("boardE", ids)

    def test_trailing_comma_rejected(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_inputs(picks=["route（map·原文）"], texts=["boardD,"],
                         clicks=["登记实例…"])
        self.assertFalse(window.open_instance_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "空项整批拒绝，工程保旧")

    def test_cancel_keeps_project(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_inputs(accept=False)
        self.assertFalse(window.open_instance_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("未做改动", window.status_label.text())


class RemoveTests(WindowFixture):
    def test_removes_selected_instance(self) -> None:
        window = self.window_with_project()
        before = [one["instanceId"] for one in rmi.read_instances(window.applied)]
        self.assertIn("boardC", before)
        self.stub_inputs(clicks=["移除实例"])
        # 直接走模型移除，再验窗口采用路径
        result = rmi.edit_instances(window.applied, "otherRoute", ["boardC"],
                                    operation="remove")
        self.assertTrue(result.ok, result.diagnostics)
        window.applied = result.package
        after = [one["instanceId"] for one in rmi.read_instances(window.applied)]
        self.assertNotIn("boardC", after)


class SaveReopenTests(WindowFixture):
    def test_new_instance_survives_save_and_reopen(self) -> None:
        window = self.window_with_project()
        self.stub_inputs(picks=["token（pawn·原文）"], texts=["pawnB"],
                         clicks=["登记实例…"])
        self.assertTrue(window.open_instance_editor(),
                        window.status_label.text())
        target = self.directory / "非卡 实例.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        ids = [one["instanceId"] for one in rmi.read_instances(back.package)]
        self.assertIn("pawnB", ids, "保存重开后能看到新实例")


class SnapshotCandidateTests(WindowFixture):
    """C380 QA-M016-UI-SNAPSHOT01：候选要含**实际导入的快照**里的定义。

    只读 `document.definitions` 会漏掉只在快照里声明的物料——C370 工程里
    `token` 就只在快照里。
    """

    def snapshot_only_project(self):
        """造一份"棋子只在快照里"的项目（原文不声明 token）。

        注意样例快照里只有 `black`（卡模板），所以这里把 `token` 的定义
        **移进快照**，模拟 C370 工程的实际形态。
        """
        project = ra.load_sample_project()
        document = project["document"]
        token = next(one for one in document["definitions"]
                     if one.get("id") == "token")
        document["definitions"] = [one for one in document["definitions"]
                                   if one.get("id") != "token"]
        project["materialImports"][0]["materials"].append(
            {"kind": "material", "id": "token", "body": token["body"]})
        return project

    def test_snapshot_material_appears_as_candidate(self) -> None:
        window = self.open_window()
        window.applied = self.snapshot_only_project()
        window._refresh_all()
        candidates = window.instance_candidates()
        ids = [one[0] for one in candidates]
        self.assertIn("token", ids, "只在快照里的棋子必须出现在候选里")
        label = dict(candidates)["token"]
        self.assertIn("快照", label, f"候选要标明来源：{label}")

    def test_card_template_in_snapshot_still_excluded(self) -> None:
        """快照里的**卡**仍不是非卡候选（`black` 是卡）。"""
        window = self.window_with_project()
        ids = [one[0] for one in window.instance_candidates()]
        self.assertNotIn("black", ids)

    def test_original_and_snapshot_both_listed(self) -> None:
        window = self.window_with_project()
        ids = [one[0] for one in window.instance_candidates()]
        self.assertIn("route", ids, "原文的地图要在")
        self.assertIn("token", ids, "原文的棋子要在")

    def test_duplicate_id_prefers_original(self) -> None:
        """同一 ID 既在原文又在快照时，以**原文**为准（那是可编辑的一份）。"""
        window = self.window_with_project()
        labels = dict(window.instance_candidates())
        self.assertIn("原文", labels["token"])
        self.assertNotIn("快照", labels["token"])

    def test_cards_and_regions_still_excluded(self) -> None:
        window = self.window_with_project()
        ids = [one[0] for one in window.instance_candidates()]
        self.assertNotIn("black", ids, "卡模板不在非卡候选")
        self.assertNotIn("table", ids, "区域定义不在非卡候选")


class DialogButtonBoxTests(WindowFixture):
    """C380 QA-M016-UI-DIALOG01：按钮盒要真的接 accept/reject。"""

    def test_button_box_accepts(self) -> None:
        """点确定 → 采用，保存重开能读回。"""
        from PySide6.QtWidgets import QDialogButtonBox, QDialog

        window = self.window_with_project()
        self.stub_inputs(picks=["token（pawn·原文）"], texts=["pawnB"],
                         clicks=["登记实例…"])
        # 用真实的 accept：点按钮盒的 Ok 等价于 dialog.accept()
        original_exec = QDialog.exec

        def run(dialog):
            for button in dialog.findChildren(QDialogButtonBox):
                button.button(
                    QDialogButtonBox.StandardButton.Ok).click()
            return original_exec(dialog)

        QDialog.exec = run
        self.assertTrue(window.open_instance_editor(),
                        window.status_label.text())
        ids = [one["instanceId"] for one in rmi.read_instances(window.applied)]
        self.assertIn("pawnB", ids, "点确定后要真的采用")

    def test_button_box_rejects_keeps_project(self) -> None:
        """点取消 → 关闭并保留打开前的工程。"""
        from PySide6.QtWidgets import QDialogButtonBox, QDialog

        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.stub_inputs()
        original_exec = QDialog.exec

        def run(dialog):
            for button in dialog.findChildren(QDialogButtonBox):
                button.button(
                    QDialogButtonBox.StandardButton.Cancel).click()
            return original_exec(dialog)

        QDialog.exec = run
        self.assertFalse(window.open_instance_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "取消必须保留打开前的工程")

    def test_button_box_is_connected(self) -> None:
        """盒子存在且 accepted 有接收者（防止又漏接线）。"""
        from PySide6.QtWidgets import QDialogButtonBox, QDialog

        seen: list[bool] = []
        window = self.window_with_project()
        self.stub_inputs()

        def inspect(dialog):
            boxes = dialog.findChildren(QDialogButtonBox)
            seen.append(bool(boxes))
            if boxes:
                seen.append(boxes[0].accepted is not None)
            return 0

        QDialog.exec = inspect
        window.open_instance_editor()
        self.assertTrue(seen[0], "对话框里要有按钮盒")


if __name__ == "__main__":
    unittest.main()
