"""四航队竞速。通过通用物料快照、移动路线和轮流选择制作独立规则项目。"""
from native_author.material_document import empty_material_package
from native_author.rules_document import build_snapshot

SEATS = dict(zip("ABCD", ("红队", "蓝队", "黄队", "绿队")))
RING = [f"R{i:02}" for i in range(32)]
FLOW, STATE = "航程", "掷骰选棋"


def course(seat):
    start = list(SEATS).index(seat) * 8
    return RING[start:] + RING[:start] + [f"L{seat}{n}" for n in range(1, 6)] + ["F" + seat]


def material():
    package = empty_material_package("四航队物料", 1)
    locations = RING + [stop for seat in SEATS for stop in ["H" + seat, *course(seat)[32:]]]
    package["materials"] = [
        dict(id="航图", kind="material", body=dict(materialKind="map", map=dict(locations=locations))),
        dict(id="六面骰", kind="material", body=dict(materialKind="die")),
        *(dict(id=name + "飞机", kind="material", body=dict(materialKind="pawn")) for name in SEATS.values())
    ]
    return package


def make_project(*, complete=False):
    assets = material()
    locations = assets["materials"][0]["body"]["map"]["locations"]
    definitions = [dict(id=p, kind="player") for p in SEATS]
    definitions.extend(dict(id=k, kind="region", fields=["members"], body=dict(capacities=dict(members=16)))
                       for k in locations)
    for region in definitions:
        k = region["id"]
        if region["kind"] != "region":
            continue
        if k.startswith("R"):
            region["name"] = k + (" · 安全" if int(k[1:]) % 4 == 0 else "")
        else:
            region["name"] = SEATS[k[1]] + {"H": "机库", "F": "终点", "L": "航道" + k[2:]}[k[0]]
    definitions.append(dict(id="骰盅", kind="region", fields=["members"], body=dict(capacities=dict(members=1))))
    table = dict(version="table-setup/1", seats=dict(SEATS), relations=[])
    route = dict(mapId="主图", ring=True, pieces=[],
                 stops=[dict(locationId=k, regionId=k) for k in locations])
    turns = dict(version="movement-turn/1", flowId=FLOW, stateId=STATE, mapId="主图", rollId="投骰",
                 entryValues=[6], repeatValues=[6], streakLimit=3, players=[])
    movement = dict(version="movement/2", routes=[route], walkAll=[])
    dice = dict(instanceId="骰子", faces=[dict(id=f"face{i}", value=i) for i in range(1, 7)])
    setup = dict(tableSetup=table, movementRules=movement, movementTurn=turns,
                 materials=[dict(id="主图", definitionId="航图"), dict(id="骰子", definitionId="六面骰")],
                 facilityDice=dict(version="facility-dice/1", facilities=[], dice=[dice], rolls=[]),
                 placements=[dict(member="骰子", region="骰盅", facing="face_up")], branchRules=[],
                 flowStart=dict(version="flow-start/1", flowId=FLOW, entryState=STATE, startEvents=[], groups=[],
                                states=[dict(id=STATE, actors=list(SEATS), input="open", enterEvents=[])]))
    events, invocations = [], []

    def action(key, receiver, method, **params):
        event = "执行" + key
        events.append(dict(id=event, flowId=FLOW, binding=dict(state=STATE), priority=5,
                           segments=dict(paymentInvocationIds=[], resultInvocationIds=[key])))
        invocations.append(dict(id=key, eventId=event, flowId=FLOW, parameters=params,
                                receiverBinding=dict(kind="material", instanceId=receiver),
                                methodBinding=dict(methodId=method)))

    action("投骰", "骰子", "T.ROLL")
    for seat, name in SEATS.items():
        home = "H" + seat
        path = course(seat)
        team = dict(playerId=seat, homeRegion=home, entryLocation=path[0], pieces=[])
        turns["players"].append(team)
        for i in range(1, 5):
            piece = seat + str(i)
            move, enter = piece + "前进", piece + "起飞"
            team["pieces"].append(dict(id=piece, moveId=move, enterId=enter))
            route["pieces"].append(piece)
            setup["materials"].append(dict(id=piece, definitionId=name + "飞机"))
            setup["placements"].append(dict(member=piece, region=home, facing="face_up"))
            table["relations"].append(dict(kind="material", id=piece, owner=seat, controllers=[seat]))
            action(enter, piece, "T.RELOCATE", target=dict(region=path[0]))
            action(move, piece, "T.MOVE", steps=1)
            movement["walkAll"].append(move)
            setup["branchRules"].append(dict(
                id=piece + "路线", invocationId=move, pathId=name, paths=[dict(id=name, locations=path)],
                finish=path[-1], overshoot="bounce", limit=6, mode="fixed", routeOptionsVersion=3))
    if complete:
        public = {"kind": "public"}
        setup["observerRules"] = [dict(kind="result", id="final", audience=public,
            fields={k: public for k in ("winner", "reason", *("rank:" + key for key in SEATS))})]
        groups = [dict(id=team["playerId"], pieces=[row["id"] for row in team["pieces"]])
                  for team in turns["players"]]
        setup["landingRules"] = [dict(version="landing/1", mapId="主图",
            locations=[key for index, key in enumerate(RING) if index % 4],
            groups=[dict(group, homeRegion="H" + group["id"]) for group in groups])]
        setup["finishOrders"] = [dict(version="finish-order/1", mapId="主图", rankLast=True,
            groups=[dict(group, locationId="F" + group["id"]) for group in groups])]
    doc = dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="四航队竞速",
               metadata=dict(name="四航队竞速"), revision=1, definitions=definitions, initialSetup=setup,
               flows=[dict(id=FLOW, states=[STATE])], events=events, invocations=invocations)
    return dict(format="cardgame-rules-project", formatVersion="1.0.0", document=doc,
                materialImports=[build_snapshot(assets, "29fe4300-fb3d-492b-947c-9fd39526660a")])
