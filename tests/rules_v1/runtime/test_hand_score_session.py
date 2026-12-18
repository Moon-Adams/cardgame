"""Full versioned query, actual action, history and save/reopen."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_hand_score import project, vectors, game, MEMBERS


def with_pairs():
    p = project()
    field, author = p["document"]["queries"]
    pair = vectors()["pairEnabled"]
    author["terms"].append(pair["term"])
    author["eligibility"]["tags"].append("testPair")
    author.update(formulas=pair["formulas"], maxWork=pair["budget"])
    field["default"] = True
    return p


class HandSession(TestCase):
    def test_rules_and_history(self):
        for p, valid in [(project(),4),(with_pairs(),5)]:
            m,s = game(p)
            sid = s.session_id
            options = m.hand_score_command(sid,"open","options",{})["view"]
            args = dict(memberIds=list(MEMBERS), ruleId="demo.score",winningCardId="c6",
                        sourceRecordId=options["sources"][0]["id"])
            row = m.hand_score_command(sid,"read","evaluate",args)
            self.assertEqual(row, m.hand_score_command(sid,"read","evaluate",args))
            self.assertFalse(m.hand_score_command(sid,"read","evaluate",dict(args,winningCardId="c5"))["ok"])
            results = row["view"]["candidates"]
            scored = [c for c in results if c["status"]=="scored"]
            self.assertEqual(len(scored),valid)
            for c in scored:
                data = {o["id"]:o["value"] for o in c["outputs"]}
                self.assertEqual(data,dict(base=27,roundedBase=30,gamePoints=60) if c["layoutId"]=="twoRuns"
                                 else dict(base=16,roundedBase=20,gamePoints=20))
            bad = m.hand_score_command(sid,"limit","evaluate",dict(args,budget=dict(enumeration=68,scoring=35)))
            self.assertEqual(bad["view"]["code"], "HAND-SCORE-BUDGET-EXCEEDED")
            self.assertEqual(len(s.runtime.state.hand_history),1)
            with TemporaryDirectory() as folder:
                path = Path(folder)/"hand.sqlite"
                m.save_match(sid,path)
                m=RegionEventSessionManager()
                opened=m.open(dict(package=p["document"],entries=[dict(eventId="lockedWin")],planSource="author"),
                              resume_path=ResumeMatch(path))
                key = row["view"]["record"]["id"]
                read = m.hand_score_command(opened["sessionId"],"history","history", dict(recordId=key))
                self.assertEqual(row,read)
