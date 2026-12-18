"""Native author entry points for target groups, repeat votes and stage targets."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from python.native_author.rules_assembly import compile_project
from python.native_author.rules_document import empty_rules_project
from python.native_author.rules_window import RulesWindow
from python.native_author.secret_role_dialog import FactionDialog, RolePhaseDialog, SecretRoleDialog

from .test_free_roles import free_project, legacy


class RoleOutcomeEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_target_group_wins_are_editable_and_keep_renamed_role_references(self):
        project = empty_rules_project(free_project())
        editor = SecretRoleDialog(project, section="ending")
        self.addCleanup(editor.deleteLater)
        editor.factions.list.setCurrentRow(2)

        def edit_groups(box):
            self.assertTrue(box.name.isReadOnly())
            box.win.setCurrentIndex(box.win.findData("groups"))
            self.assertIn("满足一组即可", box.target_hint.text())
            self.assertFalse(box.target_groups.isHidden())
            box.accept()
            self.assertIsNone(box.value)
            self.assertIn("至少一个目标组", box.notice.text())

            def choose(group, *members):
                self.assertEqual(set(group.roles), {"seer", "hunter"})
                for identifier, checkbox in group.roles.items():
                    checkbox.setChecked(identifier in members)
                group.accept()
                self.assertEqual(set(group.value), set(members))
                return group.result()

            with patch("python.native_author.secret_role_dialog.TargetGroupDialog.exec",
                       new=lambda group: choose(group, "seer")):
                box.target_groups.add.click()

            def reject_duplicate(group):
                group.roles["seer"].setChecked(True)
                group.accept()
                self.assertIsNone(group.value)
                self.assertIn("完全相同", group.notice.text())
                group.roles["seer"].setChecked(False)
                group.roles["hunter"].setChecked(True)
                group.accept()
                return group.result()

            with patch("python.native_author.secret_role_dialog.TargetGroupDialog.exec", new=reject_duplicate):
                box.target_groups.add.click()
            self.assertEqual(box.target_groups.rows, [["seer"], ["hunter"]])
            with patch("python.native_author.secret_role_dialog.TargetGroupDialog.exec",
                       new=lambda group: choose(group, "seer", "hunter")):
                box.target_groups.change.click()
            box.target_groups.list.setCurrentRow(0)
            box.target_groups.remove.click()
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        with patch("python.native_author.secret_role_dialog.FactionDialog.exec", new=edit_groups):
            editor.factions.change.click()
        editor.accept()
        self.assertIsNotNone(editor.value, editor.notice.text())
        candidate = editor.value.package
        factions = candidate["document"]["initialSetup"]["roleRules"]["factions"]
        self.assertEqual(factions[2], {"name": "shade", "win": "groups", "targetGroups": [["seer", "hunter"]]})
        self.assertEqual(project["document"]["initialSetup"]["roleRules"]["factions"][2]["win"], "none")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "roles.json"
            window = RulesWindow()
            self.addCleanup(window.close)
            self.addCleanup(window._mark_clean)
            window._adopt_agent(candidate)
            self.assertTrue(window._save_to(path))
            self.assertTrue(window.open_project(path))
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"]["factions"], factions)

            rename = SecretRoleDialog(window.applied, section="roles")
            self.addCleanup(rename.deleteLater)
            rename.roles.list.setCurrentRow(0)

            def rename_role(box):
                box.identifier.setText("hunter")
                box.accept()
                self.assertIsNone(box.value)
                box.identifier.setText("lookout")
                box.accept()
                return box.result()

            with patch("python.native_author.secret_role_dialog.RoleDialog.exec", new=rename_role):
                rename.roles.change.click()
            rename.accept()
            self.assertIsNotNone(rename.value, rename.notice.text())
            profile = rename.value.package["document"]["initialSetup"]["roleRules"]
            self.assertEqual(profile["factions"][2]["targetGroups"], [["lookout", "hunter"]])
            self.assertEqual(profile["phases"][0]["roleId"], "lookout")

    def test_only_free_votes_offer_a_second_vote_and_explain_it(self):
        doc = free_project()
        editor = SecretRoleDialog(empty_rules_project(doc), section="phases")
        self.addCleanup(editor.deleteLater)
        editor.phases.list.setCurrentRow(1)

        def add_revote(box):
            index = box.tie.findData("revote")
            self.assertGreaterEqual(index, 0)
            self.assertEqual(box.tie.itemText(index), "全体存活玩家只对并列者再投一次")
            box.tie.setCurrentIndex(index)
            self.assertIn("最高票并列", box.effect_hint.text())
            self.assertIn("再平", box.effect_hint.text())
            box.accept()
            return box.result()

        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec", new=add_revote):
            editor.phases.change.click()
        self.assertIn("并列时全员再投一次", editor.phases.list.item(1).text())
        editor.accept()
        self.assertIsNotNone(editor.value, editor.notice.text())
        result = compile_project(editor.value.package)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(editor.value.package["document"]["initialSetup"]["roleRules"]["phases"][1]["tie"], "revote")

        saved = editor.value.package["document"]
        roles = saved["initialSetup"]["roleRules"]
        reopened = RolePhaseDialog(saved, roles["flowId"], roles["roles"], roles["phases"][1], free=True)
        self.addCleanup(reopened.deleteLater)
        self.assertEqual(reopened.tie.currentData(), "revote")
        self.assertIn("只对并列者", reopened.tie.currentText())
        reopened.accept()
        self.assertEqual(reopened.value["tie"], "revote")

        old = legacy.project()
        profile = old["initialSetup"]["roleRules"]
        old_vote = RolePhaseDialog(old, "game", profile["roles"], profile["phases"][1])
        self.addCleanup(old_vote.deleteLater)
        self.assertEqual(old_vote.tie.findData("revote"), -1)
        self.assertEqual(old_vote.tie.currentData(), "skip")

    def test_other_factions_only_and_death_trigger_guidance(self):
        doc = free_project()
        roles = doc["initialSetup"]["roleRules"]["roles"]
        existing = doc["initialSetup"]["roleRules"]["phases"][0]
        for effect, enabled, expected in (("defer", True, True), ("defer", False, None), ("inspect", True, None)):
            box = RolePhaseDialog(doc, "game", roles, existing, free=True)
            self.addCleanup(box.deleteLater)
            box.effect.setCurrentIndex(box.effect.findData("defer"))
            self.assertFalse(box.opponents_only.isHidden())
            box.opponents_only.setChecked(enabled)
            box.effect.setCurrentIndex(box.effect.findData(effect))
            self.assertEqual(box.opponents_only.isHidden(), effect != "defer")
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            self.assertEqual(box.value.get("opponentsOnly"), expected)
            self.assertEqual(box.tie.findData("revote"), -1)

        death = legacy.project()["initialSetup"]["roleRules"]["phases"][2]
        box = RolePhaseDialog(doc, "game", roles, death, free=True)
        self.addCleanup(box.deleteLater)
        self.assertIn("紧前一步", box.effect_hint.text())
        self.assertIn("保护结算之后", box.effect_hint.text())
        self.assertTrue(box.opponents_only.isHidden())

    def test_phase_list_updates_the_actual_step_a_death_trigger_responds_to(self):
        doc = free_project()
        phases = doc["initialSetup"]["roleRules"]["phases"]
        phases[1]["tie"] = "revote"
        phases.append(legacy.project()["initialSetup"]["roleRules"]["phases"][2])
        editor = SecretRoleDialog(empty_rules_project(doc), section="phases")
        self.addCleanup(editor.deleteLater)
        editor.phases.list.setCurrentRow(2)
        self.assertEqual(editor.phase_order_hint.text(), "响应上一步：day")
        editor.phases.up.click()
        self.assertIn("当前上一步：night", editor.phase_order_hint.text())
        self.assertIn("会导致出局", editor.phase_order_hint.text())
        editor.phases.up.click()
        self.assertIn("前面没有阶段", editor.phase_order_hint.text())
        editor.phases.down.click()
        editor.phases.down.click()
        self.assertEqual(editor.phase_order_hint.text(), "响应上一步：day")
        editor.phases.list.setCurrentRow(1)
        self.assertIn("在它前面新增", editor.phase_order_hint.text())
        self.assertIn("day · 并列时全员再投一次", editor.phases.list.item(1).text())

        for effect, label in (("protect", "保护目标并结算出局"), ("eliminate", "选择一席出局")):
            editor.phases.rows[0]["effect"] = effect
            editor.phases.refresh(2)
            editor.phases.up.click()
            self.assertEqual(editor.phase_order_hint.text(), f"响应上一步：night（{label}）")
            editor.phases.down.click()
            self.assertEqual(editor.phase_order_hint.text(), "响应上一步：day")

        old = SecretRoleDialog(empty_rules_project(legacy.project()), section="phases")
        self.addCleanup(old.deleteLater)
        self.assertIn("day · 同票不出局", old.phases.list.item(1).text())
