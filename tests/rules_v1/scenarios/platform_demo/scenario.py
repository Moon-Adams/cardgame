"""The reproducible two-seat Lighthouse Bid author project."""
from __future__ import annotations

_FLOW = "lighthouse"
_SEATS = {"p1": "甲席", "p2": "乙席"}
_PUBLIC = {"kind": "public"}
_PRIVATE_FACETS = ("existence", "identity", "front", "back", "count", "order")


def _transfer(event, name, member, source, destination):
    return _call(event, name, "Z.TRANSFER", "region", source,
                 members=[member], target={"region": destination})


def _call(event, name, method, kind, receiver, **parameters):
    return {"id": name, "eventId": event, "flowId": _FLOW, "methodBinding": {"methodId": method},
            "receiverBinding": {"kind": kind, "instanceId": receiver}, "parameters": parameters}


def _transition(event, target):
    return _call(event, event + "Next", "F.TRANSITION", "flow", "$flow", targetState=target)


def _event(name, state, calls=(), **details):
    return {"id": name, "flowId": _FLOW, "binding": {"state": state}, "priority": 5,
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": [call["id"] for call in calls]},
            **details}


def _tool(name, op, *operands):
    return {"id": name, "kind": "tool", "type": {"type": "bool"},
            "tool": op, "args": [{"from": operand} for operand in operands]}


def _decision(variant):
    nodes = [{"id": player, "kind": "read", "type": {"type": "integer"}, "readFrom": player, "readField": "oil"}
             for player in _SEATS]
    nodes.extend((
        {"id": "lowestWins", "kind": "constant", "type": {"type": "bool"},
         "literal": {"type": "bool", "value": variant}},
        _tool("eastHigher", "gt", "p1", "p2"),
        _tool("equalBids", "eq", "p1", "p2"),
        _tool("eastByMode", "ne", "eastHigher", "lowestWins"),
        _tool("eastWins", "any", "equalBids", "eastByMode"),
        _tool("westWins", "not", "eastWins"),
    ))
    exits = [{"id": winner, "flow": _FLOW, "state": "bid", "target": state, "condition": winner}
             for winner, state in (("eastWins", "eastAward"), ("westWins", "westAward"))]
    return _event("resolveBid", "bid", condition={"graph": {"basis": "locked_input", "nodes": nodes, "exits": exits}})


def _layout():
    def item(name, kind, text, x, y, width, height, background, *, invocation=None):
        out = {"id": name, "kind": kind, "x": x, "y": y, "width": width, "height": height, "zIndex": 1,
               "style": {"text": text, "color": "#fff6dd", "backgroundColor": background,
                         "fontSize": 16, "shape": "rectangle"}, "binding": {}}
        if invocation:
            out["binding"] = {"invocationSpecId": invocation}
        return out

    return {"canvas": {"width": 720, "height": 340},
            "elements": [
                item("title", "text", "灯塔竞标", 44, 32, 170, 40, "#173744"),
                item("board", "text", "公开灯台", 44, 104, 632, 92, "#234958"),
                item("eastControl", "button", "甲席点亮信标", 270, 242, 180, 46, "#7d4e31",
                     invocation="placeEast"),
                item("westControl", "button", "乙席点亮信标", 270, 242, 180, 46, "#315b78",
                     invocation="placeWest"),
                item("closeControl", "button", "收灯封存积分", 270, 242, 180, 46, "#315b78",
                     invocation="collectWest"),
            ],
            "actorVisibility": [{"elementId": element_id, "actors": [player]}
                                for element_id, player in (("eastControl", "p1"),
                                                           ("westControl", "p2"),
                                                           ("closeControl", "p2"))]}


def _material(name, text, color):
    face = {"faceId": "default", "displayName": text,
            "style": {"text": text, "backgroundColor": color, "color": "#fff6dd"}}
    return {"id": name, "kind": "material",
            "body": {"materialKind": "card", "cardAttributes": {"rank": {"type": "integer", "default": 1}},
                     "appearance": {"version": "1.0.0",
                    "forms": [{"formId": "front", "faces": [face]}]}}}


