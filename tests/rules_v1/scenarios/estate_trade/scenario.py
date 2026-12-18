"""海湾置业 G01B 作者工程与物料，可用原生规则窗口保存和导出。"""
from native_author.material_document import empty_material_package
from native_author.rules_document import build_snapshot

TITLE = "海湾置业"
FLOW, STATE = "经营回合", "轮流行动"
RING = [f"Q{i:02}" for i in range(20)]
NAMES = (
    "海湾起点", "灯塔里", "机会", "瞭望巷", "维护税 80", "北渡站", "潮汐坊", "拘留所",
    "白帆街", "机会", "河口路", "南渡站", "榕湾街", "港务税 120", "船坞里",
    "机会", "造船路", "前往拘留所", "海滨广场", "机会",
)
SEATS = {"A": "灯塔席", "B": "渡轮席", "C": "船坞席"}
PROPERTIES = (
    (1, 100, "α", [10, 30, 60, 110], [50, 50, 80], [25, 25, 40]),
    (3, 120, "α", [12, 36, 72, 130], [50, 50, 80], [25, 25, 40]),
    (5, 160, "渡站", [25], [], []),
    (6, 140, "β", [14, 42, 84, 150], [60, 60, 100], [30, 30, 50]),
    (8, 160, "β", [16, 48, 96, 170], [60, 60, 100], [30, 30, 50]),
    (10, 180, "γ", [18, 54, 108, 190], [80, 80, 120], [40, 40, 60]),
    (11, 180, "渡站", [25], [], []),
    (12, 200, "γ", [20, 60, 120, 210], [80, 80, 120], [40, 40, 60]),
    (14, 220, "δ", [22, 66, 132, 230], [100, 100, 140], [50, 50, 70]),
    (16, 240, "δ", [24, 72, 144, 250], [100, 100, 140], [50, 50, 70]),
)


def material():
    assets = empty_material_package(TITLE + "物料", 1)
    assets["materials"] = [
        dict(id="海湾地图", kind="material", body=dict(materialKind="map", map=dict(locations=RING, isRing=True))),
        dict(id="公平六面骰", kind="material", body=dict(materialKind="die")),
        dict(id="cash", kind="material", body=dict(materialKind="resource")),
        *(dict(id=label + "棋", kind="material", body=dict(materialKind="pawn")) for label in SEATS.values()),
        *(dict(id=f"产权{RING[i]}", kind="material", body=dict(materialKind="site_piece"))
          for i, *_ in PROPERTIES),
    ]
    return assets


def make_project(complete=False):
    accounts = [f"cash-{seat}" for seat in SEATS]
    definitions = [
        *(dict(id=seat, kind="player") for seat in SEATS),
        *(dict(id=key, kind="region", name=f"{key} {label}", fields=["members"],
               body=dict(capacities=dict(members=4))) for key, label in zip(RING, NAMES, strict=True)),
        *(dict(id=account, kind="region", name=label + "现金", fields=["balance"])
          for account, label in zip(accounts, SEATS.values(), strict=True)),
        dict(id="骰盘", kind="region", fields=["members"], body=dict(capacities=dict(members=2))),
    ]
    table = dict(version="table-setup/1", seats=dict(SEATS), relations=[])
    policy = dict(version="turn-policy/1", flowId=FLOW, stateId=STATE, players=list(SEATS),
                  rules=dict(kind="estate/1", mapId="海湾主图", ring=RING[:], jailRegion="Q07",
                             goToJailRegion="Q17", cashKey="cash", salary=120, initialCash=900,
                             bail=50, dice=["骰一", "骰二"], seats=[], properties=[],
                             auction=dict(minimum=10, step=10)))
    rules = policy["rules"]
    setup = dict(tableSetup=table, turnPolicy=policy,
                 materials=[dict(id=rules["mapId"], definitionId="海湾地图")], placements=[],
                 facilityDice=dict(version="facility-dice/1", facilities=[], rolls=[], dice=[]),
                 flowStart=dict(version="flow-start/1", flowId=FLOW, entryState=STATE, startEvents=[],
                                groups=[], states=[dict(id=STATE, actors=list(SEATS), input="open", enterEvents=[])]))

    def add_piece(key, definition, location):
        setup["materials"].append(dict(id=key, definitionId=definition))
        setup["placements"].append(dict(member=key, region=location, facing="face_up"))

    for key in rules["dice"]:
        add_piece(key, "公平六面骰", "骰盘")
        setup["facilityDice"]["dice"].append(dict(instanceId=key,
                                                  faces=[dict(id=f"面{i}", value=i) for i in range(1, 7)]))
    for seat, label in SEATS.items():
        pawn = "棋" + seat
        add_piece(pawn, label + "棋", RING[0])
        table["relations"].append(dict(kind="material", id=pawn, owner=seat, controllers=[seat]))
        rules["seats"].append(dict(playerId=seat, pawnId=pawn, cashId=f"cash-{seat}"))
    for i, price, group, rents, builds, sells in PROPERTIES:
        location, deed = RING[i], "产权" + RING[i]
        add_piece(deed, deed, location)
        table["relations"].append(dict(kind="material", id=deed, owner=None, controllers=[]))
        rules["properties"].append(dict(regionId=location, deedId=deed, price=price, group=group,
                                        rents=rents[:], buildCosts=builds[:], sellValues=sells[:]))
    if complete:
        rules["economy"] = dict(
            mortgageFee=10, taxes=[dict(regionId="Q04", amount=80), dict(regionId="Q13", amount=120)],
            chanceRegions=["Q02", "Q09", "Q15", "Q19"],
            cards=[dict(label="海事补助", effect="cash", amount=80),
                   dict(label="检修", effect="cash", amount=-60),
                   dict(label="节庆", effect="cash", amount=40),
                   dict(label="从海湾起点再出发", effect="start"),
                   dict(label="前往下一渡站", effect="next", group="渡站"),
                   dict(label="直接拘留", effect="detain")])
        public = dict(kind="public")
        setup["observerRules"] = [
            dict(kind="result", id="final", audience=public,
                 fields={key: public for key in ("winner", "reason",
                         *(f"total:{p}" for p in SEATS), *(f"rank:{p}" for p in SEATS))})
        ]

    doc = dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="harbor-estates",
               metadata=dict(name=TITLE), revision=1, definitions=definitions, initialSetup=setup,
               flows=[dict(id=FLOW, states=[STATE])], events=[], invocations=[])
    return dict(format="cardgame-rules-project", formatVersion="1.0.0", document=doc,
                materialImports=[build_snapshot(material(), "96afd035-3c26-4fde-842c-e99e898923f9")])


if __name__ == "__main__":
    from pathlib import Path
    import sys

    from native_author.material_document import save_material_package
    from runpy import run_path

    export_tool = Path(__file__).resolve().parents[4] / "reports/codex/initial-demo/lg2/p10/export_qt.py"
    save_export = run_path(str(export_tool))["save_export"]

    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    complete = "--complete" in sys.argv
    if not complete:
        saved = save_material_package(material(), folder / (TITLE + "·物料.json"))
        assert saved.ok, saved.diagnostics
    name = TITLE + ("·全局" if complete else "")
    save_export(make_project(complete), folder, name)

