"""E04a: author edits, a native Qt form path, and a 0.2.12 save/reopen."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from native_author import action_groups as ag
from native_author import rules_document as rd
from native_author.rules_assembly import assemble_project, compile_project
from rules_v1.compiler.action_expansion import lower

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog
except ImportError as error:
    QApplication = None
    QT_ERROR = str(error)
else:
    from native_author.action_groups_dialog import ActionGroupsDialog

    QT_ERROR = ""


_FIXTURE = (Path(__file__).resolve().parents[2]
            / "reports/codex/initial-demo/lg1/c/l0/甲出牌.json")


def _load():
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _literal(value):
    return {"source": "literal", "value": value}


def _param(name):
    return {"source": "parameter", "name": name}


def _method(key, receiver, **args):
    return {"kind": "method", "id": "one", "methodId": key,
            "receiver": receiver, "arguments": args}


class ActionEditingTests(unittest.TestCase):
    def adopt(self, result):
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_upgrade_preview_is_explicit_and_preserves_existing_project(self):
        old = _load()
        prior = deepcopy(old)
        invalid = ag.edit_definition(old, "x", definition={})
        self.assertFalse(invalid.ok)
        upgraded = self.adopt(ag.preview_upgrade(old))
        expected = deepcopy(old)
        expected["document"].update(schemaVersion="0.2.12", semanticVersion="0.2.12")
        self.assertEqual(upgraded, expected)
        self.assertEqual(old, prior)
        refused = ag.save_upgrade_copy(upgraded, _FIXTURE, _FIXTURE)
        self.assertFalse(refused.ok)
        self.assertEqual(_load(), prior)

    def test_nested_special_reuse_preserves_order_and_can_be_moved_or_detached(self):
        old = _load()
        project = self.adopt(ag.preview_upgrade(old))
        face = {
            "kind": "compose", "parameterTypes": {"card": "cardRef", "face": "enum"},
            "steps": [_method("T.CARD_FLIP", _param("card"), facing=_param("face"))],
        }
        project = self.adopt(ag.edit_definition(project, "face", definition=face))
        special = {
            "kind": "special", "ownerDefinitionId": "nine", "parameterTypes": {},
            "steps": [{"kind": "compose", "id": "apply", "definitionId": "face",
                       "arguments": {"card": _param("receiver"), "face": _literal("face_down")}}],
        }
        project = self.adopt(ag.edit_definition(project, "turnOver", definition=special))
        receiver = _literal({"kind": "material", "instanceId": "C9"})
        use_special = {"kind": "special", "definitionId": "turnOver", "arguments": {},
                       "receiver": receiver}
        use_shared = {"kind": "compose", "definitionId": "face",
                      "arguments": {"card": receiver, "face": _literal("face_up")}}
        project = self.adopt(ag.edit_mount(project, "turnOverHere", binding=use_special,
                                          event_id="play", segment="payment"))
        project = self.adopt(ag.edit_mount(project, "showHere", binding=use_shared,
                                          event_id="play", position=0))
        self.assertEqual(ag.segment_rows(project, "play", "result"),
                         ["showHere", "playCard", "advance"])
        self.assertEqual(ag.segment_rows(project, "play", "payment"), ["turnOverHere"])
        assembly = assemble_project(project, include_dependencies=True)
        self.assertTrue(assembly.ok, assembly.diagnostics)
        ordinary, index = lower(assembly.document)
        self.assertEqual(index["play"]["payment"][0]["path"],
                         ["turnOverHere", "apply", "one"])
        self.assertEqual([one["methodId"] for one in index["play"]["result"]],
                         ["T.CARD_FLIP", "Z.TRANSFER", "F.TRANSITION"])
        self.assertEqual(ordinary["invocations"][:2], old["document"]["invocations"])
        self.assertFalse(ag.edit_definition(project, "face", definition=None).ok)
        self.assertFalse(ag.edit_mount(project, "showHere", binding=use_shared,
                                       event_id="play", position=2).ok)
        moved = self.adopt(ag.edit_mount(project, "showHere", binding=use_shared,
                                        event_id="play", position=1))
        self.assertEqual(ag.segment_rows(moved, "play", "result"),
                         ["playCard", "showHere", "advance"])
        self.assertEqual(ag.segment_rows(project, "play", "result"),
                         ["showHere", "playCard", "advance"])
        for identity in ("showHere", "turnOverHere"):
            moved = self.adopt(ag.edit_mount(moved, identity, binding=None))
        self.assertEqual(moved["document"]["invocations"], old["document"]["invocations"])
        self.assertEqual(moved["document"]["events"], old["document"]["events"])
        self.assertEqual([one["id"] for one in ag.definitions(moved)], ["face", "turnOver"])

    def test_bad_special_receiver_leaves_existing_mount_and_input_unchanged(self):
        project = self.adopt(ag.preview_upgrade(_load()))
        definition = {
            "kind": "special", "ownerDefinitionId": "nine", "parameterTypes": {},
            "steps": [_method("T.CARD_FLIP", _param("receiver"), facing=_literal("face_down"))],
        }
        project = self.adopt(ag.edit_definition(project, "face", definition=definition))
        use = {"kind": "special", "definitionId": "face", "arguments": {},
               "receiver": _literal({"kind": "material", "instanceId": "C9"})}
        project = self.adopt(ag.edit_mount(project, "faceHere", binding=use, event_id="play"))
        prior = deepcopy(project)
        use["receiver"] = _literal({"kind": "material", "instanceId": "nine"})
        rejected = ag.edit_mount(project, "faceHere", binding=use, event_id="play")
        self.assertFalse(rejected.ok)
        self.assertIn("receiver", rejected.diagnostics[0].path)
        self.assertEqual(project, prior)

    def test_missing_segments_does_not_activate_ordinary_declarations(self):
        project = self.adopt(ag.preview_upgrade(_load()))
        ordinary = deepcopy(project["document"]["invocations"])
        del project["document"]["events"][0]["segments"]
        definition = {
            "kind": "compose", "parameterTypes": {},
            "steps": [_method("T.CARD_FLIP", _literal({"kind": "material", "instanceId": "C9"}),
                              facing=_literal("face_down"))],
        }
        project = self.adopt(ag.edit_definition(project, "face", definition=definition))
        mounted = self.adopt(ag.edit_mount(
            project, "faceHere", binding={"kind": "compose", "definitionId": "face", "arguments": {}},
            event_id="play", segment="payment"))
        self.assertEqual(ag.segment_rows(mounted, "play", "payment"), ["faceHere"])
        self.assertEqual(ag.segment_rows(mounted, "play", "result"), [])
        self.assertEqual(mounted["document"]["invocations"][:2], ordinary)

    def test_region_methods_accept_typed_constants_and_keep_last_flow_control(self):
        project = self.adopt(ag.preview_upgrade(_load()))
        holder = _literal({"kind": "region", "instanceId": "H"})
        member = {"kind": "material", "instanceId": "C9"}
        face = _method("Z.FACE", holder, member=_literal(member), facing=_literal("face_down"))
        move = _method("Z.TRANSFER", holder, members=_literal([member]),
                       target=_literal({"kind": "region", "instanceId": "D"}))
        move["id"] = "two"
        definition = {"kind": "compose", "parameterTypes": {}, "steps": [face, move]}
        project = self.adopt(ag.edit_definition(project, "apply", definition=definition))
        binding = {"kind": "compose", "definitionId": "apply", "arguments": {}}
        project = self.adopt(ag.edit_mount(project, "applyHere", binding=binding,
                                          event_id="play", segment="payment"))
        assembled = assemble_project(project, include_dependencies=True)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        _, index = lower(assembled.document)
        self.assertEqual([one["methodId"] for one in index["play"]["payment"]],
                         ["Z.FACE", "Z.TRANSFER"])
        self.assertEqual(index["play"]["payment"][1]["arguments"], {
            "members": _literal(["C9"]), "target": _literal({"region": "D"}),
        })
        self.assertTrue(index["play"]["result"][-1]["terminal"])


@unittest.skipUnless(QApplication, "Qt DLL unavailable: " + QT_ERROR)
class ActionDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def choose(self, combo, value):
        index = next((i for i in range(combo.count()) if combo.itemData(i) == value), -1)
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)

    def with_modal(self, button, use):
        errors = []

        def act():
            dialog = QApplication.activeModalWidget()
            try:
                self.assertIsInstance(dialog, QDialog)
                use(dialog)
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QTimer.singleShot(0, act)
        self.click(button)
        if errors:
            raise errors[0]

    def finish(self, dialog):
        self.click(dialog.confirm)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def author_special(self, screen):
        def enter_action(editor):
            editor.identifier.setText("showCard")
            self.choose(editor.kind, "special")
            self.choose(editor.owner, "nine")

            def add_step(step):
                self.choose(step.choice, ("method", "T.CARD_FLIP"))
                self.choose(step.receiver.mode, "specialReceiver")
                self.choose(step.fields["facing"].mode, "parameter")
                self.click(step.confirm)
                self.assertTrue(step.isVisible())
                self.assertIn("参数名", step.status.text())
                step.fields["facing"].name.setText("side")
                self.finish(step)

            self.with_modal(editor.add_step_button, add_step)
            self.finish(editor)

        self.with_modal(screen.add_definition, enter_action)

    def add_to_event(self, screen, face):
        screen.tabs.setCurrentIndex(1)

        def mount(editor):
            self.choose(editor.receiver.control, {"kind": "material", "instanceId": "C9"})
            self.choose(editor.fields["side"].control, face)
            self.choose(editor.position, 0)
            self.finish(editor)

        self.with_modal(screen.add_mount, mount)

    def test_native_form_cancel_and_save_reopen(self):
        old = _load()
        screen = ActionGroupsDialog(old, event_id="play")
        screen.show()
        self.click(screen.migration)
        self.author_special(screen)
        self.add_to_event(screen, "face_down")
        self.assertFalse(screen.changed)
        self.assertEqual(screen.project, old)
        QTest.keyClick(screen, Qt.Key.Key_Escape)
        self.assertEqual(screen.result(), QDialog.DialogCode.Rejected)
        self.assertFalse(screen.changed)
        self.assertEqual(screen.project, old)

        screen = ActionGroupsDialog(old, event_id="play")
        screen.show()
        self.click(screen.migration)
        self.author_special(screen)
        self.add_to_event(screen, "face_down")
        self.click(screen.confirm)
        self.assertTrue(screen.changed)
        self.assertEqual(ag.segment_rows(screen.project, "play", "result"),
                         ["actionMount1", "playCard", "advance"])

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "original.json"
            source.write_bytes(_FIXTURE.read_bytes())
            target = Path(folder) / "new.json"
            saved = ag.save_upgrade_copy(screen.project, source, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            self.assertEqual(source.read_bytes(), _FIXTURE.read_bytes())
            reopened = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok, reopened.diagnostics)
            self.assertEqual(reopened.package, screen.project)
            compiled = compile_project(reopened.package)
            self.assertTrue(compiled.ok, compiled.diagnostics)
            again = ActionGroupsDialog(reopened.package)
            again.show()
            again.tabs.setCurrentIndex(1)

            def modify(editor):
                self.choose(editor.fields["side"].control, "face_up")
                self.finish(editor)

            self.with_modal(again.edit_mount, modify)
            self.click(again.delete_mount)
            self.click(again.confirm)
            self.assertEqual(ag.segment_rows(again.project, "play", "result"),
                             ["playCard", "advance"])
            self.assertEqual([one["id"] for one in ag.definitions(again.project)], ["showCard"])


if __name__ == "__main__":
    unittest.main()

