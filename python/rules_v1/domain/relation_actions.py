"""relation-actions/1, scoped to explicitly enabled 0.2.11 projects."""
from collections.abc import Mapping

FLAG = {"version": "relation-actions/1"}
REMOVAL = {"version": "region-removal/1"}
TYPES = {"O.OWNER": ("owner", "playerRef|null"), "O.CONTROL": ("controllers", "array<playerRef>")}


def enabled(schema, semantics, setup):
    return schema == semantics in ("0.2.11", "0.2.12") and setup.get("relationActions") == FLAG


def extend_catalog(catalog, *, removal=False, relations=True):
    def extend(method):
        if removal and method["methodId"] == "Z.REMOVE":
            return dict(method, parameters=[{"name": "disposition", "type": "enum<empty>"}])
        if not relations:
            return method
        spec = TYPES.get(method["methodId"])
        if not spec:
            return method
        return dict(method, receiverType="material+region", parameters=[
            {"name": "target", "type": "objectRef"}, {"name": spec[0], "type": spec[1]}])
    return dict(catalog, methods=[extend(method) for method in catalog["methods"]])


def kind_of(setup, identifier):
    table = setup.get("tableSetup") or {}
    if isinstance(table, Mapping) and isinstance(table.get("relations"), list):
        for row in table["relations"]:
            if isinstance(row, Mapping) and row.get("id") == identifier:
                return row.get("kind")
    return None


def problem(method, receiver, params, setup, players, *, from_actor=False):
    identifier = receiver.get("instanceId")
    kind = kind_of(setup, identifier)
    if kind not in ("material", "region") or kind != receiver.get("kind"):
        return "先在「归属与控制」中设置这个物件或区域"
    if params.get("target") != {"kind": kind, "instanceId": identifier}:
        return "动作目标与所选对象不一致"
    name = TYPES[method][0]
    if set(params) != {"target", name}:
        return "请填写所有者或控制者，清除时请明确选择清除"
    value = params[name]
    if method == "O.OWNER":
        if from_actor and value == {"$source": {"source": "actor"}}:
            return None
        if value is not None and (not isinstance(value, str) or value not in players):
            return "请选择本局玩家作为所有者"
    elif (not isinstance(value, list) or any(not isinstance(p, str) or p not in players for p in value)
          or len(value) != len(set(value))):
        return "请选择不同的本局玩家作为控制者"
    return None
