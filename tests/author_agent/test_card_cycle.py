"""Round-by-round results must come from authored queries and compiled events."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from python.author_agent.creation import edit
from python.author_agent.cycle_play import Match
from python.author_agent.exchange import LocalExchange
from python.author_agent.session import AuthorSession
from python.native_author.rules_document import save_rules_project, read_rules_project


def create(version="0.2.11"):
    p = edit({}, "new_project", dict(package_id="two", schema_version=version))
    table = dict(players=["a", "b"], areas=["one","two"], field="rank")
    piles = dict(deck="pile", discard="used")
    p = edit(p, "create_draw_table", dict(**table, **piles, template="piece",
             values=[1,4,3,1,2,2,4,3,3,1,3,2]))
    p = edit(p, "create_comparison_flow",
             dict(**table,flow_id="turn", awards=["one","two",""],points=1))
    return edit(p, "configure_card_cycle", dict(**piles, flow_id="turn",
                score_regions=table["areas"],target_score=3,shuffle_first=False))


class Cycle(TestCase):
    def test_latest_blank_rules_play(self):
        match = Match(create("0.2.12"),"turn")
        try:
            self.assertEqual(tuple(match.next_round()["scores"].values()), (0, 1))
        finally:
            match.close()

    def test_disk_target_changes_outcome(self):
        with TemporaryDirectory() as directory:
            file = Path(directory)/"双人.json"
            self.assertTrue(save_rules_project(create(),file).ok)
            p = read_rules_project(file.read_text(encoding="utf-8")).package
        for target, count in [(3,5),(4,6)]:
            match = Match(edit(p,"set_score_target",dict(flow_id="turn",target_score=target)),"turn")
            try:
                scores=[(0,1),(1,1),(1,1),(2,1),(3,1),(4,1)]
                for n in range(count):
                    row=match.next_round()
                    self.assertEqual(tuple(row["scores"].values()),scores[n])
                    self.assertEqual(row["ended"],n==count-1)
                with self.assertRaises(ValueError):
                    match.next_round()
                self.assertEqual(len(match.runtime.cycle_history),count)
            finally:
                match.close()

    def test_reject_colliding_piles(self):
        p=create()
        p["document"]["flows"][0]["cardCycle"]["discard"]="pile"
        with self.assertRaisesRegex(ValueError, "分别设置"):
            Match(p,"turn")

    def test_wrong_reply_does_not_edit(self):
        p=create()
        before=deepcopy(p)
        with TemporaryDirectory() as folder:
            def answer(_):
                packet=next(Path(folder).glob("request-*.json"))
                reply=packet.with_name(packet.name.replace("request-","answer-"))
                reply.write_text(json.dumps(dict(requestId="old", calls=[])),encoding="utf-8")
            session=AuthorSession(p,"current")
            with patch("python.author_agent.exchange.time.sleep", side_effect=answer):
                result=session.run(LocalExchange(folder, timeout=2),"改成四分")
            self.assertEqual(result["outcome"],"manual")
            self.assertEqual(session.candidate,before)
            self.assertFalse(list(Path(folder).glob("request-*.json")))
