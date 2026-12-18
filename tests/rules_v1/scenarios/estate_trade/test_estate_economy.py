"""Play G01C development, trade, forced collection and end through formal commands."""
from pathlib import Path

from native_author.game_export import CheckedExport, export_game, project_digest
from native_author.rules_assembly import assemble_project
from rules_v1.runtime.host_end import SEAL_MARK
from tests.rules_v1.scenarios.estate_trade.scenario import make_project
from tests.rules_v1.scenarios.estate_trade.test_estate_trade import EstateMatchCase, PLAYER

FULL = PLAYER.with_name("海湾置业·全局·玩家.json")


def _write(path, content):
    path.write_text(content, encoding="utf-8")
    return True


class EstateEconomyTests(EstateMatchCase):
    def variant(self, adjust):
        project = make_project(complete=True)
        rules = project["document"]["initialSetup"]["turnPolicy"]["rules"]
        adjust(rules)
        assembly = assemble_project(project, include_dependencies=True)
        self.assertTrue(assembly.ok, assembly.diagnostics)
        output = Path(self.folder.name) / "variant.json"
        exported = export_game(project, output, CheckedExport(project_digest(project), assembly), writer=_write)
        self.assertTrue(exported.ok, exported.diagnostics)
        return output

    def test_mortgage_and_trade_only_move_assets_after_acceptance(self):
        game, a = self.game(995, FULL)
        a = self.play(game, a, "掷双骰")
        b = self.take(game, self.play(game, a, "按标价 160"), "B")
        b = self.play(game, b, "掷双骰")
        c = self.take(game, self.play(game, b, "按标价 160"), "C")
        a = self.take(game, self.play(game, c, "掷双骰"), "A")
        a = self.play(game, a, "抵押 Q05")
        self.assertEqual(game.runtime().state.region("cash-A").balances["cash"], 820)
        a = self.play(game, a, "赎回 Q05")
        self.assertEqual(game.runtime().state.region("cash-A").balances["cash"], 730)
        bad = game.submit(a, "与渡轮席交易", payer="A", amount=0, give=[], receive=["Q08"])
        self.assertFalse(game.command(bad)["ok"])
        a = self.play(game, a, "与渡轮席交易", payer="B", amount=15, give=["Q05"], receive=["Q08"])
        self.assertFalse(any(action["label"].startswith("掷双骰") for action in a["actions"]))
        b = self.take(game, self.play(game, a, "交给对方"), "B")
        before = game.runtime().state
        self.assertEqual((before.owners["material", "产权Q05"], before.owners["material", "产权Q08"]), ("A", "B"))
        denied = self.play(game, b, "拒绝交易")
        self.assertEqual(game.runtime().state.owners, before.owners)
        a = self.take(game, denied, "A")
        a = self.play(game, a, "与渡轮席交易", payer="B", amount=15, give=["Q05"], receive=["Q08"])
        b = self.take(game, self.play(game, a, "交给对方"), "B")
        accept = game.submit(b, "接受交易")
        waiting = game.command(accept)
        self.assertTrue(waiting["ok"], waiting)
        game.reopen()
        self.assertEqual(game.command(accept), waiting)
        after = game.runtime().state
        self.assertEqual((after.owners["material", "产权Q05"], after.owners["material", "产权Q08"]), ("B", "A"))
        self.assertEqual([after.region(f"cash-{p}").balances["cash"] for p in "AB"], [745, 725])
        self.take(game, waiting, "A")

    def test_forced_debt_pays_cash_then_mortgage_and_reauctions_bank_asset(self):
        def adjust(rules):
            rules["initialCash"] = 180

        game, a = self.game(5242, self.variant(adjust))
        a = self.play(game, a, "掷双骰")
        b = self.take(game, self.play(game, a, "按标价 160"), "B")
        c = self.take(game, self.play(game, b, "掷双骰"), "C")
        a = self.take(game, self.play(game, c, "掷双骰"), "A")
        b = self.take(game, self.play(game, a, "掷双骰"), "B")
        runtime = game.runtime()
        state, data = runtime.state, runtime.responses["turnPolicy"]
        self.assertEqual(state.region("cash-A").balances["cash"], 0)
        self.assertIsNone(state.owners["material", "产权Q05"])
        self.assertNotIn("Q05", data["pledges"])
        self.assertEqual(data["out"], ["A"])
        self.assertEqual(data["debt"], dict(playerId="A", creditor=None, due=120, paid=100,
                                            adjustments=[["Q05", "pledge"]], unpaid=20, assets=["Q05"]))
        self.assertEqual(data["auction"]["regionId"], "Q05")
        c = self.take(game, self.play(game, b, "退出"), "C")
        self.take(game, self.play(game, c, "退出"), "B")
        self.assertIsNone(game.runtime().state.owners["material", "产权Q05"])

    def test_full_group_rent_author_variant_and_balanced_development(self):
        def adjust(rules):
            next(lot for lot in rules["properties"] if lot["regionId"] == "Q06")["rents"][0] = 19

        for package, rent in ((FULL, 28), (self.variant(adjust), 38)):
            with self.subTest(rent=rent):
                game, a = self.game(82347, package)
                a = self.play(game, a, "掷双骰")
                a = self.play(game, a, "按标价 140")
                a = self.play(game, a, "掷双骰")
                a = self.play(game, a, "按标价 160")
                b = self.take(game, self.play(game, a, "掷双骰"), "B")
                c = self.take(game, self.play(game, b, "掷双骰"), "C")
                rt = game.runtime()
                self.assertEqual(rt.state.placements["棋B"].region_id, "Q06")
                self.assertEqual(rt.state.region("cash-A").balances["cash"], 480 + rent)
                self.assertEqual(rt.state.region("cash-B").balances["cash"], 900 - rent)
                self.assertEqual(rt.responses["turnPolicy"]["debt"]["paid"], rent)
                c = self.play(game, c, "掷双骰")
                a = self.take(game, self.play(game, c, "按标价 180"), "A")
                a = self.play(game, a, "升级 Q06")
                self.assertEqual(game.runtime().state.region("cash-A").balances["cash"], 420 + rent)
                self.assertFalse(any(action["label"].startswith(("升级 Q06", "抵押 Q06", "抵押 Q08"))
                                     for action in a["actions"]))
                self.assertTrue(any(action["label"].startswith("升级 Q08") for action in a["actions"]))
                a = self.play(game, a, "降级 Q06")
                self.assertEqual(game.runtime().state.region("cash-A").balances["cash"], 450 + rent)


    def test_author_tax_change_drives_real_terminal_result_and_history(self):
        def adjust(rules):
            rules["economy"]["taxes"][0]["amount"] = 901

        game, a = self.game(36, self.variant(adjust))
        b = self.take(game, self.play(game, a, "掷双骰"), "B")
        ending = game.submit(b, "掷双骰")
        result = game.command(ending)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["phase"], "result")
        self.assertEqual(result["layout"]["turn"]["totalLabel"], "现金余额（元）")
        self.assertEqual(result["actions"], [])
        result_fields = {f["fieldId"]: f["value"] for f in result["view"]["result"]["fields"]}
        self.assertEqual(result_fields, {
            "winner": "C", "reason": "只余一席", "rank:A": 3, "rank:B": 2, "rank:C": 1,
            "total:A": 0, "total:B": 0, "total:C": 900,
        })
        game.reopen()
        self.assertEqual(game.command(ending), result)
        rt = game.runtime()
        self.assertEqual(rt.state.lifecycle, "ended")
        self.assertTrue(rt.host.marks.has(rt.state.match_id, SEAL_MARK))
        self.assertTrue(rt.host.termination.is_complete())
        self.assertEqual(rt.responses["turnPolicy"]["out"], ["A", "B"])

