"""Real P09 player commands and saved worklists with an authorized I6 result."""
import json
import unittest

from player_worker import handle_request
from rules_v1.application.player_service import PlayerService
from rules_v1.runtime.store import SQLiteStore
from tests.rules_v1.runtime.test_match_end_work import project

def end_table(*, failed=False, reverse=False):
    doc = project()["document"]
    doc["packageId"] = "双人结算"
    doc["definitions"] = [r for r in doc["definitions"] if r["id"] not in ("p3", "p4")]
    doc["queries"] = [r for r in doc["queries"] if r.get("target", {}).get("instanceId") not in ("p3", "p4")]
    doc["invocations"] = [r for r in doc["invocations"] if r["id"] not in ("nextp3", "nextp4")]
    doc["events"][0]["segments"]["resultInvocationIds"] = ["nextp1", "nextp2"]
    for decl in doc["queries"]:
        if decl.get("field") in ("gamePoints", "penalties"):
            wins = (decl["target"]["instanceId"] == "p1") != reverse
            decl["default"] = 2 if (decl["field"] == "gamePoints") == wins else 0
    setup = doc["initialSetup"]
    rule, = setup["endRules"]
    rule["resultFields"] = rule["resultFields"][:2]
    if not failed:
        rule["steps"] = [dict(id="total",eventId="postPoints",required=True,onFailure="retry")]
        doc["events"] = doc["events"][:2]
        doc["invocations"] = [r for r in doc["invocations"] if r["eventId"] in ("close", "postPoints")]
    parts = doc["events"][1]["segments"]
    parts["resultInvocationIds"].insert(0, parts["paymentInvocationIds"].pop())
    setup["observerRules"][0]["fields"] = {k:dict(kind="public") for k in
        ["reason","winner","rank:p1","rank:p2","total:p1","total:p2","term.penalty:p2"]}
    setup["observerRules"][0]["fields"]["roundDelta:p2"] = dict(kind="player", playerId="p2")
    return doc


class FormalEndTests(unittest.TestCase):
    def test_intermediate_score_does_not_publish_a_final_winner(self):
        from tests.rules_v1.runtime.test_round_score_integration import project as scoring
        doc = scoring()["document"]
        public = {"kind": "public"}
        fields = {k: public for k in ["total:p1", "rank:p1", "winner", "roundNumber"]}
        doc["initialSetup"]["observerRules"] = [dict(kind="result", id="intermediate",
                                                     audience=public, fields=fields)]
        store = SQLiteStore()
        self.addCleanup(store.close)
        svc = PlayerService(store)
        m = svc.create(json.dumps(doc).encode())
        game = dict(version="player-platform/1", matchId=m.match_id, packageDigest=m.package.packageDigest)
        seat = handle_request(svc, dict(game, operation="take", requestId="seat", takeToken=m.take_token))
        action = seat["actions"][0]
        reply = handle_request(svc, dict(game, operation="submit", requestId="round",
                    seatToken=seat["seatToken"], arguments={}, actionId=action["actionId"],
                    windowId=action["windowId"],
                    **{k:seat["view"][k] for k in ("revision", "viewGeneration", "snapshotId")}))
        result = reply["view"]["result"]
        self.assertEqual(result["phase"], "intermediate")
        self.assertEqual({f["fieldId"]: f["value"] for f in result["fields"]},
                         {"total:p1": 3, "rank:p1": 1, "roundNumber": 1})

    def test_award_resume_and_replay(self):
        for blocked, reverse in [(True, False), (False, True), (False, False)]:
            with self.subTest(blocked=blocked, reverse=reverse):
                store = SQLiteStore()
                self.addCleanup(store.close)
                svc = PlayerService(store)
                doc = end_table(failed=blocked, reverse=reverse)
                m = svc.create(json.dumps(doc).encode())
                game = dict(version="player-platform/1", matchId=m.match_id, packageDigest=m.package.packageDigest)
                reply = handle_request(svc, dict(game, operation="take", requestId="seat", takeToken=m.take_token))
                token = reply["seatToken"]
                for i in range(1 + int(blocked)):
                    action, = reply["actions"]
                    request = dict(game, operation="submit", requestId=f"play-{i}", seatToken=token,
                                   arguments={}, actionId=action["actionId"], windowId=action["windowId"],
                                   **{k:reply["view"][k] for k in ("revision", "viewGeneration", "snapshotId")})
                    reply = handle_request(svc, request)
                    self.assertTrue(reply["ok"], reply.get("error"))
                    svc = PlayerService(store)
                    self.assertEqual(handle_request(svc, request), reply)
                    if i == 0 and blocked:
                        self.assertEqual(reply["phase"], "playing")
                        self.assertEqual(reply["view"]["phase"], "settling")
                        self.assertIsNone(reply["view"]["result"])
                        self.assertFalse(svc.restore(m.match_id).runtime.state.ending["sealed"])
                self.assertEqual((reply["phase"], reply["actions"]), ("result", []))
                values = {f["fieldId"]: f["value"] for f in reply["view"]["result"]["fields"]}
                self.assertEqual(values["winner"], "p2" if reverse else "p1")
                self.assertEqual((values["total:p1"], values["total:p2"]), (-2, 2) if reverse else (2, -2))
                self.assertNotIn("term.penalty:p2", values)
                self.assertNotIn("roundDelta:p2", values)
                for row in reply["view"]["visibleRecords"]:
                    fields = {field["fieldId"]: field["value"] for field in row["fields"]}
                    if fields.get("playerId") == "p2":
                        self.assertNotIn("roundDelta", fields)
                        self.assertNotIn("term.penalty", fields)
                self.assertEqual(len(svc.restore(m.match_id).runtime.state.score_history), 1)
                self.assertTrue(svc.restore(m.match_id).runtime.state.ending["sealed"])