def _table():
    regions = {"eastDock": "东码头", "westDock": "西码头", "eastHold": "东储灯仓", "westHold": "西储灯仓",
               "board": "公开灯台", "trophyDock": "灯塔模型架", "archive": "归档台"}
    definitions = [{"id": p, "kind": "player", "name": seat, "fields": ["oil"]} for p, seat in _SEATS.items()]
    definitions.extend({"id": key, "kind": "region", "name": name, "fields": ["members"]}
                       for key, name in regions.items())
    models = [
        ("eastSignalDef", "铜色信标", "#7d4e31", "eastSignal", "eastDock"),
        ("westSignalDef", "蓝色信标", "#315b78", "westSignal", "westDock"),
        ("eastReserveDef", "东仓备用雾灯", "#7d4e31", "eastReserve", "eastHold"),
        ("westReserveDef", "西仓备用航灯", "#315b78", "westReserve", "westHold"),
        ("trophyDef", "灯塔模型", "#234958", "trophy", "trophyDock"),
    ]
    definitions.extend(_material(name, text, color) for name, text, color, _, _ in models)
    cards = [{"id": instance, "definitionId": name} for name, _, _, instance, _ in models]
    placements = [{"member": instance, "region": region, "facing": "face_up"}
                  for _, _, _, instance, region in models]
    private = {"eastHold": "p1", "westHold": "p2"}
    owners = [{"kind": "region", "id": region, "owner": player, "controllers": [player]}
              for region, player in private.items()]
    options = {"version": "match-options/1",
               "regions": {region: {"visibility": {facet: "owner" for facet in _PRIVATE_FACETS}}
                           for region in private}}
    return definitions, {"cards": cards, "placements": placements, "matchOptions": options,
                         "tableSetup": {"version": "table-setup/1", "seats": dict(_SEATS), "relations": owners}}


def _point_rules():
    fields = []
    for player in _SEATS:
        for name, operation, audience in (("points", "add", "public"), ("earned", "set", "rule"),
                                          ("oilLoss", "set", "rule")):
            fields.append({"kind": "host-field/1", "id": f"{player}.{name}", "field": name,
                           "target": {"kind": "player", "instanceId": player}, "source": "instance",
                           "type": "integer", "unit": "point", "default": 0,
                           "writes": [operation], "view": audience})
    seat = {"row": "playerRef"}
    nodes = [{"id": "participants", "kind": "source", "source": {"kind": "participants"}, "limit": 2,
              "itemType": {"type": "record", "fields": {"playerRef": {"type": "ref", "refKind": "player"}}}}]
    outputs = {"earned": "earned", "oilLoss": "oilLoss"}
    for name in outputs:
        nodes.append({"id": name, "kind": "map", "input": "participants", "limit": 2,
                      "value": {"record": {"playerRef": seat,
                                           "value": {"read": {"receiver": seat, "field": name}}}}})
    pipeline = {"id": "scoreRows", "kind": "collectionPipeline", "version": "collection-pipeline/1",
                "basis": {"kind": "plan_state", "segment": "result", "at": "start"}, "parameters": {},
                "limits": {"sourceRows": 2, "intermediateRows": 2, "groups": 2, "batchRows": 2, "operations": 400},
                "nodes": nodes, "outputs": outputs}
    score = {"kind": "round-score/1", "id": "lighthousePoints", "ruleVersion": "1",
             "placement": {"settlementFlowId": _FLOW, "eventId": "postRound", "segment": "result", "at": "start"},
             "scoreField": "points", "unit": "point", "totalRange": {"min": -4, "max": 4},
             "terms": [{"id": name, "source": {"queryId": "scoreRows", "output": name}, "weight": weight}
                       for name, weight in (("earned", 1), ("oilLoss", -1))],
             "ranking": {"by": "total", "direction": "desc", "ties": "competition"},
             "view": [{"field": name, "audience": "public"} for name in ("roundDelta", "total", "rank")]}
    return [*fields, pipeline, score]


