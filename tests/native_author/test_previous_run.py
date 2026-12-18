"""M039 组 10：Qt 五种重编试玩，调用真实 Python 驱动。"""
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from native_author.legacy_samples import load_sample
from native_author.previous_run import PreviousDialog, RunInputError, build_request
from native_author.rules_assembly import _load_catalog


def sample(name):
    return load_sample(name)["document"]


class PreviousDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.catalog = _load_catalog()

    def open(self, package, mode, **options):
        dialog = PreviousDialog(package, self.catalog, **options)
        self.addCleanup(dialog.close)
        dialog.mode.setCurrentIndex(dialog.mode.findData(mode))
        dialog.show()
        self.app.processEvents()
        return dialog

    def submit(self, dialog):
        self.assertTrue(dialog.run_button.isEnabled(), dialog.status.text())
        loop = QEventLoop()
        timer = QTimer(singleShot=True, interval=10000)
        timer.timeout.connect(loop.quit)
        dialog._run_program.finished.connect(loop.quit)
        dialog.run_button.click()
        if not dialog.run_button.isEnabled():
            timer.start()
            loop.exec()
        timer.stop()
        dialog._run_program.finished.disconnect(loop.quit)
        self.assertTrue(dialog.run_button.isEnabled(), dialog.status.text())
        return dialog.last_result

    def run_result(self, dialog):
        response = self.submit(dialog)
        self.assertIsNotNone(response, dialog.status.text())
        self.assertTrue(response["ok"], response)
        self.assertIsNotNone(response["compile"]["compiled"], response)
        return response["run"]

    def test_condition_single_and_multiple_on_frozen_copy(self):
        package = sample("demo-query-multi")
        dialog = self.open(package, "condition")
        package["flows"].clear()
        dialog.pc.setText("3")
        run = self.run_result(dialog)
        self.assertEqual(run["after"], "s2")
        dialog.pc.setText("1,3,5")
        self.assertIsNone(dialog.last_result)
        self.assertEqual(dialog.result.toPlainText(), "")
        run = self.run_result(dialog)
        self.assertEqual([turn["after"] for turn in run["turns"]], ["s1", "s2", "s3"])

    def test_method_returns_receipt_and_changed_facing(self):
        dialog = self.open(sample("demo-method"), "method")
        self.assertEqual(dialog.invocation.currentData(), "flipB")
        dialog.region.setText("table")
        dialog.members.setText("a, b, c")
        run = self.run_result(dialog)
        self.assertEqual(run["invocations"][0]["status"], "accepted")
        self.assertEqual(run["beforeRegions"]["placements"]["b"]["facing"], "face_up")
        self.assertEqual(run["regions"]["placements"]["b"]["facing"], "face_down")
        dialog.members.setText("a, c")
        run = self.run_result(dialog)
        self.assertNotEqual(run["invocations"][0]["status"], "accepted")
        self.assertIn(run["invocations"][0]["status"], dialog.status.text())

    def test_field_inputs_drive_the_real_branch(self):
        dialog = self.open(sample("demo-query-multi"), "field")
        editor, _ = dialog._field_controls[("game", "pc")]
        editor.setText("1.5")
        dialog.run_button.click()
        self.assertIn("game.pc", dialog.status.text())
        self.assertIsNone(dialog.last_result)
        editor.setText("0")
        self.assertEqual(self.run_result(dialog)["after"], "s1")
        editor.setText("3")
        self.assertEqual(self.run_result(dialog)["after"], "s2")

    def test_setup_regions_empty_member_and_capacity(self):
        dialog = self.open(sample("demo-capacity-multi"), "setup")
        dialog.region.setText("tableA")
        run = self.run_result(dialog)
        self.assertEqual(run["regions"]["regions"]["tableA"]["members"], [])
        dialog.members.setText("a,b,c")
        run = self.run_result(dialog)
        self.assertEqual(run["regions"]["regions"]["tableA"]["members"], ["a", "b", "c"])
        self.assertEqual(run["invocations"], [])
        self.assertEqual(run["stepCount"], 0)
        self.assertEqual(run["before"], run["after"])
        dialog.region.setText("tableB")
        result = self.submit(dialog)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "setup")
        self.assertIn("tableB", dialog.result.toPlainText())

    def test_setup_does_not_advance_an_unconditional_flow(self):
        package = sample("demo-capacity-multi")
        condition = self.open(package, "condition")
        self.assertEqual(self.run_result(condition)["after"], "s2")
        setup = self.open(package, "setup")
        setup.region.setText("tableA")
        run = self.run_result(setup)
        self.assertEqual(run["after"], "s1")
        self.assertEqual(run["stepCount"], 0)

    def test_first_input_round_waits_until_players_have_submitted(self):
        dialog = self.open(sample("demo-input"), "input")
        waiting = self.run_result(dialog)
        self.assertEqual(waiting["before"], waiting["after"])
        self.assertEqual(waiting["inputReplies"], [])
        self.assertFalse(waiting["sealed"])
        dialog._answer_controls["p1"][1].setText("1")
        partial = self.run_result(dialog)
        self.assertEqual(partial["after"], "s1")
        self.assertEqual(len(partial["inputReplies"]), 1)
        self.assertIsNotNone(partial["waitingAt"])
        dialog._answer_controls["p2"][1].setText("2")
        complete = self.run_result(dialog)
        self.assertEqual(complete["after"], "s2")
        self.assertTrue(complete["sealed"])
        self.assertEqual([r["status"] for r in complete["inputReplies"]],
                         ["accepted", "accepted"])

    def test_editing_drafts_survive_mode_and_input_field_switches(self):
        dialog = self.open(sample("demo-query-multi"), "field")
        dialog._field_controls["game", "pc"][0].setText("3")
        dialog.mode.setCurrentIndex(dialog.mode.findData("condition"))
        dialog.mode.setCurrentIndex(dialog.mode.findData("field"))
        self.assertEqual(dialog._field_controls["game", "pc"][0].text(), "3")

        package = sample("demo-input")
        next(one for one in package["definitions"] if one["id"] == "p1")["fields"].append("other")
        dialog = self.open(package, "input")
        selector, value = dialog._answer_controls["p1"]
        value.setText("1")
        selector.setCurrentText("other")
        self.assertEqual(value.text(), "")
        value.setText("0")
        selector.setCurrentText("answer")
        self.assertEqual(value.text(), "1")
        dialog.mode.setCurrentIndex(dialog.mode.findData("condition"))
        dialog.mode.setCurrentIndex(dialog.mode.findData("input"))
        selector, value = dialog._answer_controls["p1"]
        selector.setCurrentText("other")
        self.assertEqual(value.text(), "0")

    def test_recompile_diagnostics_are_preserved(self):
        package = sample("demo-query-multi")
        package["queries"][0]["expression"]["exits"][0]["target"] = "absent"
        dialog = self.open(package, "condition")
        result = self.submit(dialog)
        self.assertIsNone(result["run"])
        diagnostic = result["compile"]["diagnostics"][0]
        self.assertIn("code", diagnostic)
        self.assertIn("source", diagnostic)
        self.assertIn("重编译未通过", dialog.status.text())
        self.assertIn(diagnostic["code"], dialog.result.toPlainText())

    def test_incompatible_modes_and_digest_mismatch(self):
        loop_package = sample("demo-input")
        dialog = self.open(loop_package, "condition")
        self.assertFalse(dialog.run_button.isEnabled())
        self.assertIn("声明了输入轮", dialog.status.text())
        loop_package["flows"][0]["cardCycle"] = {}
        dialog = self.open(loop_package, "input")
        self.assertFalse(dialog.run_button.isEnabled())
        self.assertIn("逐轮试玩", dialog.status.text())
        dialog = self.open(sample("demo-query-multi"), "condition", expected_digest="different")
        self.assertIsNone(self.submit(dialog))
        self.assertIn("返回摘要", dialog.status.text())
        self.assertEqual(dialog.result.toPlainText(), "")


