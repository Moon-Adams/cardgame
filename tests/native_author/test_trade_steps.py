"""Author and execute ordered settlements through the saved native project."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.trade_dialog import ContractDialog, TradeDialog, apply_transaction_rule
from native_author.trade_steps import SettlementStepDialog
from region_event_session import RegionEventSessionManager
from rules_v1.compiler.trade_rules import compile_trades
from tests.rules_v1.runtime.test_registration import _invocation, _setup


ACCOUNTS = dict(currency="coin", bank="bank", wallets={"alice": "alice-wallet", "bob": "bob-wallet"})
WALLETS = ("bank", "alice-wallet", "bob-wallet")


def _project(*, accounts=False, payment=()):
    doc = _setup(payment, [])
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    doc["definitions"].append(dict(kind="player", id="bob"))
    setup = doc["initialSetup"]
    setup["tableSetup"]["seats"].update(alice="east", bob="west")
    if accounts:
        doc["definitions"].extend([*(dict(kind="region", id=key) for key in WALLETS),
                                   dict(kind="material", id="coin", body={"materialKind": "resource"})])
        setup["resourceRules"] = {
            "version": "resource-rules/1",
            "resources": [dict(definitionId="coin", unit="枚", precision=0,
                               stores=[dict(region=key, kind="balance", initial=20, min=0) for key in WALLETS])],
            "conversions": [],
        }
    return empty_rules_project(doc)


def _config(steps, *, accounts=False):
    return dict(version="steps/1", lots=[], contracts=[dict(eventId="ev", action="custom", steps=steps)],
                **(ACCOUNTS if accounts else {}))


def _pay(payer, payee, amount):
    return dict(kind="pay", payer=payer, payee=payee, amount=amount)


class SettlementStepsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _open(self, project):
        manager = RegionEventSessionManager()
        opened = manager.open(dict(package=project["document"], planSource="author", entries=[dict(eventId="ev")]))
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        return manager, session_id, manager.sessions[session_id].runtime

    def test_author_change_owner_and_leave_without_accounts_or_lot(self):
        project = _project()
        form = TradeDialog(project, section="transfers")
        self.addCleanup(form.deleteLater)
        self.assertTrue(form.contracts.add.isEnabled())
        contract = ContractDialog(project["document"], {}, form)
        self.assertEqual(contract.action.currentData(), "custom")
        self.assertEqual(contract.action.count(), 1)
        owner = SettlementStepDialog({}, contract, players=list(form.wallets), regions=form.regions,
                                     has_accounts=False)
        self.assertEqual(owner.kind.findData("pay"), -1)
        owner.kind.setCurrentIndex(owner.kind.findData("owner"))
        owner.region.setCurrentIndex(owner.region.findData("R"))
        owner.owner.setCurrentIndex(owner.owner.findData("bob"))
        owner.accept()
        self.assertEqual(owner.value, dict(kind="owner", region="R", owner="bob"))
        leave = SettlementStepDialog({}, contract, players=list(form.wallets), regions=form.regions,
                                     has_accounts=False)
        leave.kind.setCurrentIndex(leave.kind.findData("leave"))
        leave.player.setCurrentIndex(leave.player.findData("alice"))
        leave.accept()

        contract.steps.rows.extend([leave.value, owner.value])
        contract.steps.refresh(1)
        contract.steps.up.click()
        contract.accept()
        form.contracts.rows.append(contract.value)
        form.accept()
        self.assertIsNotNone(form.value, form.notice.text())
        authored = form.value.package
        config = authored["document"]["initialSetup"]["tradeRules"]
        self.assertEqual(config, _config([owner.value, leave.value]))
        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "trade-project.json"
            saved = save_rules_project(authored, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = read_rules_project(path.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok, reopened.diagnostics)
            manager, session, runtime = self._open(reopened.package)
            self.assertIsNone(runtime.state.owners["region", "R"])
            result = manager.command(session, "settle", "step", {})
            self.assertEqual(result["flowStates"]["main"], "s2", result)
            self.assertEqual(runtime.state.owners["region", "R"], "bob")
            self.assertEqual(runtime.state.participation_of("alice"), "left")
            self.assertEqual(runtime.state.trade_history[0]["steps"], config["contracts"][0]["steps"])
            self.assertEqual([record["segment"] for record in result["regionCommitRecords"]], ["result"])
            manager.command(session, "settle", "step", {})
            self.assertEqual(len(runtime.state.trade_history), 1)

    def test_ordered_multi_payment_without_lot(self):
        steps = [_pay(None, "alice", 7), _pay("alice", "bob", 24), _pay("bob", None, 3)]
        applied = apply_transaction_rule(_project(accounts=True), _config(steps, accounts=True))
        self.assertTrue(applied.ok, applied.diagnostics)
        [plan] = compile_trades(applied.package["document"])
        self.assertEqual((plan["kind"], plan["action"], plan["steps"]), ("trade/1", "custom", steps))
        manager, session, runtime = self._open(applied.package)
        result = manager.command(session, "settle", "step", {})
        self.assertEqual([record["segment"] for record in result["regionCommitRecords"]], ["result"], result)
        self.assertEqual([runtime.state.region(region).balances["coin"] for region in WALLETS], [16, 3, 41])
        self.assertEqual([leg["amount"] for leg in runtime.state.trade_history[0]["legs"]], [7, 24, 3])

    def test_result_failure_rolls_back_steps_but_keeps_committed_payment_segment(self):
        prepay = _invocation("purchase", "M.CREATE_T", {"definitionId": "pawn-type", "regionId": None})
        steps = [dict(kind="owner", region="R", owner="bob"), dict(kind="leave", player="bob"),
                 _pay(None, "alice", 7), _pay("alice", "bob", 28)]
        applied = apply_transaction_rule(_project(accounts=True, payment=[prepay]), _config(steps, accounts=True))
        self.assertTrue(applied.ok, applied.diagnostics)
        manager, session, runtime = self._open(applied.package)
        result = manager.command(session, "settle", "step", {})
        self.assertEqual([record["segment"] for record in result["regionCommitRecords"]], ["payment"], result)
        self.assertEqual(runtime.state.material_instances, {"runtime-2": "pawn-type"})
        self.assertEqual([runtime.state.region(region).balances["coin"] for region in WALLETS], [20, 20, 20])
        self.assertIsNone(runtime.state.owners["region", "R"])
        self.assertNotEqual(runtime.state.participation_of("bob"), "left")
        self.assertFalse(runtime.state.trade_history)

    def test_save_validation_rejects_bad_steps_and_duplicate_event(self):
        project = _project(accounts=True)
        good = _config([_pay("alice", "bob", 1)], accounts=True)
        cases = [
            (_config([_pay("alice", "bob", 1)]), "/contracts/0/steps/0"),
            (_config([_pay("alice", "alice", 2)], accounts=True), "/contracts/0/steps/0"),
            (_config([_pay("alice", "bob", True)], accounts=True), "/contracts/0/steps/0/amount"),
            (_config([], accounts=True), "/contracts/0/steps"),
            (dict(good, contracts=good["contracts"] * 2), "/contracts/1/eventId"),
        ]
        before = deepcopy(project)
        for draft, path in cases:
            with self.subTest(path=path, draft=draft):
                rejected = apply_transaction_rule(project, draft)
                self.assertFalse(rejected.ok)
                self.assertIn(path, str(rejected.diagnostics[0]))
        self.assertEqual(project, before)


if __name__ == "__main__":
    unittest.main()