def make_project(variant=False):
    """Return a complete fresh Qt rules project. Only the bid direction differs."""
    definitions, setup = _table()
    states = {
        "eastReady": ["p1"], "westReady": ["p2"], "bid": ["p1", "p2"],
        "eastAward": [], "westAward": [], "tally": [], "close": ["p2"],
    }
    setup["flowStart"] = {"version": "flow-start/1", "flowId": _FLOW, "entryState": "eastReady",
                          "groups": [], "startEvents": [],
                          "states": [{"id": state, "actors": actors, "input": "open" if actors else "locked",
                                      "enterEvents": []} for state, actors in states.items()]}
    setup["observerRules"] = [
        {"kind": "invocation", "id": "oilBid", "audience": dict(_PUBLIC),
         "parameterId": "oil", "options": [0, 1, 2, 3]},
        {"kind": "record", "id": "oilBid", "audience": dict(_PUBLIC),
         "fields": {"responseCount": dict(_PUBLIC)}},
        {"kind": "result", "id": "intermediate", "audience": dict(_PUBLIC),
         "fields": {name: dict(_PUBLIC) for name in ("roundDelta:p1", "roundDelta:p2")}},
        {"kind": "result", "id": "final", "audience": dict(_PUBLIC),
         "fields": {name: dict(_PUBLIC) for name in
                    ("reason", "winner", "rank:p1", "rank:p2", "total:p1", "total:p2",
                     "roundDelta:p1", "roundDelta:p2")}},
    ]
    setup["endRules"] = [{"id": "sealLighthouse", "endInvocationId": "finishMatch", "reason": "灯塔竞标完成",
                          "steps": [{"id": "archiveTrophy", "eventId": "archiveModel", "required": True,
                                     "onFailure": "retry"}],
                          "resultFields": [{"playerId": p, "field": "points"} for p in _SEATS]}]
    flow = {"id": _FLOW, "states": list(states),
            "inputRounds": [{"id": "oilBid", "stateId": "bid", "mode": "all", "participantRefs": list(_SEATS),
                             "collection": {"version": "input-collection/1", "kind": "integer", "field": "oil",
                                            "allowReplace": False, "allowWithdraw": False}}]}
    events, calls = [], []

    def add(event, state, *methods):
        events.append(_event(event, state, methods))
        calls.extend(methods)

    add("lightEast", "eastReady", _transfer("lightEast", "placeEast", "eastSignal", "eastDock", "board"),
        _transition("lightEast", "westReady"))
    add("lightWest", "westReady", _transfer("lightWest", "placeWest", "westSignal", "westDock", "board"),
        _transition("lightWest", "bid"))
    events.append(_decision(variant))
    for event, state, won, lost in (("creditEast", "eastAward", "p1", "p2"),
                                    ("creditWest", "westAward", "p2", "p1")):
        add(event, state,
            _call(event, event + "Earned", "H.WRITE", "player", won, fieldPath="earned", operation="set", value=2),
            _call(event, event + "Loss", "H.WRITE", "player", lost, fieldPath="oilLoss", operation="set", value=2),
            _transition(event, "tally"))
    add("postRound", "tally", _transfer("postRound", "showTrophy", "trophy", "trophyDock", "board"),
        _transition("postRound", "close"))
    add("closeAuction", "close", _transfer("closeAuction", "collectWest", "westSignal", "board", "archive"),
        _call("closeAuction", "finishMatch", "M.END", "match", "$match", reason="normal", source="closeAuction"))
    add("archiveModel", "close", _transfer("archiveModel", "storeModel", "trophy", "board", "archive"))

    document = {"schemaVersion": "0.2.12", "semanticVersion": "0.2.12", "packageId": "lighthouse-bid",
                "revision": 0, "metadata": {"name": "灯塔竞标"}, "definitions": definitions, "initialSetup": setup,
                "flows": [flow], "events": events, "invocations": calls, "queries": _point_rules(),
                "presentation": _layout()}
    return {"format": "cardgame-rules-project", "formatVersion": "1.0.0",
            "document": document, "materialImports": []}