class RequestTests(unittest.TestCase):
    def test_field_types_preserve_empty_text_false_and_duplicate_items(self):
        package = {"flows": [{"id": " main "}]}
        fields = [
            ("flag", {"type": "bool"}),
            ("name", {"type": "text"}),
            ("counts", {"type": "bounded_set", "itemType": "integer"}),
        ]
        package["queries"] = [{"id": "q", "expression": {
            "basis": "committed_state",
            "nodes": [
                {"id": "test", "kind": "call", "args": [{"from": name} for name, _ in fields]},
                {"id": "idle", "kind": "read", "type": {"type": "unsupported"}},
                *[{"id": name, "kind": "read", "readFrom": "obj", "readField": name,
                   "type": kind} for name, kind in fields],
            ],
            "exits": [{"flow": " main ", "condition": "test"}],
        }}]
        raw = {("obj", "flag"): "false", ("obj", "name"): "", ("obj", "counts"): "[0,0]"}
        result = build_request(package, {}, " main ", "field", field_inputs=raw)
        self.assertEqual(result["values"], {"obj": {"flag": False, "name": "", "counts": [0, 0]}})
        bad = deepcopy(raw)
        bad["obj", "counts"] = "[false]"
        with self.assertRaisesRegex(RunInputError, "obj.counts"):
            build_request(package, {}, " main ", "field", field_inputs=bad)

