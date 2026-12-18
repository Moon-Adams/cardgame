"""Presence of a declared field on a constant same-match object reference."""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Set
from typing import TYPE_CHECKING

from rules_v1.model.expression import ArgRef, ExprNode, ExpressionGraph
from rules_v1.model.value import TypedValue

if TYPE_CHECKING:
    from rules_v1.runtime.exit_eval import Snapshot


SAME_MATCH = "self"
FieldAccess = Mapping[tuple[str, str], Set[str]]


def _get_definition_field(definition: object, name: str) -> object:
    return definition.get(name) if isinstance(definition, Mapping) else getattr(definition, name, None)


def locked_fields_for(definitions: Iterable[object], flows: Iterable[object],
                      scopes: set[tuple[str, str]]) -> dict[str, set[str]]:
    """Discover player fields admitted in every flow state using this condition."""
    if not scopes:
        return {}
    by_id = {flow.get("id"): flow for flow in flows if isinstance(flow, Mapping)}
    participants: set[str] | None = None
    for flow_id, state_id in scopes:
        if not flow_id or not state_id:
            return {}
        flow = by_id.get(flow_id, {})
        round_ = next((entry for entry in flow.get("inputRounds") or ()
                       if isinstance(entry, Mapping) and entry.get("stateId") == state_id), {})
        group = {player for player in round_.get("participantRefs") or ()
                 if isinstance(player, str)}
        participants = group if participants is None else participants & group
        if not participants:
            return {}

    result = {}
    for definition in definitions:
        player = _get_definition_field(definition, "id")
        if _get_definition_field(definition, "kind") == "player" and player in participants:
            fields = {field for field in _get_definition_field(definition, "fields") or ()
                      if isinstance(field, str) and field.strip()}
            if fields:
                result[player] = fields
    return result


def allowed_presence_fields(definitions: Iterable[object], initial_setup: Mapping | None,
                            basis: str, *, locked_fields: Mapping[str, Set[str]] | None = None
                            ) -> dict[tuple[str, str], set[str]]:
    """Fields declared for the same boundary the evaluator will actually inspect."""
    if basis == "locked_input":
        return {("player", player): set(fields) for player, fields in (locked_fields or {}).items()
                if fields}
    if basis != "committed_state":
        return {}

    if initial_setup is not None and not isinstance(initial_setup, Mapping):
        return {}
    options = (initial_setup or {}).get("matchOptions", {})
    if not isinstance(options, Mapping):
        return {}
    policies = options.get("regions", {})
    if not isinstance(policies, Mapping):
        return {}
    allowed = {}
    for definition in definitions:
        if _get_definition_field(definition, "kind") != "region":
            continue
        instance = _get_definition_field(definition, "id")
        if not isinstance(instance, str) or not instance:
            continue
        row = policies.get(instance, {})
        visibility = row.get("visibility", {}) if isinstance(row, Mapping) else None
        if not isinstance(visibility, Mapping) or visibility.get("existence", "public") != "public":
            continue
        # Same facets as domain.region.inspect_visible. Presence never reads order/content.
        public = set()
        if visibility.get("identity", "public") == "public":
            public.add("members")
        if visibility.get("count", "public") == "public":
            public.update(("balances", "stocks"))
        fields = _get_definition_field(definition, "fields") or ()
        declared = {field for field in fields if isinstance(field, str)}
        if public & declared:
            allowed[("region", instance)] = public & declared
    return allowed


def _constant(graph: ExpressionGraph, arg: ArgRef, expected: str) -> TypedValue:
    if arg.from_node and arg.literal is None:
        source = graph.node(arg.from_node)
        if source is None or source.kind != "constant" or source.type.type != expected:
            raise ValueError(f"参数 {arg.param or expected} 必须引用 {expected} 常量")
        literal = source.literal
        if (expected == "ref" and literal is not None and isinstance(literal.value, Mapping)
                and source.type.refKind is not None
                and source.type.refKind != literal.value.get("kind")):
            raise ValueError("present 的常量引用种类与类型声明不一致")
    elif arg.from_node is None:
        literal = arg.literal
    else:
        literal = None
    if literal is None or literal.type != expected:
        raise ValueError(f"参数 {arg.param or expected} 必须是 {expected} 常量")
    return literal


def presence_arguments(graph: ExpressionGraph, node: ExprNode) -> tuple[tuple[str, str], str]:
    """Return ((object kind, instance ID), field name) after constant and identity checks."""
    if len(node.args) != 2:
        raise ValueError("present 需要对象引用与字段名")
    if any(arg.param is not None for arg in node.args) and tuple(
            arg.param for arg in node.args) != ("ref", "field"):
        raise ValueError("present 参数顺序必须为 ref、field")
    ref = _constant(graph, node.args[0], "ref").value
    field = _constant(graph, node.args[1], "text").value
    if not isinstance(ref, Mapping) or set(ref) != {"matchId", "kind", "instanceId"}:
        raise ValueError("present 的对象引用缺少本局身份")
    if ref["matchId"] != SAME_MATCH:
        raise ValueError("present 的对象引用必须属于当前对局（matchId=self）")
    kind, instance = ref["kind"], ref["instanceId"]
    if (not isinstance(kind, str) or not kind.strip()
            or not isinstance(instance, str) or not instance.strip()):
        raise ValueError("present 的对象种类和实例 ID 必填")
    if not isinstance(field, str) or not field.strip():
        raise ValueError("present 的字段名必须是非空文本常量")
    return (kind, instance), field


def check_presence(graph: ExpressionGraph, node: ExprNode, allowed: FieldAccess) -> list[str]:
    """Reject a source or field outside the compiler's declared and permitted snapshot."""
    try:
        (kind, instance), field = presence_arguments(graph, node)
    except ValueError as error:
        return [f"节点 {node.id}：{error}"]
    if field not in allowed.get((kind, instance), ()):
        return [f"节点 {node.id}：present 不允许读取 {kind} {instance}.{field}"]
    return []


def evaluate_presence(graph: ExpressionGraph, node: ExprNode, snapshot: Snapshot) -> bool:
    """Test key membership; explicit null or false still means the field exists."""
    try:
        (kind, instance), field = presence_arguments(graph, node)
    except ValueError as error:
        raise KeyError(str(error)) from error
    if graph.basis == "committed_state" and kind == "region":
        buckets = snapshot.values
    elif graph.basis == "locked_input" and kind == "player":
        buckets = snapshot.locked_values
    else:
        raise KeyError(f"present 无法从 {graph.basis} 读取 {kind} 对象")
    bucket = buckets.get(instance)
    if not isinstance(bucket, Mapping):
        raise KeyError(f"present 的对象在当前快照中不可读：{instance}")
    return field in bucket

