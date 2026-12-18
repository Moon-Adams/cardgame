"""Authored rule probes. Arrange physical cards to exercise rare draw boundaries."""
from native_author.game_export import container_text
from native_author.rules_assembly import assemble_project
from .scenario import make_project
from unittest import TestCase

from rules_v1.application.player_service import PlayerService, SQLiteStore
from rules_v1.domain import match, region
from rules_v1.runtime import match_discard as game, turn_policy


class ColorEffects(TestCase):
    @classmethod
    def setUpClass(cls):
        _, project = make_project(complete=True)
        assembled = assemble_project(project, include_dependencies=True)
        text, diagnostics = container_text(dict(project, document=assembled.document))
        if not text:
            raise AssertionError(diagnostics)
        raw = text.encode()
        store = SQLiteStore()
        cls.addClassCleanup(store.close)
        cls.rt = PlayerService(store).create(raw).runtime
        cls.policy = next(x["policy"] for x in cls.rt.compiled.readPlans
                          if x["kind"] == turn_policy.KIND)
        cls.cfg = cls.policy["rules"]

    def setUp(self):
        self.data = dict(first="A", playerId="A", scores=dict.fromkeys("ABCD", 0),
                         color="珊瑚", hands=[], direction=1)
        self.board = self.rt.state
        for group in ["航线", *(p + "手牌" for p in "ABCD")]:
            self.move(group, "补给堆", *self.board.region(group).members)
        self.move("补给堆", "航线", "珊瑚0-1")

    def move(self, start, dest, *tiles):
        self.board = match.transfer_members(self.board, start, dest, tiles)

    def play(self, actor, key, **args):
        self.assertEqual(self.data["playerId"], actor)
        self.board, self.data = game.apply(self.rt, self.board, self.policy, self.data,
                                          actor, key, args, self.rt.rng)

    def test_last_card_penalty_scores_the_draw_before_closing(self):
        self.move("补给堆", "A手牌", "雷阵-1")
        self.move("补给堆", "B手牌", "珊瑚7-1")
        self.move("补给堆", "C手牌", "苔绿绕站-1")
        self.move("补给堆", "D手牌", "换旗-1")
        deck = self.board.region("补给堆")
        first = tuple("靛蓝%d-1" % n for n in range(1, 5))
        self.board = self.board.with_region(region.reorder(
            deck, first + tuple(t for t in deck.members if t not in first)))
        self.data["scores"]["A"] = 150
        self.play("A", "play/雷阵-1", color="苔绿")
        self.assertEqual(self.data["winner"], "A")
        self.assertEqual(self.data["scores"]["A"], 150 + 7 + 15 + 25 + 10)
        self.assertEqual(self.data["hands"][-1]["counts"]["B"], 5)

    def test_missed_call_runs_after_skip_and_resumes_same_player(self):
        self.move("补给堆", "A手牌", "珊瑚浪涌-1", "苔绿0-1")
        self.play("A", "play/珊瑚浪涌-1", announce="no")
        self.assertEqual(len(self.board.region("B手牌").members), 2)
        self.play("B", "ignore")
        self.play("C", "report")
        self.assertEqual(len(self.board.region("A手牌").members), 3)
        self.assertEqual(self.data["playerId"], "C")
        self.assertNotIn("report", self.data)

    def test_short_pile_keeps_top_and_consumes_no_rng_on_failure(self):
        pile = self.board.region("补给堆").members
        self.move("补给堆", "航线", pile[0], pile[1])
        self.move("补给堆", "C手牌", *pile[2:-1])
        cursor = self.rt.rng.getstate()
        self.assertIsNone(game._draw(self.board, self.cfg, "B", 4, self.rt.rng))
        self.assertEqual(cursor, self.rt.rng.getstate())
        board = game._draw(self.board, self.cfg, "B", 3, self.rt.rng)
        self.assertEqual(board.region("航线").members, (pile[1],))
        self.assertEqual(board.region("B手牌").members[0], pile[-1])
