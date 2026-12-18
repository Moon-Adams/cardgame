"""Host field reads and pure segment candidates. The board owns the value and its history."""
from dataclasses import replace
from ..compiler.host_fields import check_value, FieldError, KIND, key
from ..domain.errors import BusinessFailure


def fields(compiled):
    return {row["id"]: row for row in compiled.readPlans
            if isinstance(row, dict) and row.get("kind") == KIND}


def _reject(reason):
    raise BusinessFailure("BUSINESS-001", reason)


def _identity(runtime, state, row):
    kind, instance, state_id = key(row["target"])
    if kind == "match" and instance == "$match":
        return state.match_id
    if kind == "player" and instance in state.players:
        return instance
    if kind == "material" and instance in state.member_kinds:
        return instance
    if kind == "region" and instance in state.regions:
        return instance
    if kind == "flow" and instance in runtime.flow_states and not runtime._flow_controls.root_finished:
        if state_id is None:
            return runtime.flow_execution_id(instance) or instance
        if runtime.flow_states[instance] == state_id and runtime.flow_instance(instance):
            return runtime.flow_instance(instance)
    _reject(f"{row['field']} 对应的宿主当前不存在")


def _allow(row, state, actor):
    kind, instance, _ = key(row["target"])
    owner = instance if kind == "player" else state.owners.get((kind, instance))
    if row["view"] != "public" and not (row["view"] == "owner" and actor and actor == owner):
        _reject("当前视角无法查看此属性")


def _checked(row, value):
    try:
        check_value(row, value, row["field"])
    except FieldError as exc:
        _reject(str(exc))
    return value


def read_field(runtime, field_id, *, state=None, actor=None, internal=False):
    board = runtime.state if state is None else state
    declarations = fields(runtime.compiled)
    values = {}

    def read(name):
        if name in values:
            return values[name]
        if name not in declarations:
            _reject("找不到此属性")
        row = declarations[name]
        if not internal:
            _allow(row, board, actor)
        entity = _identity(runtime, board, row)
        if row["source"] == "difference":
            left, right = read(row["left"]), read(row["right"])
            value = None if left is None or right is None else left - right
        else:
            value = board.host_values.get(name, {}).get(entity, row.get("initial", row["default"]))
        values[name] = _checked(row, value)
        return value
    return read(field_id)


def plan_write(runtime, state, call, context, segment):
    invocation = runtime._find_invocation(call.invocation_id)
    target = (invocation or {}).get("receiverBinding", {})
    if not invocation and context and call.invocation_id and call.invocation_id.startswith(context.item_id + "/" + segment + "/"):
        target = dict(kind=call.receiver_kind, instanceId=call.receiver_id)
    field = call.params.get("fieldPath")
    row = next((r for r in fields(runtime.compiled).values()
                if key(r["target"]) == key(target) and r["field"] == field), None)
    operation = call.params.get("operation")
    if (not row or key(target)[:2] != (call.receiver_kind, call.receiver_id)
            or row["source"] != "instance" or operation not in row["writes"]):
        _reject("写入需要当前宿主开放相应字段操作")
    entity = _identity(runtime, state, row)
    name = row["id"]
    old = read_field(runtime, name, state=state, internal=True)
    value = call.params.get("value")
    if operation == "reset":
        value = row["reset"]
    elif operation != "set":
        if type(old) is not int or type(value) is not int:
            _reject("请先给空属性设置整数值")
        value = old + (value if operation == "add" else -value)
    _checked(row, value)
    changed = {**state.host_values.get(name, {}), entity: value}
    item = context.item_id if context else ""
    entry = {"fieldId": name, "host": entity, "kind": call.receiver_kind,
             "operation": operation, "before": old, "after": value,
             "invocation": call.invocation_id, "segment": segment,
             "event": context.event_id if context else invocation.get("eventId"),
             "request": item.removeprefix("submit-"), "item": item, "order": len(state.host_history) + 1}
    return replace(state, host_values={**state.host_values, name: changed},
                   host_history=(*state.host_history, entry))


def history(runtime, *, field_id=None, host=None, request=None, operation=None, kind=None,
            limit=50, newest=True, actor=None, internal=False):
    if type(limit) is not int or not 1 <= limit <= 500:
        _reject("请查看 1 至 500 条记录")
    rows = runtime.state.host_history
    declarations = fields(runtime.compiled)
    result = []
    for row in reversed(rows) if newest else rows:
        if any(value is not None and value != row[key] for key, value in
               (("fieldId", field_id), ("host", host), ("request", request),
                ("operation", operation), ("kind", kind))):
            continue
        if not internal:
            try:
                _allow(declarations[row["fieldId"]], runtime.state, actor)
            except BusinessFailure:
                continue
        result.append(dict(row) if internal else {k: row[k] for k in ("fieldId", "before", "after", "operation")})
        if len(result) == limit:
            break
    return result
