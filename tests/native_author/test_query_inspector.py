"""E03a: run the native inspector against actual compiled author sessions."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from native_author.rules_assembly import compile_project
from region_event_session import RegionEventSessionManager
from rules_v1.runtime.input_request import InputRequest

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError as error:
    QApplication = None
    QT_ERROR = str(error)
else:
    from native_author.query_inspector import QueryInspectorDialog

    QT_ERROR = ""


_FIXTURE = (Path(__file__).resolve().parents[2]
            / "reports/codex/initial-demo/lg1/c/l0/甲出牌.json")


def _session_project(basis, version, *, field_owner="H", conflict=False):
    project = json.loads(_FIXTURE.read_bytes())
    doc = project["document"]
    doc.update(schemaVersion=version, semanticVersion=version)
    if basis is None:
        return project
    if field_owner != "H":
        doc["definitions"].append({"kind": "region", "id": field_owner, "fields": ["members"]})
    nodes = [
        {"id": "members", "kind": "read", "type": {"type": "bounded_set", "itemType": "text"},
         "readFrom": field_owner, "readField": "members"},
        {"id": "total", "kind": "tool", "type": {"type": "integer"}, "tool": "count",
         "args": [{"from": "members"}]},
        {"id": "hasCard", "kind": "tool", "type": {"type": "bool"}, "tool": "gt",
         "args": [{"from": "total"}, {"literal": {"type": "integer", "value": 0}}]},
    ]
    exits = [{"id": "go", "flow": "S", "state": "S_wait",
              "target": "S_done", "condition": "hasCard"}]
    if basis == "committed_state":
        exits.append({**exits[0], "id": "return", "state": "S_done", "target": "S_wait"})
        if conflict:
            exits.append({**exits[0], "id": "competing", "target": "S_wait"})
    if basis == "locked_input":
        doc["definitions"][0]["fields"] = ["answer"]
        doc["flows"][0]["inputRounds"] = [
            {"id": "decide", "stateId": "S_wait", "participantRefs": ["甲"], "mode": "all"},
        ]
        nodes = [{"id": "hasCard", "kind": "read", "type": {"type": "bool"},
                  "readFrom": "甲", "readField": "answer"}]
    doc["queries"] = [
        {"id": "queryWithoutExit", "expression": {"basis": "committed_state", "nodes": [],
                                                  "exits": []}},
        {"id": "hasCardQuery", "expression": {"basis": basis, "nodes": nodes, "exits": exits}},
    ]
    return project


def _state_snapshot(session):
    rt = session.runtime
    round_ = rt.input_round
    rng = rt.rng.getstate() if hasattr(rt.rng, "getstate") else rt.rng
    return deepcopy((
        rt.state, rt.revision, rt.flow_states, rt.flow_instance_ids, rt.flow_instance_seq,
        rt.region_records, rt.region_record_seq, rt.draw_records, rng, rt.receipts,
        rt.submission_results, rt.executed_requests, rt.reply_snapshots, rt.input_binding,
        rt.input_sealed, rt.sealed_values, None if round_ is None else round_.responses,
        None if round_ is None else round_.locked, session.port.pending_events, session.port.trace,
    ))


@unittest.skipUnless(QApplication, "Qt DLL unavailable: " + QT_ERROR)
class QueryInspectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open_session(self, basis, version="0.2.11", **options):
        compiled = compile_project(_session_project(basis, version, **options))
        self.assertTrue(compiled.ok, compiled.diagnostics)
        manager = RegionEventSessionManager()
        response = manager.open({"package": compiled.document, "planSource": "author",
                                 "entries": [{"eventId": "play"}]})
        self.assertTrue(response["ok"], response)
        return manager.sessions[response["sessionId"]]

    def dialog(self, session):
        dialog = QueryInspectorDialog(session)
        dialog.resize(395, 440)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def choose(self, combo, key):
        index = combo.findData(key)
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)

    def read_result(self, dialog):
        before = _state_snapshot(dialog.session)
        self.assertTrue(dialog.run.isEnabled(), dialog.notice.text())
        dialog.run.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(dialog.run, Qt.Key.Key_Space)
        self.assertEqual(_state_snapshot(dialog.session), before)
        self.assertTrue(dialog.output.isReadOnly())
        return dialog.output.toPlainText()

    def commit_play(self, session):
        trace = session.port.step()
        self.assertIsNone(trace.diagnostic, trace)
        self.assertEqual(session.runtime.state.member_index(), {"C9": "D"})
        self.assertEqual(session.runtime.flow_states, {"S": "S_done"})

    def test_plan_steps_do_not_include_flow_control_or_modify_match(self):
        for version in ("0.2.11", "0.2.12"):
            with self.subTest(version=version):
                session = self.open_session("plan_state", version)
                dialog = self.dialog(session)
                self.assertEqual(dialog.graph.count(), 1)
                self.assertEqual(dialog.graph.currentText(), "查询 · hasCardQuery")
                self.assertEqual(dialog.event.currentData(), "play")
                self.assertEqual(dialog.segment.currentData(), "result")
                self.assertEqual(dialog.position.maximum(), 1)
                self.assertIn("目标状态：S_done", self.read_result(dialog))
                dialog.position.setValue(1)
                self.assertEqual(dialog.output.toPlainText(), "")
                self.assertIn("出口条件均未满足", self.read_result(dialog))
                self.choose(dialog.segment, "payment")
                self.assertEqual(dialog.position.maximum(), 0)
                self.assertIn("候选出口：go", self.read_result(dialog))
                self.assertEqual(session.runtime.state.member_index(), {"C9": "H"})
                self.assertEqual(session.runtime.region_records, ())
                dialog.close()
                self.commit_play(session)
                after = self.dialog(session)
                self.assertFalse(after.run.isEnabled())
                self.assertIn("没有可试算", after.notice.text())

    def test_history_uses_the_real_record_before_and_after_the_transfer(self):
        session = self.open_session("history", "0.2.12")
        initial = self.dialog(session)
        self.assertFalse(initial.run.isEnabled())
        self.assertIn("暂无已提交", initial.notice.text())
        initial.close()
        self.commit_play(session)
        dialog = self.dialog(session)
        record = session.runtime.region_records[0]
        self.assertEqual(dialog.record.currentData(), record.id)
        self.assertIn("play", dialog.record.currentText())
        self.assertIn("候选出口：go", self.read_result(dialog))
        self.choose(dialog.side, "after")
        self.assertIn("出口条件均未满足", self.read_result(dialog))

    def test_history_missing_region_and_candidate_conflict_have_diagnostics(self):
        session = self.open_session("history", field_owner="Unaffected")
        self.commit_play(session)
        dialog = self.dialog(session)
        self.assertIn("Unaffected.members", self.read_result(dialog))
        self.assertIn("试算失败", dialog.output.toPlainText())
        dialog.close()
        session = self.open_session("committed_state", conflict=True)
        dialog = self.dialog(session)
        output = self.read_result(dialog)
        self.assertIn("冲突", output)
        self.assertIn("go", output)
        self.assertIn("competing", output)

    def test_frozen_scope_remains_on_original_state_after_closing_and_committing(self):
        session = self.open_session("committed_state")
        dialog = self.dialog(session)
        prior = _state_snapshot(session)
        QTest.mouseClick(dialog.capture, Qt.MouseButton.LeftButton)
        self.assertIn("候选出口：go", dialog.output.toPlainText())
        self.assertEqual(dialog.source.currentData(), "frozen")
        self.assertEqual(dialog.frozen.revision, session.runtime.revision)
        self.assertEqual(_state_snapshot(session), prior)
        dialog.close()
        self.commit_play(session)
        after = self.dialog(session)
        self.assertIn("S_done", after.scope.currentText())
        self.assertIn("出口条件均未满足", self.read_result(after))
        self.choose(after.source, "frozen")
        self.assertIn("S#1", after.scope.currentText())
        self.assertIn("候选出口：go", self.read_result(after))
        other = self.dialog(self.open_session("committed_state"))
        self.assertEqual(other.source.findData("frozen"), -1)

    def test_locked_graph_waits_until_a_real_current_round_is_sealed(self):
        session = self.open_session("locked_input")
        rt = session.runtime
        pending = self.dialog(session)
        self.assertFalse(pending.run.isEnabled())
        self.assertIn("尚无已锁定", pending.notice.text())
        pending.close()
        round_ = rt.bind_input_round("S")
        reply = rt.submit_input(InputRequest(
            requestId="answer", matchId=rt.state.match_id, flowId="S", stateId="S_wait",
            roundId=round_.round_id, roundGeneration=round_.view_generation,
            player="甲", payload={"answer": True},
        ))
        self.assertEqual(reply.status, "accepted")
        self.assertFalse(reply.sealed)
        received = self.dialog(session)
        self.assertFalse(received.run.isEnabled())
        self.assertFalse(rt.input_sealed)
        received.close()
        self.assertEqual(rt.seal_input_round(), {"甲": {"answer": True}})
        ready = self.dialog(session)
        self.assertIn("候选出口：go", self.read_result(ready))
        ready.close()
        self.commit_play(session)
        expired = self.dialog(session)
        self.assertFalse(expired.run.isEnabled())
        self.assertIn("尚无已锁定", expired.notice.text())

    def test_workspace_opens_current_session_and_refuses_stale_generation(self):
        from native_author.rules_window import RulesWindow

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inspector.project.json"
            project = _session_project("committed_state", "0.2.12")
            path.write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
            window = RulesWindow(str(path))
            self.addCleanup(window.close)
            window.show()
            window.navigation["运行调试"].click()
            if window.debug_event_box.findText("play") < 0:
                window.debug_button.click()
            window.debug_event_box.setCurrentText("play")
            window.debug_button.click()
            self.assertTrue(window._debug_attempt.ok, window.status_label.text())

            errors = []

            def read_modal():
                dialog = QApplication.activeModalWidget()
                try:
                    self.assertIsInstance(dialog, QueryInspectorDialog)
                    self.assertIn("候选出口：go", self.read_result(dialog))
                except Exception as error:
                    errors.append(error)
                finally:
                    if dialog is not None:
                        dialog.reject()

            QTimer.singleShot(0, read_modal)
            window.query_inspector_button.click()
            if errors:
                raise errors[0]
            window._debug_session.generation = "stale-for-test"
            window.query_inspector_button.click()
            self.assertIn("重新编译并开局", window.status_label.text())
            self.assertEqual(window.applied, project)

    def test_empty_compiled_session_explains_why_preview_is_unavailable(self):
        dialog = self.dialog(self.open_session(None))
        self.assertEqual(dialog.graph.count(), 0)
        self.assertFalse(dialog.run.isEnabled())
        self.assertIn("没有带出口", dialog.notice.text())


if __name__ == "__main__":
    unittest.main()

