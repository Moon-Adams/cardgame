"""Versioned candidates for the native author expression form."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from rules_v1.model import expression
from rules_v1.query import predicates
from rules_v1.query.field_presence import (
    SAME_MATCH, allowed_presence_fields, locked_fields_for, presence_arguments,
)
from rules_v1.query.typed_operations import ARITHMETIC_TOOLS, TYPED_ARITHMETIC_VERSION

from . import material_document as md
from . import rules_query as rq


READ_BASIS_LABELS = {
    "committed_state": "已提交状态",
    "locked_input": "已锁定输入",
    "history": "历史记录",
    "plan_state": "段内工作区",
}


@dataclass(frozen=True)
class ExpressionEdit:
    query_id: str
    operation: str
    draft: Mapping | None = None
    collection: str = "queries"


def _arithmetic_version(project: Mapping) -> bool:
    document = project.get("document")
    return (isinstance(document, Mapping)
            and document.get("schemaVersion") == document.get("semanticVersion") in ("0.2.11", "0.2.12"))


def prepare_typed_node_project(project: Mapping, node: Mapping) -> Mapping:
    """Declare arithmetic on an isolated candidate, before running the ordinary edit."""
    tool = node.get("tool")
    if node.get("kind") != "tool" or not isinstance(tool, str) or tool not in ARITHMETIC_TOOLS:
        return project
    if not _arithmetic_version(project):
        raise ValueError("算术工具需要规则与语义版本均为 0.2.11。")
    setup = project["document"].get("initialSetup", {})
    if not isinstance(setup, Mapping):
        raise ValueError("请先修正开局设置。")
    marker = {"version": TYPED_ARITHMETIC_VERSION}
    if "typedArithmetic" in setup:
        if setup["typedArithmetic"] != marker:
            raise ValueError("开局设置已声明其他算术版本，请先修正该配置。")
        return project
    candidate = md._deep_copy(dict(project))
    candidate["document"].setdefault("initialSetup", {})["typedArithmetic"] = marker
    return candidate


def apply_typed_expression(project: Mapping, edit: ExpressionEdit) -> md.EditResult:
    """Use the existing atomic graph edit and reference diagnostics."""
    node = (edit.draft or {}).get("node")
    if edit.operation in {"add_node", "update_node"} and isinstance(node, Mapping):
        try:
            project = prepare_typed_node_project(project, node)
        except ValueError as error:
            return md.EditResult(None, [md.Diagnostic("$.document.initialSetup.typedArithmetic",
                                                     str(error))])
    return rq.edit_query(
        project, edit.query_id, edit.operation, edit.draft,
        collection=edit.collection)


def available_tools(project: Mapping) -> dict[str, dict[str, object]]:
    version = rq._schema_version(project)
    try:
        tools = expression.load_tools(version, arithmetic=_arithmetic_version(project))
    except ValueError:
        # Only older supported projects inherit the historical directory.
        if not version.startswith("0.1."):
            return {}
        tools = expression.load_tools(expression.DEFAULT_VERSION)
    return {name: spec for name, spec in tools.items()
            if spec["status"] == "implemented"
            and (name in predicates._HANDLERS or name in {"if", "present"})}


@dataclass(frozen=True)
class PresenceChoice:
    kind: str
    instance_id: str
    field: str

    @property
    def label(self) -> str:
        owner = {"region": "区域", "player": "玩家"}.get(self.kind, self.kind)
        return f"{owner} {self.instance_id} · {self.field}"

    def arguments(self) -> list[dict]:
        return [
            {"param": "ref", "literal": {"type": "ref", "value": {
                "matchId": SAME_MATCH, "kind": self.kind, "instanceId": self.instance_id,
            }}},
            {"param": "field", "literal": {"type": "text", "value": self.field}},
        ]


def presence_scopes(project: Mapping, graph: Mapping, *,
                    event_id: str | None = None) -> set[tuple[str, str]]:
    def scope(flow, state):
        return (flow if isinstance(flow, str) else "", state if isinstance(state, str) else "")

    scopes = {scope(row.get("flow"), row.get("state")) for row in graph.get("exits") or []}
    if event_id is not None:
        document = project.get("document") or {}
        event = next((row for row in document.get("events") or []
                      if row.get("id") == event_id), {})
        scopes.add(scope(event.get("flowId"), (event.get("binding") or {}).get("state")))
    return scopes


def presence_choices(project: Mapping, graph: Mapping, *,
                     scopes: set[tuple[str, str]] | None = None) -> list[PresenceChoice]:
    document = project.get("document") or {}
    definitions = document.get("definitions") or ()
    basis = graph.get("basis")
    locked_fields = None
    if basis == "locked_input":
        scopes = presence_scopes(project, graph) if scopes is None else scopes
        locked_fields = locked_fields_for(definitions, document.get("flows") or (), scopes)
    allowed = allowed_presence_fields(
        definitions, document.get("initialSetup"), basis, locked_fields=locked_fields)
    return [PresenceChoice(kind, instance, field)
            for (kind, instance), fields in sorted(allowed.items())
            for field in sorted(fields)]


def existing_presence_choice(graph: Mapping, node_id: str) -> PresenceChoice | None:
    try:
        parsed = expression.from_dict(dict(graph))
        node = parsed.node(node_id)
        if node is not None:
            (kind, instance), field = presence_arguments(parsed, node)
            return PresenceChoice(kind, instance, field)
    except (TypeError, KeyError, ValueError):
        return None
    return None


def _argument_type(nodes: list[Mapping], arg: Mapping) -> dict:
    source = next((node for node in nodes if node["id"] == arg.get("from")), None)
    if source is not None:
        return dict(source.get("type") or {})
    literal = arg.get("literal") or {}
    return {key: literal[key] for key in ("type", "scale") if key in literal}


def tool_result_type(nodes: list[Mapping], tool: str, args: list[Mapping], *,
                     spec: Mapping, previous: Mapping) -> dict:
    result_from = spec.get("resultFrom")
    if result_from:
        index = tuple(spec["params"]).index(result_from)
        declaration = _argument_type(nodes, args[index]) if index < len(args) else {}
        if not declaration:
            raise ValueError("请选择带有明确类型的结果分支。")
        return declaration

    result = spec["result"]
    if tool not in ARITHMETIC_TOOLS | {"sum"}:
        return dict(previous) if previous.get("type") == result else {"type": result}
    declaration = {"type": result}
    if tool in {"add", "sub", "sum"} and args:
        unit = _argument_type(nodes, args[0]).get("unit")
        if unit is not None:
            declaration["unit"] = unit
    return declaration


def prior_nodes(graph: Mapping, node_id: str | None = None) -> list[Mapping]:
    candidates = []
    for node in graph.get("nodes") or []:
        if node["id"] == node_id:
            break
        candidates.append(node)
    return candidates


def argument_nodes(nodes: list[Mapping], tool: str, param: str, *,
                   variadic: bool, arity: int) -> list[Mapping]:
    def accepts(decl):
        kind, item = decl.get("type"), decl.get("itemType")
        if variadic:
            return kind == "bool" or (arity == 1 and kind == "bounded_set" and item == "bool")
        if tool == "not" or (tool == "if" and param == "cond"):
            return kind == "bool"
        if tool == "if":
            return kind in expression.VALUE_TYPES
        if tool in ARITHMETIC_TOOLS:
            return kind == "integer" and (tool in {"add", "sub"} or decl.get("unit") is None)
        if tool in {"lt", "le", "gt", "ge"}:
            return kind in {"integer", "fixed", "enum"}
        if tool in {"consecutive", "consecutive_numeric"}:
            if param == "step":
                return kind == "integer"
            expected = {"integer"} if tool == "consecutive_numeric" else {"text", "enum"}
            return kind == "bounded_set" and item in expected
        if tool in {"min", "max", "sum"}:
            return kind == "bounded_set" and item == "integer"
        if tool in {"count", "all_equal", "all_distinct"} or (tool == "contains" and param == "allowed"):
            return kind == "bounded_set"
        return True

    return [node for node in nodes if accepts(node.get("type") or {})]


@dataclass(frozen=True)
class ReadChoice:
    source: str | dict
    field: str
    declaration: dict | None

    @property
    def label(self) -> str:
        if isinstance(self.source, dict):
            name = f"{self.source['selectedCardOf']} 的已锁定选牌（{self.source['inputField']}）"
        else:
            name = self.source
        kind = (self.declaration or {}).get("type")
        return f"{name} · {self.field}" + (f" · {kind}" if kind else "")


def read_choices(project: Mapping, graph: Mapping, *, event_id: str | None = None
                 ) -> list[ReadChoice]:
    """Use current project references. Generic graphs hide card-instance fields.

    An event's existing private read is preserved on reopen. Creating qualifications
    from hidden card fields requires an explicit runtime visibility contract.
    """
    basis = graph.get("basis")
    if basis not in READ_BASIS_LABELS:
        return []
    document = project.get("document") or {}
    owner_graph = next(
        ((event.get("condition") or {}).get("graph") for event in document.get("events") or []
         if event.get("id") == event_id), None)
    context = rq._project_context(project, owner_graph or graph)
    if basis in ("plan_state", "history"):
        fields = allowed_presence_fields(document.get("definitions") or (),
                                         document.get("initialSetup"), "committed_state")
        return [ReadChoice(region, "members", {"type": "bounded_set", "itemType": "text"})
                for (_, region), names in sorted(fields.items()) if "members" in names]
    modern = rq._schema_version(project) in ("0.2.11", "0.2.12")
    if basis == "committed_state" and modern:
        definitions = document.get("definitions") or ()
        regions = {row["id"] for row in definitions if row.get("kind") == "region" and row.get("id")}
        allowed = allowed_presence_fields(definitions, document.get("initialSetup"), basis)
        return [ReadChoice(source, field, {"type": "bounded_set", "itemType": "text"}
                           if source in regions else None)
                for source, fields in sorted(context["definitions"].items())
                for field in sorted(fields)
                if source not in regions or (field == "members" and field in allowed.get(("region", source), ()))]
    if basis == "committed_state":
        return [ReadChoice(source, field, None)
                for source, fields in sorted(context["definitions"].items())
                for field in sorted(fields)]
    if basis == "locked_input" and modern:
        scopes = presence_scopes(project, graph, event_id=event_id)
        definitions, flows = document.get("definitions") or (), document.get("flows") or ()
        # 新图先建读取节点，接出口后再按该状态的实际参与者校验。
        if scopes:
            locked = locked_fields_for(definitions, flows, scopes)
        else:
            locked = {}
            for flow in flows:
                for row in flow.get("inputRounds") or ():
                    locked.update(locked_fields_for(definitions, flows, {(flow.get("id"), row.get("stateId"))}))
        direct = [ReadChoice(player, field, None) for player, names in sorted(locked.items())
                  for field in sorted(names)]
        if not owner_graph:
            return direct
        fields = sorted({field for attrs in context["card_fields"].values() for field in attrs})
        pairs = sorted((player, field) for player, field in context["choices"]
                       if player and field)
        return direct + [ReadChoice({"selectedCardOf": player, "inputField": input_field}, field, None)
                for player, input_field in pairs for field in fields]
    return []


def exit_choices(project: Mapping, graph: Mapping) -> tuple[dict[str, list[str]], list[str]]:
    flows = rq._project_context(project, graph)["flows"]
    return ({flow: sorted(states) for flow, states in sorted(flows.items())},
            [node["id"] for node in graph.get("nodes") or []
             if (node.get("type") or {}).get("type") == "bool"])

