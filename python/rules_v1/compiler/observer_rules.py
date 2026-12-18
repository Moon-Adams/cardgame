"""Compile author I6 disclosure rules into private observer read plans."""
from copy import deepcopy
import json
import math

from .host_fields import FieldError, LIMIT

KIND = "observer/1"
REGION_FACETS = ("countAudience", "positionAudience", "identityAudience")
ROW_KEYS = {
    "group": {"players"},
    "region": {"audience", "fields", *REGION_FACETS},
    "invocation": {"audience", "parameterId", "positionMode", "options"},
    "record": {"audience", "fields"},
    "result": {"audience", "fields"},
}


def _id(value):
    return isinstance(value, str) and bool(value.strip())


def _scalar(value):
    return value is None or type(value) in (str, bool) or (
        type(value) is int and abs(value) <= LIMIT
        or type(value) is float and math.isfinite(value)
    )


def _audience(value, path, players, groups):
    if isinstance(value, dict):
        kind = value.get("kind")
        if kind == "public" and set(value) == {"kind"}:
            return
        if kind == "player" and set(value) == {"kind", "playerId"}:
            if _id(value["playerId"]) and value["playerId"] in players:
                return
        if kind == "group" and set(value) == {"kind", "groupId"}:
            if _id(value["groupId"]) and value["groupId"] in groups:
                return
    raise FieldError(path, "请选择公开、已定义玩家或已定义分组")


def compile_observers(doc):
    """Return trusted readPlans. The author block is stripped before ordinary compilation."""
    path = "/initialSetup/observerRules"
    rows = (doc.get("initialSetup") or {}).get("observerRules", [])
    if not isinstance(rows, list):
        raise FieldError(path, "请用列表保存观察者规则")
    if not rows:
        return []

    definitions = doc.get("definitions", ())
    players = {d["id"] for d in definitions if d.get("kind") == "player"}
    regions = {d["id"] for d in definitions if d.get("kind") == "region"}
    rounds = {entry.get("id"): entry for flow in doc.get("flows", ())
              for entry in flow.get("inputRounds") or ()}
    groups = {row["id"] for row in rows if isinstance(row, dict)
              and row.get("kind") == "group" and _id(row.get("id"))}
    found, result = set(), []
    for i, row in enumerate(rows):
        where = f"{path}/{i}"
        if not isinstance(row, dict) or not _id(row.get("kind")) or not _id(row.get("id")):
            raise FieldError(where, "请选择观察者规则类型并填写编号")
        kind, key = row["kind"], row["id"]
        if kind not in ROW_KEYS or set(row) - {"kind", "id"} - ROW_KEYS[kind]:
            raise FieldError(where, "此规则含不支持的类型或字段")
        if (kind, key) in found:
            raise FieldError(where + "/id", "同类型观察者规则编号重复")
        found.add((kind, key))
        if kind == "group":
            seats = row.get("players")
            if (not isinstance(seats, list) or not seats
                    or any(not _id(seat) or seat not in players for seat in seats)
                    or len(set(seats)) != len(seats)):
                raise FieldError(where + "/players", "请选择不同的已定义玩家")
        else:
            _audience(row.get("audience"), where + "/audience", players, groups)
        if kind == "region":
            if key not in regions:
                raise FieldError(where + "/id", "请选择已定义区域")
            for name in REGION_FACETS:
                if name in row:
                    _audience(row[name], where + "/" + name, players, groups)
        fields = row.get("fields", {})
        if not isinstance(fields, dict) or any(not _id(name) for name in fields):
            raise FieldError(where + "/fields", "请为命名字段逐项配置受众")
        for name, audience in fields.items():
            _audience(audience, where + "/fields/" + name, players, groups)
        if kind == "result" and key not in ("intermediate", "final"):
            raise FieldError(where + "/id", "请选择阶段结果或最终结果")
        if kind == "invocation":
            _validate_input_rule(row, rounds.get(key), where)
        result.append({**deepcopy(row), "ruleKind": kind, "kind": KIND})
    return result


def _validate_input_rule(row, declaration, path):
    if declaration is None:
        raise FieldError(path + "/id", "请选择已定义的输入轮")
    card = declaration.get("cardChoice") or {}
    collection = declaration.get("collection") or {}
    field = card.get("inputField") or collection.get("field")
    if not _id(row.get("parameterId")) or field and row["parameterId"] != field:
        raise FieldError(path + "/parameterId", "请填写与该输入轮匹配的参数")
    mode = row.get("positionMode", "instance")
    if mode not in ("instance", "position") or mode == "position" and not card:
        raise FieldError(path + "/positionMode", "只有选牌轮可以锁定原匿名位置")
    values = row.get("options")
    if card or collection.get("kind") == "piece":
        if "options" in row:
            raise FieldError(path + "/options", "候选来自本轮当前区域")
    elif collection and collection.get("kind") != "integer":
        raise FieldError(path + "/id", "此输入轮需要组合候选")
    elif (not isinstance(values, list) or not values
          or any(not _scalar(value) or collection and type(value) is not int for value in values)
          or len({json.dumps(value) for value in values}) != len(values)):
        raise FieldError(path + "/options", "请设置互不重复的公开标量选项")

