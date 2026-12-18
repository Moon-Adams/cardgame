"""Native author fields, versioned tools and saved real exit outcomes."""
from copy import deepcopy
from pathlib import Path
import os
import tempfile
import unittest

from compile_run_driver import build_package
from native_author import rules_document as rd
from native_author import typed_expression as te
from rules_v1.compiler import compile_package
from rules_v1.model.instance import MatchState
from rules_v1.runtime.match_runtime import MatchRuntime


def project(version="0.2.11"):
    return {
        "format": "cardgame-rules-project",
        "formatVersion": "1.0.0",
        "materialImports": [],
        "document": {
            "schemaVersion": version,
            "semanticVersion": version,
            "packageId": "typed-exit-test",
            "revision": 1,
            "definitions": [{"kind": "real_state", "id": "game", "fields": ["one", "two"]}],
            "flows": [{"id": "main", "states": ["start", "first", "second"]}],
            "queries": [{"id": "gate", "expression": {"basis": "committed_state", "nodes": []}}],
        },
    }


def graph(candidate):
    return candidate["document"]["queries"][0]["expression"]


def constant(identifier, kind, value):
    return {"id": identifier, "kind": "constant", "type": {"type": kind},
            "literal": {"type": kind, "value": value}}


class TypedCandidateTests(unittest.TestCase):
    def test_versioned_tools_only_offer_registered_production_handlers(self):
        old_tools = te.available_tools(project("0.2.0"))
        for version in ("0.2.1", "0.2.9", "0.2.11"):
            with self.subTest(version=version):
                tools = te.available_tools(project(version))
                self.assertIn("consecutive_numeric", tools)
                self.assertEqual(tools["consecutive_numeric"]["params"], ("values", "step"))
                self.assertTrue({"eq", "all", "min", "max", "count"}.issubset(tools))
                added = {"sum", "if", "present", "add", "sub", "mul", "div"}
                self.assertEqual(set(tools) & added, added if version == "0.2.11" else set())
        self.assertNotIn("consecutive_numeric", old_tools)
        self.assertEqual(te.available_tools(project("0.2.10")), {})

    def test_committed_candidate_excludes_hidden_card_instance(self):
        source = project()
        source["document"]["definitions"].append({
            "kind": "material", "id": "black",
            "body": {"cardAttributes": {"rank": {"type": "integer"}}},
        })
        source["document"]["initialSetup"] = {"cards": [{"id": "secret", "definitionId": "black"}]}
        choices = te.read_choices(source, graph(source))
        self.assertEqual([(choice.source, choice.field) for choice in choices],
                         [("game", "one"), ("game", "two")])


class TypedQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _form(self, button, operate):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialogButtonBox, QLabel
        completed = []

        def interact():
            dialog = self.app.activeModalWidget()
            try:
                ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
                operate(dialog, ok)
                self.assertFalse(dialog.isVisible(), dialog.findChild(QLabel, "expressionError").text())
                completed.append(True)
            except BaseException as error:
                completed.append(error)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, interact)
        button.click()
        self.assertEqual(completed, [True])

    def _fields(self, dialog, values):
        from PySide6.QtWidgets import QComboBox, QLineEdit
        from native_author.typed_expression_dialog import pick
        for key, value in values.items():
            combo = dialog.findChild(QComboBox, key)
            if combo:
                pick(combo, value)
                self.assertEqual(combo.currentData(), value, key)
            else:
                dialog.findChild(QLineEdit, key).setText(value)

    def _reopen(self, candidate):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "typed-exits.json"
            saved = rd.save_rules_project(candidate, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            restored = rd.read_rules_project(path.read_text(encoding="utf-8"))
            self.assertTrue(restored.ok, restored.diagnostics)
            return restored.package

    def _runtime(self, candidate):
        compiled, diagnostics = compile_package(build_package(candidate["document"]), {}, {})
        self.assertFalse(diagnostics, diagnostics)
        return MatchRuntime(
            state=MatchState(match_id="typed-match", package_ref="typed-exit-test",
                             semantic_version="0.2.11", lifecycle="running"),
            compiled=compiled,
        )

    def test_two_reads_and_exits_save_reopen_and_advance_real_flow(self):
        from native_author.rules_query_dialog import QueryDialog
        source = project()
        original = deepcopy(source)
        editor = QueryDialog(source)
        for value, identifier in (("3", "limit"), ("8", "otherLimit")):
            self._form(editor.add_constant_button, lambda dialog, ok:
                       (self._fields(dialog, {"nodeId": identifier, "value": value}), ok.click()))
        for field in ("one", "two"):
            choice = te.ReadChoice("game", field, None)
            self._form(editor.add_read_button, lambda dialog, ok:
                       (self._fields(dialog, {"nodeId": field, "readSource": choice}), ok.click()))

        for identifier, a, b in (("checkOne", "one", "limit"), ("checkTwo", "two", "otherLimit")):
            def add_tool(dialog, ok):
                self._fields(dialog, {"nodeId": identifier, "tool": "ge",
                                      "argument0": {"param": "a", "from": a},
                                      "argument1": {"param": "b", "from": b}})
                ok.click()
            self._form(editor.add_tool_button, add_tool)

        for name, target, condition in (("goOne", "first", "checkOne"),
                                        ("goTwo", "second", "checkTwo")):
            self._form(editor.add_exit_button, lambda dialog, ok:
                       (self._fields(dialog, {"exitId": name, "flow": "main", "state": "start",
                                              "target": target, "condition": condition}), ok.click()))
        editor.accept()
        self.assertEqual(source, original)
        restored = self._reopen(editor.project)
        for one, two, state, batch_kind, outcome_kind in (
                (4, 2, "first", "awarded", "candidate"),
                (2, 9, "second", "awarded", "candidate"),
                (2, 2, "start", "held", "hold"),
                (4, 9, "start", "paused", "conflict"),
                (4, "wrong", "start", "paused", "error")):
            runtime = self._runtime(restored)
            batch = runtime.advance_by_config({"game": {"one": one, "two": two}}, "main")
            self.assertEqual((runtime.state_instance, batch.kind, batch.outcome.kind),
                             (state, batch_kind, outcome_kind))
            if outcome_kind == "conflict":
                self.assertEqual(set(batch.outcome.conflicted), {"goOne", "goTwo"})
            if outcome_kind == "error":
                self.assertIn("goTwo", " ".join(batch.outcome.diagnostics))
        reopen_editor = QueryDialog(restored)
        reopen_editor.node_list.setCurrentRow(5)

        def edit_tool(dialog, ok):
            from PySide6.QtWidgets import QComboBox
            self.assertEqual(dialog.findChild(QComboBox, "argument0").currentData(),
                             {"param": "a", "from": "two"})
            self._fields(dialog, {"argument1": {"param": "b", "from": "limit"}})
            ok.click()

        self._form(reopen_editor.edit_node_button, edit_tool)
        runtime = self._runtime(self._reopen(reopen_editor.project))
        batch = runtime.advance_by_config({"game": {"one": 2, "two": 5}}, "main")
        self.assertEqual((runtime.state_instance, batch.kind), ("second", "awarded"))

    def test_type_mismatch_shows_diagnostic_and_keeps_draft(self):
        from PySide6.QtWidgets import QLabel, QLineEdit
        from native_author.rules_query_dialog import QueryDialog
        source = project()
        graph(source)["nodes"] = [constant("integer", "integer", 1),
                                  constant("text", "text", "1")]
        editor = QueryDialog(source)

        def rejected_then_fixed(dialog, ok):
            self._fields(dialog, {"nodeId": "equal", "tool": "eq",
                                  "argument0": {"param": "a", "from": "integer"},
                                  "argument1": {"param": "b", "from": "text"}})
            ok.click()
            self.assertTrue(dialog.isVisible())
            self.assertIn("equal", dialog.findChild(QLabel, "expressionError").text())
            self.assertEqual(dialog.findChild(QLineEdit, "nodeId").text(), "equal")
            self.assertEqual(editor.project, source)
            self._fields(dialog, {"argument1": {"param": "b", "from": "integer"}})
            ok.click()

        self._form(editor.add_tool_button, rejected_then_fixed)
        self.assertEqual(graph(editor.project)["nodes"][-1]["id"], "equal")


    def test_form_collection_enum_reference_and_empty_reduction(self):
        from PySide6.QtWidgets import QPlainTextEdit
        from native_author.rules_query_dialog import QueryDialog
        from native_author.typed_expression_dialog import pick
        source = project()
        editor = QueryDialog(source)

        def add_collection(dialog, ok):
            self._fields(dialog, {"nodeId": "empty", "type": "bounded_set"})
            self.assertEqual(dialog.findChild(QPlainTextEdit, "value").toPlainText(), "")
            ok.click()

        self._form(editor.add_constant_button, add_collection)

        def add_enum(dialog, ok):
            self._fields(dialog, {"nodeId": "rank", "type": "enum", "value": "中"})
            dialog.findChild(QPlainTextEdit).setPlainText("低\n中\n高")
            ok.click()

        self._form(editor.add_constant_button, add_enum)

        def add_ref(dialog, ok):
            self._fields(dialog, {"nodeId": "target", "type": "ref",
                                  "value": "p1"})
            pick(dialog.ref_kind, "player")
            dialog.match_id.setText("m1")
            ok.click()

        self._form(editor.add_constant_button, add_ref)
        actual = graph(self._reopen(editor.project))["nodes"]
        self.assertEqual(actual[0]["literal"]["value"], [])
        self.assertEqual(actual[1]["type"]["enumValues"], ["低", "中", "高"])
        self.assertEqual(actual[2]["literal"]["value"],
                         {"kind": "player", "instanceId": "p1", "matchId": "m1"})

        result = te.apply_typed_expression(editor.project, te.ExpressionEdit("gate", "add_node", {
            "node": {"id": "low", "kind": "tool", "type": {"type": "integer"},
                     "tool": "min", "args": [{"param": "values", "from": "empty"}]},
        }))
        self.assertTrue(result.ok, result.diagnostics)
        result = te.apply_typed_expression(result.package, te.ExpressionEdit("gate", "add_node", {
            "node": {"id": "equal", "kind": "tool", "type": {"type": "bool"},
                     "tool": "eq", "args": [{"param": "a", "from": "low"},
                                            {"param": "b", "from": "low"}]},
        }))
        self.assertTrue(result.ok, result.diagnostics)
        result = te.apply_typed_expression(result.package, te.ExpressionEdit("gate", "add_exit", {
            "exit": {"id": "testMin", "flow": "main", "state": "start", "condition": "equal",
                     "target": "first"},
        }))
        self.assertTrue(result.ok, result.diagnostics)
        runtime = self._runtime(self._reopen(result.package))
        batch = runtime.advance_by_config({}, "main")
        self.assertEqual((runtime.state_instance, batch.outcome.kind), ("start", "error"))
        self.assertIn("empty", " ".join(batch.outcome.diagnostics))


    def test_new_arithmetic_form_registers_version_and_gates_real_division(self):
        from native_author.rules_query_dialog import QueryDialog
        source = project()
        document = source["document"]
        document["initialSetup"] = {"cards": []}
        graph(source)["nodes"] = [
            constant("six", "integer", 6),
            constant("yes", "bool", True),
            {"id": "divisor", "kind": "read", "type": {"type": "integer"},
             "readFrom": "game", "readField": "one"},
            {"id": "guard", "kind": "read", "type": {"type": "bool"},
             "readFrom": "game", "readField": "two"},
        ]
        base = deepcopy(source)
        editor = QueryDialog(source)

        def add_tool(identifier, tool, bindings):
            def submit(dialog, ok):
                self._fields(dialog, {"nodeId": identifier, "tool": tool})
                self._fields(dialog, {f"argument{index}": {"param": name, "from": node}
                                      for index, (name, node) in enumerate(bindings)})
                ok.click()
            self._form(editor.add_tool_button, submit)

        add_tool("ratio", "div", (("a", "six"), ("b", "divisor")))
        self.assertEqual(source, base)
        self.assertEqual(editor.project["document"]["initialSetup"], {
            "cards": [], "typedArithmetic": {"version": "typed-arithmetic/1"},
        })
        add_tool("ratioCompared", "eq", (("a", "ratio"), ("b", "six")))
        add_tool("gateResult", "if", (("cond", "guard"), ("then", "yes"),
                                      ("else", "ratioCompared")))

        def add_exit(dialog, ok):
            self._fields(dialog, {"exitId": " go ", "flow": "main", "state": "start",
                                  "target": "first", "condition": "gateResult"})
            ok.click()

        self._form(editor.add_exit_button, add_exit)
        editor.accept()
        reopened = self._reopen(editor.project)
        for denominator, guard, state, expected in ((0, True, "first", "candidate"),
                                                      (0, False, "start", "error"),
                                                      (2, False, "start", "hold")):
            with self.subTest(denominator=denominator, guard=guard):
                runtime = self._runtime(reopened)
                batch = runtime.advance_by_config({"game": {"one": denominator, "two": guard}})
                self.assertEqual((runtime.state_instance, batch.outcome.kind), (state, expected))
                if expected == "error":
                    diagnostic = " ".join(batch.outcome.diagnostics)
                    self.assertIn("ratio", diagnostic)
                    self.assertIn("division by zero", diagnostic)

        without_version = deepcopy(reopened)
        del without_version["document"]["initialSetup"]["typedArithmetic"]
        compiled, diagnostics = compile_package(build_package(without_version["document"]), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("div" in diagnostic.message for diagnostic in diagnostics), diagnostics)


    def test_units_are_checked_and_invalid_arithmetic_keeps_candidate(self):
        from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit
        from native_author.rules_query_dialog import QueryDialog
        source = project()
        points = constant("score", "integer", 8)
        points["type"]["unit"] = "points"
        coins = constant("cash", "integer", 5)
        coins["type"]["unit"] = "coins"
        graph(source)["nodes"] = [points, coins]
        editor = QueryDialog(source)

        def create_adjustment(dialog, ok):
            self._fields(dialog, {"nodeId": "adjusted", "tool": "mul"})
            multiplier = dialog.findChild(QComboBox, "argument0")
            self.assertEqual(multiplier.count(), 1)
            self._fields(dialog, {"tool": "add", "argument0": {"param": "a", "from": "score"},
                                  "argument1": {"param": "b", "from": "cash"}})
            ok.click()
            self.assertTrue(dialog.isVisible())
            self.assertIn("相同单位", dialog.findChild(QLabel, "expressionError").text())
            self.assertEqual(dialog.findChild(QLineEdit, "nodeId").text(), "adjusted")
            self.assertEqual(editor.project, source)
            self.assertNotIn("initialSetup", editor.project["document"])
            self._fields(dialog, {"argument1": {"param": "b", "from": "score"}})
            ok.click()

        self._form(editor.add_tool_button, create_adjustment)
        restored = self._reopen(editor.project)
        self.assertEqual(graph(restored)["nodes"][-1]["type"],
                         {"type": "integer", "unit": "points"})
        self._runtime(restored)


    def test_typed_if_keeps_enum_order_and_reference_kind_through_real_flow(self):
        from PySide6.QtWidgets import QPlainTextEdit
        from native_author.rules_query_dialog import QueryDialog
        from native_author.typed_expression_dialog import pick
        source = project()
        source["document"]["definitions"].extend({"id": player, "kind": "player"}
                                                for player in ("p1", "p2"))
        graph(source)["nodes"] = [
            {"id": "guard", "kind": "read", "type": {"type": "bool"},
             "readFrom": "game", "readField": "one"},
        ]
        editor = QueryDialog(source)

        for node_id, enum_value in (("high", "甲"), ("low", "乙")):
            def add_enum(dialog, ok):
                self._fields(dialog, {"nodeId": node_id, "type": "enum", "value": enum_value})
                dialog.findChild(QPlainTextEdit).setPlainText("乙\n甲")
                ok.click()
            self._form(editor.add_constant_button, add_enum)

        for node_id, player in (("receiverOne", "p1"), ("receiverTwo", "p2")):
            def add_ref(dialog, ok):
                self._fields(dialog, {"nodeId": node_id, "type": "ref", "value": player})
                pick(dialog.ref_kind, "player")
                dialog.match_id.setText("typed-match")
                ok.click()
            self._form(editor.add_constant_button, add_ref)

        tools = (
            ("chosenRank", "if", (("cond", "guard"), ("then", "high"), ("else", "low"))),
            ("chosenReceiver", "if", (("cond", "guard"), ("then", "receiverOne"),
                                      ("else", "receiverTwo"))),
            ("rankIsHigher", "gt", (("a", "chosenRank"), ("b", "low"))),
            ("receiverIsFirst", "eq", (("a", "chosenReceiver"), ("b", "receiverOne"))),
        )
        for node_id, name, params in tools:
            def add_tool(dialog, ok):
                self._fields(dialog, {"nodeId": node_id, "tool": name})
                self._fields(dialog, {f"argument{index}": {"param": param, "from": ref}
                                      for index, (param, ref) in enumerate(params)})
                ok.click()
            self._form(editor.add_tool_button, add_tool)

        def add_gate(dialog, ok):
            self._fields(dialog, {"nodeId": "gateResult", "tool": "all"})
            dialog.arity.setValue(2)
            self._fields(dialog, {"argument0": {"param": "conditions", "from": "rankIsHigher"},
                                  "argument1": {"param": "conditions", "from": "receiverIsFirst"}})
            ok.click()

        self._form(editor.add_tool_button, add_gate)

        def add_exit(dialog, ok):
            self._fields(dialog, {"exitId": "go", "flow": "main", "state": "start",
                                  "target": "first", "condition": "gateResult"})
            ok.click()

        self._form(editor.add_exit_button, add_exit)
        editor.accept()
        restored = self._reopen(editor.project)
        nodes = {node["id"]: node for node in graph(restored)["nodes"]}
        self.assertEqual(nodes["chosenRank"]["type"], {"type": "enum", "enumValues": ["乙", "甲"]})
        self.assertEqual(nodes["chosenReceiver"]["type"], {"type": "ref", "refKind": "player"})
        self.assertNotIn("initialSetup", restored["document"])
        for guard, expected_state, outcome in ((True, "first", "candidate"),
                                               (False, "start", "hold")):
            runtime = self._runtime(restored)
            batch = runtime.advance_by_config({"game": {"one": guard}})
            self.assertEqual((runtime.state_instance, batch.outcome.kind), (expected_state, outcome))


    def test_present_qt_offers_only_public_region_fields_and_uses_real_opening(self):
        from PySide6.QtWidgets import QComboBox
        from native_author.rules_query_dialog import QueryDialog
        from rules_v1.runtime.init import initialize_match
        source = project()
        document = source["document"]
        document["definitions"].extend([
            {"id": "table", "kind": "region", "fields": ["members", "balances"]},
            {"id": "covered", "kind": "region", "fields": ["members", "balances"]},
            {"id": "secretCard", "kind": "material",
             "body": {"cardAttributes": {"rank": {"type": "integer", "default": 3}}}},
        ])
        document["initialSetup"] = {"matchOptions": {"version": "match-options/1", "regions": {
            "table": {"visibility": {"identity": "hidden"}},
            "covered": {"visibility": {"existence": "hidden"}},
        }}}
        editor = QueryDialog(source)
        present = te.PresenceChoice("region", "table", "balances")

        def pick_field(dialog, ok):
            self._fields(dialog, {"nodeId": "hasBalance", "tool": "present"})
            options = dialog.findChild(QComboBox, "presenceField")
            self.assertEqual([options.itemData(i) for i in range(options.count())], [None, present])
            self._fields(dialog, {"presenceField": present})
            ok.click()

        self._form(editor.add_tool_button, pick_field)

        def add_exit(dialog, ok):
            self._fields(dialog, {"exitId": "go", "flow": "main", "state": "start",
                                  "target": "first", "condition": "hasBalance"})
            ok.click()

        self._form(editor.add_exit_button, add_exit)
        editor.accept()
        restored = self._reopen(editor.project)
        self.assertEqual(graph(restored)["nodes"][0]["args"], present.arguments())

        reopened_editor = QueryDialog(restored)
        reopened_editor.node_list.setCurrentRow(0)

        def existing_field(dialog, ok):
            self.assertEqual(dialog.findChild(QComboBox, "presenceField").currentData(), present)
            ok.click()

        self._form(reopened_editor.edit_node_button, existing_field)
        author = build_package(reopened_editor.project["document"])
        compiled, problems = compile_package(author, {}, {})
        self.assertFalse(problems, problems)
        state = initialize_match(author, "present-round", compiled.cardIndex, compiled.materialIndex).state
        runtime = MatchRuntime(state=state, compiled=compiled)
        outcome = runtime.advance_by_config(runtime.condition_values()).outcome
        self.assertEqual((outcome.kind, runtime.state_instance), ("candidate", "first"))

        rejected = deepcopy(restored)
        graph(rejected)["nodes"][0]["args"] = te.PresenceChoice(
            "region", "covered", "balances").arguments()
        self.assertIsNone(compile_package(build_package(rejected["document"]), {}, {})[0])
        local = te.apply_typed_expression(restored, te.ExpressionEdit("gate", "update_node", {
            "nodeId": "hasBalance", "node": graph(rejected)["nodes"][0],
        }))
        self.assertFalse(local.ok)
        self.assertTrue(any("covered.balances" in str(item) for item in local.diagnostics))


    def test_locked_presence_edits_reopens_and_executes_real_input_rounds(self):
        import json
        from unittest.mock import patch

        from PySide6.QtWidgets import QComboBox, QInputDialog, QLabel
        from native_author.rules_assembly import compile_project
        from native_author.rules_query_dialog import QueryDialog
        from region_event_session import RegionEventSessionManager
        from rules_v1.runtime.input_request import InputRequest

        root = Path(__file__).resolve().parents[2]
        fixture = root / "reports/codex/initial-demo/lg1/c/presence/输入.json"
        for version in ("0.2.11", "0.2.12"):
            with self.subTest(version=version):
                source = json.loads(fixture.read_text(encoding="utf-8"))
                document = source["document"]
                document.update(schemaVersion=version, semanticVersion=version)
                document["flows"][0]["inputRounds"] = [
                    {"id": "answers", "stateId": "S_wait", "mode": "all", "participantRefs": ["甲"]},
                ]
                editor = QueryDialog(source)

                def add_anchor(dialog, ok):
                    self._fields(dialog, {"nodeId": "anchor", "type": "bool", "value": True})
                    ok.click()

                self._form(editor.add_constant_button, add_anchor)

                with patch.object(QInputDialog, "getItem", return_value=("已锁定输入", True)):
                    editor.basis_button.click()
                self.assertEqual(graph(editor.project)["basis"], "locked_input", editor.status_label.text())

                def locked_without_exit(dialog, ok):
                    self._fields(dialog, {"nodeId": "hasChoice", "tool": "present"})
                    picker = dialog.findChild(QComboBox, "presenceField")
                    self.assertFalse(picker.isEnabled(), [picker.itemData(i) for i in range(picker.count())])
                    self.assertIn("先为此图添加出口", dialog.findChild(QLabel, "lockedPresenceHint").text())
                    ok.click()
                    self.assertTrue(dialog.isVisible())
                    dialog.reject()

                self._form(editor.add_tool_button, locked_without_exit)
                self.assertEqual([node["id"] for node in graph(editor.project)["nodes"]], ["anchor"])


                def add_exit(dialog, ok):
                    self._fields(dialog, {"exitId": "go", "flow": "S", "state": "S_wait",
                                          "target": "S_done", "condition": "anchor"})
                    ok.click()

                self._form(editor.add_exit_button, add_exit)
                choice = te.PresenceChoice("player", "甲", "choice")

                def choose_locked(dialog, ok):
                    self._fields(dialog, {"nodeId": "hasChoice", "tool": "present"})
                    picker = dialog.findChild(QComboBox, "presenceField")
                    self.assertEqual([picker.itemData(i) for i in range(picker.count())], [None, choice])
                    hint = dialog.findChild(QLabel, "lockedPresenceHint").text()
                    self.assertIn("S_wait", hint)
                    self.assertIn("封口后", hint)
                    self._fields(dialog, {"presenceField": choice})
                    ok.click()

                self._form(editor.add_tool_button, choose_locked)
                editor.exit_list.setCurrentRow(0)

                def bind_locked_exit(dialog, ok):
                    self._fields(dialog, {"condition": "hasChoice"})
                    ok.click()

                self._form(editor.edit_exit_button, bind_locked_exit)
                editor.accept()
                reopened = self._reopen(editor.project)
                reopened_editor = QueryDialog(reopened)
                reopened_editor.node_list.setCurrentRow(1)

                def check_refill(dialog, ok):
                    picker = dialog.findChild(QComboBox, "presenceField")
                    self.assertEqual(picker.currentData(), choice)
                    ok.click()

                self._form(reopened_editor.edit_node_button, check_refill)
                reopened_editor.accept()
                reopened = self._reopen(reopened_editor.project)
                compiled = compile_project(reopened)
                self.assertTrue(compiled.ok, compiled.diagnostics)

                for payload, kind, state in (
                        ({"choice": False}, "candidate", "S_done"),
                        ({}, "hold", "S_wait")):
                    manager = RegionEventSessionManager()
                    opened = manager.open({"package": compiled.document, "planSource": "author",
                                           "entries": [{"eventId": "play"}]})
                    self.assertTrue(opened["ok"], opened)
                    runtime = manager.sessions[opened["sessionId"]].runtime
                    round_ = runtime.bind_input_round("S")
                    self.assertIsNotNone(round_)
                    request = InputRequest(
                        requestId="choose", matchId=runtime.state.match_id, flowId="S",
                        stateId="S_wait", roundId=round_.round_id,
                        roundGeneration=round_.view_generation, player="甲", payload=payload,
                    )
                    self.assertEqual(runtime.submit_input(request).status, "accepted")
                    self.assertFalse(runtime.locked_snapshot("S"))
                    runtime.seal_input_round()
                    self.assertEqual(runtime.locked_snapshot("S"), {"甲": payload})
                    # A committed bucket with the same field cannot satisfy a locked_input read.
                    result = runtime.advance_by_config({"甲": {"choice": "older"}}, "S")
                    self.assertEqual((result.outcome.kind, runtime.flow_states["S"]), (kind, state))

    def test_presence_scope_intersects_every_exit_and_event_participants(self):
        source = project()
        document = source["document"]
        document["definitions"].extend([
            {"kind": "player", "id": "甲", "fields": ["first"]},
            {"kind": "player", "id": "乙", "fields": ["choice"]},
        ])
        document["flows"][0]["inputRounds"] = [
            {"stateId": "start", "participantRefs": ["甲", "乙"]},
            {"stateId": "first", "participantRefs": ["乙"]},
        ]
        document["events"] = [{"id": "confirm", "flowId": "main", "binding": {"state": "first"}}]
        condition = {"basis": "locked_input", "nodes": [], "exits": [
            {"flow": "main", "state": "start"}, {"flow": "main", "state": "first"},
        ]}
        allowed = [te.PresenceChoice("player", "乙", "choice")]
        self.assertEqual(te.presence_choices(source, condition), allowed)
        condition["exits"].pop()
        scopes = te.presence_scopes(source, condition, event_id="confirm")
        self.assertEqual(scopes, {("main", "start"), ("main", "first")})
        self.assertEqual(te.presence_choices(source, condition, scopes=scopes), allowed)
        scopes.add(("main", "second"))
        self.assertEqual(te.presence_choices(source, condition, scopes=scopes), [])

