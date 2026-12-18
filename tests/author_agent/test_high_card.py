"""AA06 from-empty comparison through two actual seat inputs.

The opening cards are placed directly in each seat's area. A selected pair
settles once; dynamic deck draws and multi-round score targets are separate.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from python.author_agent.creation import edit, method_catalog
from python.native_author.debug_adapter import compile_and_start
from python.native_author.debug_session import DebugSession
from python.native_author.rules_assembly import assemble_project
from python.native_author.rules_document import read_rules_project, save_rules_project


def _round_project(north_rank, south_rank):
    project = edit({}, "new_project", {"package_id": "test-card-comparison",
                                       "schema_version": "0.2.11"})

    def apply(tool, **args):
        nonlocal project
        project = edit(project, tool, args)

    for player in ("north", "south"):
        apply("edit_definition", kind="player", definition_id=player, operation="create")
    for region in ("discard", "northTable", "southTable"):
        apply("edit_definition", kind="region", definition_id=region,
              operation="create", draft={"capacity": 2})
    apply("create_material", material_id="playingCard", kind="card")
    apply("edit_attribute", material_id="playingCard", name="rank",
          type="integer", value=0, operation="add")
    apply("edit_instances", definition_id="playingCard", instance_ids=["left", "right"],
          kind="card", operation="append")
    for card, rank, area in (("left", north_rank, "northTable"), ("right", south_rank, "southTable")):
        apply("edit_card_override", card_id=card, field="rank", mode="set", value=rank)
        apply("edit_placement", member_id=card, region_id=area, facing="face_down", operation="set")
    apply("edit_flow", flow_id="round", operation="create", states=["choose", "win", "lose", "tie"])
    apply("edit_input_round", flow_id="round", declaration={
        "id": "pick", "stateId": "choose", "participants": ["north", "south"],
        "cardChoice": {"inputField": "cardId",
                       "regionByPlayer": {"north": "northTable", "south": "southTable"}},
    })
    apply("edit_event", event_id="compareRanks", operation="create",
          trigger={"flowId": "round", "binding": {"state": "choose"}, "priority": 1})
    outcomes = (("win", "gt", "northTable"), ("lose", "lt", "southTable"), ("tie", "eq", None))
    apply("edit_condition", event_id="compareRanks", operation="set_input_graph", graph={
        "basis": "locked_input",
        "nodes": [
            {"id": player, "kind": "read", "type": {"type": "integer"},
             "readFrom": {"selectedCardOf": player, "inputField": "cardId"}, "readField": "rank"}
            for player in ("north", "south")
        ] + [
            {"id": state, "kind": "tool", "type": {"type": "bool"}, "tool": comparison,
             "args": [{"from": "north"}, {"from": "south"}]}
            for state, comparison, _winner in outcomes
        ],
        "exits": [{"id": state, "flow": "round", "state": "choose",
                   "target": state, "condition": state} for state, _, _ in outcomes],
    })
    for state, _comparison, winner in outcomes:
        event_id = f"settle_{state}"
        apply("edit_event", event_id=event_id, operation="create",
              trigger={"flowId": "round", "binding": {"state": state}, "priority": 1})
        if winner is not None:
            apply("create_invocation", invocation_id=f"add_{state}", event_id=event_id,
                  segment="result", receiver_id=winner, method_id="Z.ADJUST",
                  bindings={"kind": "balance", "key": "score", "delta": 1})
        for index, (area, card) in enumerate((("northTable", "left"), ("southTable", "right"))):
            apply("create_invocation", invocation_id=f"discard_{state}_{index}", event_id=event_id,
                  segment="result", receiver_id=area, method_id="Z.TRANSFER",
                  bindings={"members": [card], "target": {"region": "discard"}})
        apply("create_invocation", invocation_id=f"end_{state}", event_id=event_id,
              segment="result", receiver_id="$match", method_id="M.END",
              bindings={"source": event_id, "reason": "normal"})
    apply("edit_result_view", operation="apply", fields=[
        {"source": "score", "visibleTo": "public", "regionId": area}
        for area in ("northTable", "southTable")
    ])
    return project


class HighCardSliceTests(unittest.TestCase):
    def _reopen(self, project):
        def write(target, body):
            target.write_text(body, encoding="utf-8")
            return True

        with TemporaryDirectory() as directory:
            path = Path(directory) / "rank-test.json"
            saved = save_rules_project(project, path, writer=write)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        self.assertEqual(project, reopened.package)
        return reopened.package

    def _open(self, project):
        from region_event_session import RegionEventSessionManager

        assembled = assemble_project(project, include_dependencies=True)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        manager = RegionEventSessionManager()
        opened = compile_and_start(assembled.document, manager=manager, flow_id="round",
                                   plan_source="author", entries=[],
                                   method_catalog=method_catalog(project))
        self.assertTrue(opened.ok, opened.diagnostics)
        session = DebugSession(manager, opened.session["sessionId"])
        self.addCleanup(session.close)
        return manager, opened.session["sessionId"], opened.session["waiting"]

    def test_reopened_project_settles_both_winners_and_tie(self):
        for ranks, expected_exit, expected_scores in (
                ((9, 4), "win", (1, 0)), ((4, 9), "lose", (0, 1)), ((4, 4), "tie", (0, 0))):
            with self.subTest(ranks=ranks):
                manager, session_id, waiting = self._open(self._reopen(_round_project(*ranks)))
                for player, card in (("north", "left"), ("south", "right")):
                    outcome = manager.command(session_id, f"select_{player}", "submitCardChoice", {
                        "flowId": "round", "player": player, "cardId": card,
                        "roundId": waiting["roundId"], "roundGeneration": waiting["roundGeneration"],
                    })
                    self.assertTrue(outcome.get("ok"), outcome)
                args = {"flowId": "round", "roundId": waiting["roundId"],
                        "roundGeneration": waiting["roundGeneration"]}
                finished = manager.command(session_id, "compare", "chooseAndCompare", args)
                self.assertTrue(finished.get("ok"), finished)
                self.assertEqual(finished.get("exit"), expected_exit, finished)
                runtime = manager.sessions[session_id].runtime
                self.assertEqual(runtime.state.placements["left"].region_id, "discard")
                self.assertEqual(runtime.state.placements["right"].region_id, "discard")
                self.assertEqual(runtime.host.lifecycle.lifecycle, "ended")
                scores = lambda: tuple(runtime.state.region(area).balances.get("score", 0)
                                       for area in ("northTable", "southTable"))
                self.assertEqual(scores(), expected_scores)
                manager.command(session_id, "retry_compare", "chooseAndCompare", args)
                self.assertEqual(scores(), expected_scores)


if __name__ == "__main__":
    unittest.main()

