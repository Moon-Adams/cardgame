"""Exercise scoped Qt authoring without overwriting adjacent rule sections."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QInputDialog

from native_author.rules_document import empty_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from native_author.secret_role_dialog import RoleDialog, RolePhaseDialog, SecretRoleDialog, show_secret_role_editor
from native_author.trade_dialog import ContractDialog, LotDialog, TradeDialog, show_trade_editor
from region_event_session import RegionEventSessionManager
from tests.native_author import test_role_rules
from tests.rules_v1.runtime.test_registration import _setup
from tests.rules_v1.runtime.test_role_rules import open_match, project as role_project


def _trade_project():
    doc = _setup([], [])
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    accounts = ("bank", "alice-wallet", "spare-wallet", "bob-wallet")
    doc["definitions"].extend([
        *(dict(kind="region", id=region) for region in accounts),
        dict(kind="player", id="bob"),
        dict(kind="material", id="coin", body=dict(materialKind="resource")),
    ])
    setup = doc["initialSetup"]
    setup["tableSetup"]["seats"].update(alice="east", bob="west")
    setup["resourceRules"] = {
        "version": "resource-rules/1",
        "resources": [dict(definitionId="coin", unit="枚", precision=0,
                           stores=[dict(region=region, kind="balance", initial=20, min=0) for region in accounts])],
        "conversions": [],
    }
    return doc


class EconomyPartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.accessibleName() or button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def choose(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, str(value))
        combo.setCurrentIndex(index)

    def modal(self, dialog_class, open_dialog, edit, *, apply=True):
        failures = []

        def interact():
            form = self.app.activeModalWidget()
            try:
                self.assertIsInstance(form, dialog_class)
                form.resize(465, 530)
                edit(form)
                if apply:
                    buttons = form.findChild(QDialogButtonBox) if isinstance(form, QInputDialog) else form.buttons
                    self.click(buttons.button(QDialogButtonBox.StandardButton.Ok))
                    if form.isVisible():
                        self.fail(form.notice.text() if hasattr(form, "notice") else "对话框未关闭")
                elif form.isVisible():
                    form.reject()
            except BaseException as error:
                failures.append(error)
                if form is not None:
                    form.reject()

        QTimer.singleShot(0, interact)
        result = open_dialog()
        if failures:
            raise failures[0]
        return result

    def action_button(self, form, text):
        return next(button for button in form.buttons.buttons() if button.text() == text)

    def open_window(self, path, document=None):
        if document is not None:
            saved = save_rules_project(empty_rules_project(document), path)
            self.assertTrue(saved.ok, saved.diagnostics)
        window = RulesWindow()
        window.show()
        def close():
            window._discard_confirmed = True
            window.close()

        self.addCleanup(close)
        self.assertTrue(window.open_project(path))
        return window

    def test_trade_can_start_with_ownership_then_resume_scoped_edits(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "trade.json"
            window = self.open_window(path, _trade_project())

            def without_accounts(form):
                self.assertTrue(form.contracts.isVisible())
                self.assertFalse(form.currency.isVisible())
                self.assertTrue(form.contracts.add.isEnabled())
                def choices(dialog):
                    self.assertGreaterEqual(dialog.action.findData("custom"), 0)
                    self.assertEqual(dialog.action.findData("sale"), -1)
                self.modal(ContractDialog, lambda: self.click(form.contracts.add), choices, apply=False)

            self.assertFalse(self.modal(TradeDialog, lambda: show_trade_editor(window, "transfers"), without_accounts,
                                        apply=False))

            def add_lot(form):
                self.assertTrue(form.lots.isVisible())
                self.assertFalse(form.currency.isVisible())
                self.assertFalse(form.contracts.isVisible())

                def edit(lot):
                    self.choose(lot.location, "R")
                    self.choose(lot.owner, "alice")
                    lot.inputs["base"].setText("4")

                self.modal(LotDialog, lambda: self.click(form.lots.add), edit)

            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "ownership"), add_lot))
            setup = window.applied["document"]["initialSetup"]
            self.assertEqual(setup["tradeRules"]["version"], "ownership/1")
            self.assertNotIn("bank", setup["tradeRules"])
            self.assertIn(dict(kind="region", id="R", owner="alice", controllers=[]),
                          setup["tableSetup"]["relations"])
            self.assertTrue(window.save_project())
            window = self.open_window(path)

            def accounts(form, wallet):
                self.assertTrue(form.currency.isVisible())
                self.assertFalse(form.lots.isVisible())
                self.assertFalse(form.contracts.isVisible())
                self.choose(form.currency, "coin")
                self.choose(form.bank, "bank")
                self.choose(form.wallets["alice"], wallet)
                self.choose(form.wallets["bob"], "bob-wallet")

            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "accounts"),
                                       lambda form: accounts(form, "alice-wallet")))
            prepared = deepcopy(window.applied["document"]["initialSetup"]["tradeRules"])
            self.assertEqual(prepared["version"], "accounts/1")
            self.assertEqual(prepared["lots"], setup["tradeRules"]["lots"])

            def add_contract(form):
                self.assertTrue(form.contracts.isVisible())
                self.assertFalse(form.lots.isVisible())

                def edit(contract):
                    self.choose(contract.event, "ev")
                    self.choose(contract.action, "sale")
                    self.choose(contract.actor, "bob")
                    contract.price.setText("3")
                    self.modal(QInputDialog, lambda: self.click(contract.order.add),
                               lambda pick: pick.findChild(QComboBox).setCurrentText("R"))

                self.modal(ContractDialog, lambda: self.click(form.contracts.add), edit)

            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "transfers"), add_contract))
            expected = window.applied["document"]["initialSetup"]["tradeRules"]
            self.assertNotIn("version", expected)
            self.assertEqual(expected["contracts"], [dict(eventId="ev", action="sale", actor="bob", regions=["R"], price=3)])
            self.assertEqual(expected["lots"], prepared["lots"])

            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "accounts"),
                                       lambda form: accounts(form, "spare-wallet")))
            self.assertTrue(window.save_project())
            window = self.open_window(path)
            actual = window.applied["document"]["initialSetup"]["tradeRules"]
            self.assertEqual(actual, dict(expected, wallets={"alice": "spare-wallet", "bob": "bob-wallet"}))
            manager = RegionEventSessionManager()
            opened = manager.open(dict(package=window.applied["document"], planSource="author",
                                       entries=[dict(eventId="ev")]))
            self.assertTrue(opened["ok"], opened)
            session = manager.sessions[opened["sessionId"]]
            step = session.port.step()
            self.assertFalse(step.diagnostic, step.diagnostic)
            board = session.runtime.state
            self.assertEqual(board.owners["region", "R"], "bob")
            self.assertEqual(board.region("bob-wallet").balances["coin"], 17)
            self.assertEqual(board.region("spare-wallet").balances["coin"], 23)

            def reject_removing_linked_lot(form):
                form.lots.list.setCurrentRow(0)
                self.click(form.lots.remove)
                self.click(form.buttons.button(QDialogButtonBox.StandardButton.Ok))
                self.assertTrue(form.isVisible())
                self.assertIn("lots", form.notice.text())
                self.assertEqual(window.applied["document"]["initialSetup"]["tradeRules"], actual)

            self.assertFalse(self.modal(TradeDialog, lambda: show_trade_editor(window, "ownership"),
                                        reject_removing_linked_lot, apply=False))

            def remove_contract(form):
                form.contracts.list.setCurrentRow(0)
                self.click(form.contracts.remove)

            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "transfers"), remove_contract))
            self.assertTrue(self.modal(TradeDialog, lambda: show_trade_editor(window, "accounts"),
                                       lambda form: self.click(self.action_button(form, "解除账户绑定")), apply=False))
            self.assertEqual(window.applied["document"]["initialSetup"]["tradeRules"],
                             dict(version="ownership/1", lots=expected["lots"], contracts=[]))


    def test_roles_start_with_assignment_then_add_skills_vote_and_ending(self):
        doc = role_project()
        expected = doc["initialSetup"].pop("roleRules")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "roles.json"
            window = self.open_window(path, doc)

            def add_roles(form):
                self.choose(form.mode, "legacy")
                self.assertTrue(form.roles.isVisible())
                self.assertTrue(form.next_state.isVisible())
                self.assertFalse(form.phases.isVisible())
                self.assertFalse(form.win.isVisible())
                self.choose(form.flow, "game")
                self.choose(form.assign, "assign")
                self.choose(form.next_state, "day")
                form.majority.setText("village")
                form.opposition.setText("shade")
                for role in expected["roles"]:
                    self.modal(RoleDialog, lambda: self.click(form.roles.add),
                               lambda child: test_role_rules.RoleEditorTests.configure_role(self, child, role))

            self.assertTrue(self.modal(SecretRoleDialog, lambda: show_secret_role_editor(window, "roles"), add_roles))
            profile = window.applied["document"]["initialSetup"]["roleRules"]
            self.assertEqual(profile, dict(expected, version="assignment/1", phases=[], nextState="day"))
            self.assertTrue(window.save_project())
            window = self.open_window(path)
            manager, session = open_match(window.applied["document"])
            assigned = manager.schedule_command(session.session_id, "assign-roles", "run")
            self.assertTrue(assigned["ok"], assigned)
            self.assertEqual(session.runtime.flow_states["game"], "day")

            def add_skill(form):
                def set_skill(child):
                    self.assertEqual(child.kind.count(), 1)
                    test_role_rules.RoleEditorTests.configure_phase(self, child, expected["phases"][0])

                self.modal(RolePhaseDialog, lambda: self.click(form.skills.add), set_skill)
                self.assertFalse(form.next_state.isVisible())

            self.assertTrue(self.modal(SecretRoleDialog, lambda: show_secret_role_editor(window, "roles"), add_skill))
            profile = window.applied["document"]["initialSetup"]["roleRules"]
            self.assertEqual(profile, dict(expected, version="stages/1", phases=expected["phases"][:1]))

            def add_phases(form):
                self.assertTrue(form.phases.isVisible())
                self.assertFalse(form.roles.isVisible())
                for row in expected["phases"][1:]:
                    self.modal(RolePhaseDialog, lambda: self.click(form.phases.add),
                               lambda child: test_role_rules.RoleEditorTests.configure_phase(self, child, row))

            self.assertTrue(self.modal(SecretRoleDialog, lambda: show_secret_role_editor(window, "phases"), add_phases))
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"], expected)

            def edit_ending(form):
                self.assertTrue(form.win.isVisible())
                self.assertFalse(form.roles.isVisible())
                self.assertFalse(form.phases.isVisible())
                self.choose(form.win, "parity")
                form.reveal.setChecked(True)

            self.assertTrue(self.modal(SecretRoleDialog, lambda: show_secret_role_editor(window, "ending"), edit_ending))
            self.assertTrue(window.save_project())
            window = self.open_window(path)
            self.assertEqual(window.applied["document"]["initialSetup"]["roleRules"],
                             dict(expected, oppositionWin="parity", revealOnDeath=True))

            self.assertTrue(self.modal(SecretRoleDialog, lambda: show_secret_role_editor(window, "roles"),
                                       lambda form: self.click(self.action_button(form, "移除身份与全部阶段")),
                                       apply=False))
            self.assertNotIn("roleRules", window.applied["document"]["initialSetup"])
