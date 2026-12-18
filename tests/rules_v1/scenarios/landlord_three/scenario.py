"""Build the basic and complete editable G03 material and rule documents."""
from tests.rules_v1.scenarios.card_project import export, face, project

RANKS = "3 4 5 6 7 8 9 10 J Q K A 2 小王 大王".split()
SUITS = {"黑桃": ("♠", "#232f43"), "红桃": ("♥", "#a3334a"),
         "梅花": ("♣", "#295850"), "方块": ("♦", "#994528")}
LABELS = dict(zip("ABC", ("东席", "南席", "西席")))
NAME = "港湾竞牌"
DICTIONARY = "竞牌点序"


def make_cards():
    cards, assets = [], []

    def add(suit, rank, title, ink):
        card = suit + rank if suit != "王" else rank
        attrs = dict(点数=dict(type="enum", enumValues=RANKS, default=rank),
                     花色=dict(type="enum", enumValues=[*SUITS, "王"], default=suit))
        assets.append(face(card, title, ink, attrs))
        cards.append(dict(id=card, definitionId=card))

    for suit, (symbol, ink) in SUITS.items():
        for rank in RANKS[:-2]:
            add(suit, rank, f"{symbol} {rank}", ink)
    add("王", "小王", "小王", "#4d4567")
    add("王", "大王", "大王", "#80516b")
    return cards, assets


def make_dictionary(complete=False):
    ordinary = RANKS[:-2]

    def group(count, allowed):
        return dict(count=count, field="点数", allowed=allowed)

    definitions = [
        dict(id="单张", groups=[group(1, RANKS)]),
        dict(id="对子", groups=[group(2, ordinary)]),
        dict(id="三张", groups=[group(3, ordinary)]),
        dict(id="三带一", groups=[group(3, ordinary), group(1, RANKS)], distinctGroups=True),
        dict(id="三带对", groups=[group(3, ordinary), group(2, ordinary)], distinctGroups=True),
    ]
    definitions.extend(dict(id=f"顺子（{n} 张）", sequence=dict(length=n, field="点数", allowed=RANKS[:-3]))
                       for n in range(5, 13))
    suppressions, core_runs = [], {}
    if complete:
        run_ranks = RANKS[:-3]
        for count, lower, upper, label in ((2, 3, 10, "连对"), (3, 2, 6, "连三")):
            for length in range(lower, upper + 1):
                definitions.append(dict(id=f"{label}（{length} 组）", groups=[group(count, run_ranks)] * length,
                                        distinctGroups=True, groupKeysConsecutive=True))
        for wing_count, wing_ranks, label in ((1, RANKS, "带单"), (2, ordinary, "带对")):
            definitions.append(dict(id="四带两张" if wing_count == 1 else "四带两对", groups=[group(4, ordinary), group(wing_count, wing_ranks),
                                                         group(wing_count, wing_ranks)], distinctGroups=True))
            for length in range(2, 6):
                name = f"飞机{label}（{length} 组）"
                definitions.append(dict(id=name, groups=[group(3, run_ranks)] * length
                                                           + [group(wing_count, wing_ranks)] * length,
                                        distinctGroups=True))
                core_runs[name] = length
        ordinary_types = [row["id"] for row in definitions]
        definitions.extend([dict(id="四炸", groups=[group(4, ordinary)]),
                            dict(id="王炸", groups=[group(1, ["小王"]), group(1, ["大王"])],
                                 distinctGroups=True)])
        suppressions = [dict(winner="四炸", loser=loser) for loser in ordinary_types]
        suppressions += [dict(winner="王炸", loser=loser) for loser in [*ordinary_types, "四炸"]]
    dictionary = dict(kind="pattern-dictionary/1", id=DICTIONARY, version="1.1.0" if complete else "1.0.0",
                fieldOrders={"点数": RANKS}, maxWork=100000,
                      definitions=[dict(row, compareFields=["点数"], order=i)
                                   for i, row in enumerate(definitions)])
    if complete:
        dictionary["suppressions"] = suppressions
    return dictionary, core_runs


def make_project(complete=False):
    cards, assets = make_cards()
    rules = dict(kind="trick/1", deck="封底牌堆", discard="公开出牌区", handSize=17,
                 reserveSize=3, minBid=1, maxBid=3, dictionaryId=DICTIONARY,
                 soloLabel="地主", teamLabel="农民")
    materials, editor = project(NAME, LABELS, assets, cards, rules, "20731c0b-a0b6-46cb-8266-5a3dd2a3b178")
    dictionary, core_runs = make_dictionary(complete)
    editor["document"]["patterns"] = [dictionary]
    if complete:
        rules.update(coreField="点数", coreRuns=core_runs,
                     scoring=dict(patternFactors={"四炸": 2, "王炸": 2},
                                  springFactor=2, counterSpringFactor=2, cap=16))
        public = dict(kind="public")
        editor["document"]["initialSetup"]["observerRules"] = [
            dict(kind="result", id="final", audience=public,
                 fields={key: public for key in ("winner", "reason", *("total:" + player for player in LABELS))})
        ]
    return materials, editor


if __name__ == "__main__":
    import sys
    complete = "--complete" in sys.argv
    export(make_project(complete), sys.argv[1], NAME + ("·全局" if complete else ""))
