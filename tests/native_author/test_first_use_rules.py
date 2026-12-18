"""First-use flows from a blank native rules project."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialogButtonBox, QInputDialog

from python.author_agent.creation import edit
from python.native_author.first_use_marker import create_use_marker
from python.native_author.first_use_seats import add_seats, player_count
from python.native_author.match_options_dialog import MatchOptionsDialog
from python.native_author.rules_assembly import compile_project
from python.native_author.rules_flow import edit_flow
from python.native_author.rules_window import RulesWindow
from python.native_author.secret_role_dialog import SecretRoleDialog


def blank_project():
    return edit({}, "new_project", {
        "package_id": "first-use", "name": "首次创作", "schema_version": "0.2.12",
    })


class FirstUseRulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_batch_seats_undo_redo_save_and_reopen(self):
        window = RulesWindow()
        self.addCleanup(window.close)
        self.addCleanup(window._mark_clean)
        project = blank_project()
        window._adopt_agent(project)
        with patch("python.native_author.first_use_seats.edit_seats",
                   side_effect=lambda draft, parent: add_seats(draft, 9).package):
            window.batch_seats_button.click()
        self.assertEqual(player_count(window.applied), 9)
        self.assertEqual(len(window.applied["document"]["initialSetup"]["tableSetup"]["seats"]), 9)
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(player_count(window.applied), 9)
        with TemporaryDirectory() as directory:
            target = Path(directory) / "first-use.json"
            self.assertTrue(window._save_to(target))
            self.assertTrue(window.open_project(target))
            self.assertEqual(player_count(window.applied), 9)

    def test_can_fill_missing_players_without_losing_count_range_draft(self):
        project = blank_project()
        dialog = MatchOptionsDialog(project)
        self.addCleanup(dialog.deleteLater)
        dialog.minimum.setText("9")
        dialog.maximum.setText("9")
        dialog.accept()
        self.assertIn("批量创建玩家席位", dialog.status.text())
        with patch("python.native_author.match_options_dialog.edit_seats",
                   side_effect=lambda draft, parent, suggested: add_seats(draft, suggested).package):
            dialog.add_seats_button.click()
        self.assertEqual((dialog.minimum.text(), dialog.maximum.text()), ("9", "9"))
        dialog.accept()
        self.assertEqual(player_count(dialog.candidate), 9)
        self.assertEqual(dialog.candidate["document"]["initialSetup"]["matchOptions"]["playerCount"],
                         {"min": 9, "max": 9})
        self.assertEqual(player_count(project), 0)

    def test_creating_a_use_marker_cannot_overwrite_an_existing_one(self):
        first = create_use_marker(blank_project(), "原有次数", 2)
        self.assertTrue(first.ok, first.diagnostics)
        duplicate = create_use_marker(first.package, "原有次数", 1)
        self.assertFalse(duplicate.ok)
        self.assertIn("另取名称", duplicate.diagnostics[0].message)
        marker = first.package["document"]["definitions"][0]
        self.assertEqual(marker["body"]["defaultUses"], 2)

    def test_first_role_explains_faction_step_then_returns_with_choice(self):
        dialog = SecretRoleDialog(blank_project(), section="roles")
        self.addCleanup(dialog.deleteLater)

        def create_faction(box):
            self.assertIn("新增角色", box.windowTitle())
            self.assertEqual(box.buttons.button(QDialogButtonBox.StandardButton.Ok).text(), "创建阵营并继续")
            box.name.setText("甲")
            box.accept()
            return box.result()

        def create_role(box, *, cancel=False):
            self.assertEqual(box.faction.currentData(), "甲")
            if cancel:
                box.reject()
            else:
                box.identifier.setText("成员甲")
                box.accept()
            return box.result()

        with patch("python.native_author.secret_role_dialog.FactionDialog.exec", new=create_faction):
            with patch("python.native_author.secret_role_dialog.RoleDialog.exec",
                       new=lambda box: create_role(box, cancel=True)):
                dialog.roles.add.click()
            self.assertFalse(dialog.roles.rows)
            self.assertFalse(dialog.factions.rows)
            with patch("python.native_author.secret_role_dialog.RoleDialog.exec", new=create_role):
                dialog.roles.add.click()

        self.assertEqual(dialog.roles.rows[0]["faction"], dialog.factions.rows[0]["name"])

    def test_identity_draft_can_fill_players_opening_assignment_and_destination(self):
        created = edit_flow(blank_project(), "主线", "create", states=["准备", "发放", "首轮", "结尾", "暂记", "保护", "投票"])
        self.assertTrue(created.ok, created.diagnostics)
        dialog = SecretRoleDialog(created.package, section="roles")
        self.addCleanup(dialog.deleteLater)
        dialog.factions.rows = [{"name": "甲", "win": "none"}, {"name": "乙", "win": "none"}]
        dialog.roles.rows = [{"id": "成员甲", "faction": "甲", "count": 2, "audience": "self"},
                             {"id": "成员乙", "faction": "乙", "count": 1, "audience": "self"}]
        dialog.roles.refresh()
        with patch("python.native_author.secret_role_dialog.edit_seats",
                   side_effect=lambda project, parent, suggested: add_seats(project, suggested).package):
            dialog.add_seats_button.click()
        self.assertEqual(dialog.seat_count, 3)
        self.assertIn("设置开局流程", dialog.notice.text())

        def choose_opening(box):
            box.entry.setCurrentText("发放")
            box.accept()
            self.assertIsNotNone(box.candidate, box.status.text())
            return box.result()

        with patch("python.native_author.flow_rules_dialog.FlowRulesDialog.exec", new=choose_opening):
            dialog.choose_opening_button.click()
        self.assertEqual(dialog.flow.currentData(), "主线")
        with patch.object(QInputDialog, "getText", return_value=("分配身份", True)):
            dialog.create_assignment_button.click()
        self.assertEqual(dialog.assign.currentData(), "分配身份")
        dialog.next_state.setCurrentIndex(dialog.next_state.findData("首轮"))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.notice.text())
        dialog.accept()
        self.assertIsNotNone(dialog.value, dialog.notice.text())
        setup = dialog.value.package["document"]["initialSetup"]
        self.assertEqual(setup["flowStart"]["entryState"], "发放")
        self.assertEqual(setup["roleRules"]["nextState"], "首轮")
        self.assertEqual(setup["roleRules"]["assignEventId"], "分配身份")
        self.assertEqual([row["id"] for row in setup["roleRules"]["roles"]], ["成员甲", "成员乙"])
        self.assertFalse(created.package["document"].get("events"))

        identity = dialog.value.package
        phase_dialog = SecretRoleDialog(identity, section="phases")
        self.addCleanup(phase_dialog.deleteLater)

        def prepare_phase(box, *, step, effect, cancel):
            self.assertEqual(box.effect.currentData(), "inspect")
            self.assertGreaterEqual(box.effect.findData("eliminate"), 0)
            self.assertGreaterEqual(box.effect.findData("actions"), 0)
            with patch.object(QInputDialog, "getItem", return_value=(step, True)) as choose:
                box.prepare_button.click()
            if step == "结尾":
                self.assertNotIn("首轮", choose.call_args.args[3])
            self.assertIn(step, box.source.currentText(), box.notice.text())
            self.assertEqual(box.notice.text(), "请选择谁可以选人。")
            self.assertEqual(box.role.findData("成员甲"), 1)
            box.role.setCurrentIndex(box.role.findData("成员甲"))
            box.effect.setCurrentIndex(box.effect.findData(effect))
            if cancel:
                box.reject()
            else:
                box.accept()
                self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: prepare_phase(box, step="首轮", effect="inspect", cancel=True)):
            phase_dialog.phases.add.click()
        self.assertFalse(phase_dialog.phases.rows)
        self.assertIs(phase_dialog.project, identity)
        removed = SecretRoleDialog(identity, section="phases")
        self.addCleanup(removed.deleteLater)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: prepare_phase(box, step="首轮", effect="inspect", cancel=False)):
            removed.phases.add.click()
        removed.phases.list.setCurrentRow(0)
        removed.phases.remove.click()
        removed.accept()
        self.assertEqual(removed.value.package, identity, "移除未应用阶段应同时撤回自动创建的输入、观察和事件")
        for step, effect in [("首轮", "inspect"), ("结尾", "eliminate")]:
            with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                       new=lambda box: prepare_phase(box, step=step, effect=effect, cancel=False)):
                phase_dialog.phases.add.click()
        self.assertTrue(phase_dialog.confirm.isEnabled(), phase_dialog.notice.text())
        phase_dialog.accept()
        self.assertIsNotNone(phase_dialog.value, phase_dialog.notice.text())
        setup = phase_dialog.value.package["document"]["initialSetup"]
        self.assertEqual([phase["effect"] for phase in setup["roleRules"]["phases"]], ["inspect", "eliminate"])
        self.assertEqual(len(phase_dialog.value.package["document"]["events"]), 3)
        compiled = compile_project(phase_dialog.value.package)
        self.assertTrue(compiled.ok, compiled.diagnostics)

        with_vote = SecretRoleDialog(phase_dialog.value.package, section="phases")
        self.addCleanup(with_vote.deleteLater)

        def add_vote(box):
            box.kind.setCurrentIndex(box.kind.findData("vote"))
            self.assertTrue(box.one_choice.isHidden())
            with patch.object(QInputDialog, "getItem", return_value=("投票", True)):
                box.prepare_button.click()
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec", new=add_vote):
            with_vote.phases.add.click()
        with_vote.accept()
        self.assertIsNotNone(with_vote.value, with_vote.notice.text())
        original = with_vote.value.package
        reordered = SecretRoleDialog(original, section="phases")
        self.addCleanup(reordered.deleteLater)

        def choose_use_limit(marker_box, *, name):
            self.assertEqual(marker_box.count.value(), 1)
            marker_box.name.setText(name)
            marker_box.accept()
            self.assertIsNotNone(marker_box.value, marker_box.notice.text())
            return marker_box.result()

        def add_deferred_step(box, *, step, effect, marker_name=None, cancel=False):
            box.kind.setCurrentIndex(box.kind.findData("death"))
            self.assertLess(box.effect.findData("defer"), 0)
            self.assertLess(box.effect.findData("protect"), 0)
            self.assertTrue(box.one_choice.isHidden())
            box.kind.setCurrentIndex(box.kind.findData("skill"))
            with patch.object(QInputDialog, "getItem", return_value=(step, True)):
                box.prepare_button.click()
            box.role.setCurrentIndex(box.role.findData("成员甲"))
            box.effect.setCurrentIndex(box.effect.findData(effect))
            if effect == "defer":
                box.tie.setCurrentIndex(box.tie.findData("seat"))
                self.assertIn("一起应用", box.effect_hint.text())
            else:
                self.assertIn("弃权", box.effect_hint.text())
                self.assertEqual(box.marker.accessibleName(), "每人可用次数")
                self.assertFalse(box.one_choice.isChecked())
                box.one_choice.setChecked(True)
                self.assertFalse(box.confirm.isEnabled())
                self.assertIn("组名", box.notice.text())
                box.choice_group.setEditText("  二选一  ")
                self.assertTrue(box.confirm.isEnabled(), box.notice.text())
            if marker_name:
                with patch("python.native_author.first_use_marker.UseMarkerDialog.exec",
                           new=lambda marker: choose_use_limit(marker, name=marker_name)):
                    box.limit_uses_button.click()
                self.assertEqual(box.marker.currentData(), marker_name)
                self.assertFalse(box.project["document"]["initialSetup"].get("markerRules"))
            if cancel:
                box.reject()
            else:
                box.accept()
                self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        reordered.phases.list.setCurrentRow(2)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: add_deferred_step(box, step="暂记", effect="defer")):
            reordered.insert_phase_button.click()
        self.assertFalse(reordered.confirm.isEnabled())
        self.assertIn("保护结算移到投票", reordered.notice.text())
        self.assertIn("暂记出局目标", reordered.phases.list.item(2).text())

        reordered.phases.list.setCurrentRow(3)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: add_deferred_step(box, step="保护", effect="protect",
                                                     marker_name="临时标记", cancel=True)):
            reordered.insert_phase_button.click()
        self.assertFalse(reordered.project["document"]["initialSetup"].get("markerRules"))
        self.assertEqual(len(reordered.phases.rows), 4)

        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: add_deferred_step(box, step="保护", effect="protect", marker_name="后来移除")):
            reordered.insert_phase_button.click()
        self.assertFalse(reordered.project["document"]["initialSetup"].get("markerRules"))
        reordered.phases.remove.click()
        reordered.phases.list.setCurrentRow(3)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec",
                   new=lambda box: add_deferred_step(box, step="保护", effect="protect", marker_name="保护次数")):
            reordered.insert_phase_button.click()
        self.assertTrue(reordered.confirm.isEnabled(), reordered.notice.text())
        self.assertFalse(reordered.project["document"]["initialSetup"].get("markerRules"))

        reordered.phases.list.setCurrentRow(2)
        reordered.phases.up.click()
        reordered.phases.up.click()
        self.assertFalse(reordered.confirm.isEnabled())
        reordered.phases.list.setCurrentRow(3)
        reordered.phases.up.click()
        self.assertTrue(reordered.confirm.isEnabled(), reordered.notice.text())

        def reuse_group(box):
            self.assertFalse(box.one_choice.isChecked())
            box.one_choice.setChecked(True)
            existing_group = box.choice_group.findText("二选一")
            self.assertGreaterEqual(existing_group, 0)
            box.choice_group.setCurrentIndex(existing_group)
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        reordered.phases.list.setCurrentRow(3)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec", new=reuse_group):
            reordered.phases.change.click()
        self.assertIn("每轮选一", reordered.phases.list.item(3).text())
        self.assertIn("每轮选一组名：二选一", reordered.phases.list.item(3).toolTip())
        reordered.accept()
        self.assertIsNotNone(reordered.value, reordered.notice.text())
        finished = reordered.value.package
        setup = finished["document"]["initialSetup"]
        rows = setup["roleRules"]["phases"]
        self.assertEqual([row.get("effect", "vote") for row in rows],
                         ["defer", "inspect", "protect", "eliminate", "vote"])
        self.assertEqual(rows[0]["tie"], "seat")
        self.assertEqual(rows[2]["markerDef"], "保护次数")
        self.assertEqual([row.get("choiceGroup") for row in rows], [None, None, "二选一", "二选一", None])
        self.assertEqual([row["definitionId"] for row in setup["markerRules"]["rules"]], ["保护次数"])
        self.assertFalse(original["document"]["initialSetup"].get("markerRules"))
        for phase in rows:
            self.assertNotIn("newMarker", phase)
        compiled = compile_project(finished)
        self.assertTrue(compiled.ok, compiled.diagnostics)

        clear_group = SecretRoleDialog(finished, section="phases")
        self.addCleanup(clear_group.deleteLater)

        def remove_group(box):
            self.assertTrue(box.one_choice.isChecked())
            self.assertEqual(box.choice_group.currentText(), "二选一")
            box.one_choice.setChecked(False)
            box.accept()
            self.assertIsNotNone(box.value, box.notice.text())
            return box.result()

        clear_group.phases.list.setCurrentRow(3)
        with patch("python.native_author.secret_role_dialog.RolePhaseDialog.exec", new=remove_group):
            clear_group.phases.change.click()
        clear_group.accept()
        cleared = clear_group.value.package["document"]["initialSetup"]["roleRules"]["phases"]
        self.assertNotIn("choiceGroup", cleared[3])
        self.assertEqual(cleared[2]["choiceGroup"], "二选一")
