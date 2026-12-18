"""Bind the round command to the beginning of a saved settlement result."""
from copy import deepcopy
from functools import cache
import json

from jsonschema import Draft202012Validator

from .collection_batch import digest
from .host_fields import FieldError
from ..model.loader import schema_dir_for_version

KIND = "round-score/1"


@cache
def validator(name):
    schema = json.loads((schema_dir_for_version("0.2.12") / "round-score-v1.schema.json").read_bytes())
    return Draft202012Validator({**schema, "$ref": "#/$defs/" + name})


def compile_scores(doc, fields, collections):
    queries = doc.get("queries", ())
    if not any(q.get("kind") == KIND for q in queries):
        return []
    events = {event["id"]: event for event in doc["events"]}
    players = [d["id"] for d in doc["definitions"] if d["kind"] == "player"]
    pipelines = {q["id"]:q for q in collections}
    bound, owned, plans = set(), set(), []
    for i, q in enumerate(queries):
        if q.get("kind") != KIND:
            continue
        path = f"/queries/{i}"
        error = next(validator("AuthorRoundScore").iter_errors(q), None)
        if error:
            raise FieldError(path + error.json_path[1:], error.message)
        placement = q["placement"]
        key = placement["eventId"]
        event = events.get(key)
        if (not event or key in bound or event["flowId"] != placement["settlementFlowId"]
                or "resultInvocationIds" not in (event.get("segments") or {})):
            raise FieldError(path + "/placement", "请选择本流程中已配置且未绑定其他积分规则的结果段")
        if sum(r.get("id") == q["id"] for r in queries) != 1 or q["totalRange"]["max"] < q["totalRange"]["min"]:
            raise FieldError(path, "请检查积分规则编号及范围")
        name = q["scoreField"]
        targets = {r["target"]["instanceId"]:r for r in fields
                   if r["target"]["kind"] == "player" and r["field"] == name}
        if not players or name in owned:
            raise FieldError(path, "积分字段已被使用，或工程还没有玩家")
        total_view = next((v["audience"] for v in q["view"] if v["field"] == "total"), None)
        for player in players:
            field = targets.get(player)
            if field and (field["view"] == "public" and total_view != "public"
                          or field["view"] == "owner" and not total_view):
                raise FieldError(path + "/view", f"请同步收窄 {player} 的积分属性可见范围，或在结果中开放总分")
            if (not field or field["type"] != "integer" or field.get("unit") != q["unit"]
                    or field.get("nullable") or field["source"] != "instance"
                    or "add" not in field["writes"] or type(field["default"]) is not int):
                raise FieldError(path + "/scoreField", f"请为 {player} 设置同单位、可增加、有初值的整数属性 {name}")
        for call in doc["invocations"]:
            if (call["methodBinding"]["methodId"] == "H.WRITE" and call["receiverBinding"]["kind"] == "player"
                    and call["parameters"]["fieldPath"] == name):
                raise FieldError(path, "积分字段由轮结算统一写入，请移除其他写入")
        count = len(event["segments"]["resultInvocationIds"])
        extra = sum(len(players) for r in (doc.get("initialSetup") or {}).get("compareRules", ())
                    if r.get("eventId") == key and r.get("operation") == "award")
        for pipeline in collections:
            for t in pipeline["compiled"]["batchTemplates"]:
                batch = t["batch"]
                anchor = batch["placement"]
                if anchor["eventId"] == key and anchor["segment"] == "result":
                    extra += t["maxRows"]
                if batch["methodId"] == "H.WRITE" and t["rowType"]["fields"][batch["receiver"]["field"]]["refKind"] == "player":
                    attr = batch["arguments"]["fieldPath"]
                    if attr.get("value") == name or (attr.get("source") == "query" and name in
                            pipeline["compiled"]["nodeTypes"][pipeline["outputs"][attr["output"]]]["candidates"]):
                        raise FieldError(path, "积分字段已由集合动作写入")
        if count + extra + len(players) > 128:
            raise FieldError(path, "积分和本段其他动作合计超过 128 项")
        terms = set()
        for j, term in enumerate(q["terms"]):
            source = term["source"]
            p = pipelines.get(source["queryId"])
            loc = f"{path}/terms/{j}"
            if (term["id"] in terms or not p or p["parameters"] or source["output"] not in p["outputs"]
                    or p["basis"] not in ({"kind":"committed_state"}, {"kind":"plan_state","segment":"result","at":"start"})):
                raise FieldError(loc, "请指定唯一计分项和无参数的已提交或结果段起点查询")
            out = p["compiled"]["nodeTypes"][p["outputs"][source["output"]]]
            row = out.get("item", {})
            columns = row.get("fields", {})
            if (out["type"] != "list" or set(columns) != {"playerRef", "value"}
                    or columns["playerRef"] != {"type":"ref", "refKind":"player"}
                    or columns["value"]["type"] != "integer" or columns["value"].get("unit",q["unit"]) != q["unit"]):
                raise FieldError(loc, "输出需要逐人列出 playerRef 和同单位整数 value")
            terms.add(term["id"])
        view = [v["field"] for v in q["view"]]
        if len(set(view)) != len(view) or any(v.startswith("term.") and v[5:] not in terms for v in view):
            raise FieldError(path + "/view", "请检查重复或缺少来源的展示项")
        plan = dict(deepcopy(q), compiled=dict(authorDigest=digest(doc),scoreFieldIds=[targets[k]["id"] for k in players]))
        plan["compiled"]["planDigest"] = digest(plan)
        plans.append(plan)
        owned.add(name)
        bound.add(key)
    return plans
