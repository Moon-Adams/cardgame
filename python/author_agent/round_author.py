"""Composable native edits for ordered deals, comparisons and conditional repeat."""
from .parameters import STRING, _array, _params

ID = STRING
IDS = _array(ID)
INTEGER = {"type": "integer", "minimum": -9007199254740991, "maximum": 9007199254740991}
TARGET = dict(INTEGER, minimum=1)
PARAM = _params
SPECS = {
    "create_draw_table": ("建立玩家和每人一个选牌区，建立牌堆及弃牌区。按给定的整数字段值依次创建卡实例并摆入牌堆。",
        PARAM(dict(players=IDS, areas=IDS, deck=ID, discard=ID, template=ID, field=ID,
                   values=_array(INTEGER)), "players", "areas", "deck", "discard", "template", "field", "values")),
    "create_comparison_flow": ("新建两人选牌流程。比较两张牌的字段，依次指定大于、小于、相等时加分的区域，空字符串表示不加分。",
        PARAM(dict(flow_id=ID, players=IDS, areas=IDS, field=ID, awards=_array({"type":"string"}),
                   points=TARGET), "flow_id", "players", "areas", "field", "awards", "points")),
    "configure_card_cycle": ("给现有选牌流程设置从牌堆发牌，结算后收回弃牌，不足时重洗。任一计分区达到目标分数结束。"
        "新建比较流程的选牌轮为 draw，结算事件为 settle_gt、settle_lt、settle_eq（带流程 ID 前缀）。",
        PARAM(dict(flow_id=ID, deck=ID, discard=ID, score_regions=IDS, target_score=TARGET,
                   shuffle_first={"type":"boolean"}, input_round=ID, end_events=IDS),
              "flow_id","deck","discard","score_regions","target_score","shuffle_first")),
    "set_score_target": ("只修改现有循环流程的终局目标分数，保留其余规则。",
        PARAM(dict(flow_id=ID, target_score=TARGET), "flow_id", "target_score")),
}


def create_draw_table(project, players, areas, deck, discard, template, field, values):
    from . import creation as c
    if len(players) != len(areas) or len(values) < len(players):
        raise ValueError("每位玩家需要独立的选牌区，牌数至少与人数相同")
    if len(values) > 256:
        raise ValueError("一次最多创建 256 张牌")
    for player in players:
        project = c._edit_definition(project, "player", player, "create")
    for region in [deck, discard, *areas]:
        project = c._edit_definition(project, "region", region, "create",
                                     {"capacity": len(values) if region in (deck, discard) else 1})
    project = c._create_material(project, template, "card")
    project = c._edit_attribute(project, template, field, "add", type="integer", value=0)
    names = [f"{template}_{i+1}" for i in range(len(values))]
    project = c._edit_instances(project, template, names, "card", "append")
    for name, value in zip(names, values):
        project = c._edit_override(project, name, field, "set", value=value)
        project = c._edit_placement(project, name, "set", deck, "face_down")
    return project


OPS = ("gt", "lt", "eq")


def create_comparison_flow(project, flow_id, players, areas, field, awards, points):
    from . import creation as c
    if len(players) != 2 or len(areas) != 2 or len(awards) != len(OPS):
        raise ValueError("比较两个输入需要两位玩家、两个选牌区以及三个比较结果")
    if len(set(players)) < 2 or len(set(areas)) < 2:
        raise ValueError("两名玩家与选牌区必须分别设置")
    if any(area and area not in areas for area in awards):
        raise ValueError("请选择已声明的计分区")
    prefix = flow_id + "_"
    entry = prefix + "input"
    project = c._edit_flow(project, flow_id, "create", [entry, *[prefix + op for op in OPS]])
    project = c._edit_input_round(project, flow_id, {
        "id": "draw", "stateId": entry, "participants": players,
        "cardChoice": {"inputField":"cardId", "regionByPlayer":dict(zip(players,areas))}})
    compare = prefix + "compare"

    def event(current, identity, state):
        return c._edit_event(current, identity, "create",
                             {"flowId":flow_id,"binding":{"state":state},"priority":1})

    project = event(project, compare, entry)
    nodes = [{"id": key, "kind":"read", "type":{"type":"integer"},
              "readFrom":{"selectedCardOf":p,"inputField":"cardId"}, "readField":field}
             for key, p in zip(("left","right"),players)]
    exits = []
    for op in OPS:
        nodes.append({"id":op,"kind":"tool","type":{"type":"bool"},"tool":op,
                      "args":[{"from":"left"},{"from":"right"}]})
        exits.append({"id":op,"flow":flow_id,"state":entry,"target":prefix+op,"condition":op})
    project = c._edit_condition(project, compare, "set_input_graph",
                                graph={"basis":"locked_input","nodes":nodes,"exits":exits})
    for op, area in zip(OPS, awards):
        name = prefix + "settle_" + op
        project = event(project, name, prefix + op)
        if area:
            project = c._create_invocation(project, name+"_award", area, "Z.ADJUST",
                                           {"kind":"balance","key":"score","delta":points}, name, "result")
        project = c._create_invocation(project, name+"_end", "$match", "M.END",
                                       {"source":name,"reason":"normal"}, name, "result")
    return project


def configure_card_cycle(project, flow_id, deck, discard, score_regions, target_score,
                         shuffle_first, input_round="draw", end_events=None):
    from . import creation as c
    doc = project["document"]
    if doc["schemaVersion"] not in ("0.2.11", "0.2.12"):
        raise ValueError("循环发牌需要 0.2.11 工程")
    flow = c._by_id(doc, "flows", flow_id)
    flow["cardCycle"] = dict(version="card-cycle/1", inputRound=input_round,
        deck=deck, discard=discard, scoreRegions=score_regions, targetScore=target_score,
        shuffleFirst=shuffle_first, endEvents=end_events or [flow_id+"_settle_"+op for op in OPS])
    c._require(c.rd.validate_rules_project(project))
    return project


def set_score_target(project, flow_id, target_score):
    from . import creation as c
    flow = c._by_id(project["document"], "flows", flow_id)
    if "cardCycle" not in flow:
        raise ValueError("请先设置循环发牌")
    flow["cardCycle"]["targetScore"] = target_score
    return project


EDITORS = {fn.__name__: fn for fn in (create_draw_table, create_comparison_flow,
                                       configure_card_cycle, set_score_target)}
