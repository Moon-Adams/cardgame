"""Direct references to locally defined players and regions in an author project."""
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace

from . import rules_assembly


@dataclass(frozen=True, slots=True)
class Reference:
    parent: Mapping | list
    key: str | int
    path: str
    map_key: bool = False
    frozen: bool = False

    def conflicts_with(self, new_id: str) -> bool:
        return (self.map_key or isinstance(self.parent, (tuple, list))) and new_id in self.parent

    def rename(self, new_id: str) -> None:
        if self.map_key:
            # Preserve presentation/selection order while replacing this map key.
            items = list(self.parent.items())
            self.parent.clear()
            self.parent.update((new_id if key == self.key else key, value)
                               for key, value in items)
        else:
            self.parent[self.key] = new_id


def _mapping(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _array(value) -> list | tuple:
    return value if isinstance(value, (list, tuple)) else []


def _records(parent, key, path) -> Iterator[tuple[Mapping, str]]:
    for index, entry in enumerate(_array(parent.get(key))):
        if isinstance(entry, Mapping):
            yield entry, f"{path}{key}[{index}]"


def _field(parent, key, path, wanted) -> Iterator[Reference]:
    if parent.get(key) == wanted:
        yield Reference(parent, key, path)


def _members(values, path, wanted) -> Iterator[Reference]:
    for index, value in enumerate(_array(values)):
        if value == wanted:
            yield Reference(values, index, f"{path}[{index}]")


def _map_keys(value, path, wanted) -> Iterator[Reference]:
    if wanted in value:
        yield Reference(value, wanted, f"{path}[{wanted!r}]", map_key=True)


def _value(parent, key, path, kind, wanted) -> Iterator[Reference]:
    yield from _field(parent, key, path, wanted)
    value = _mapping(parent.get(key))
    if kind == "region":
        yield from _field(value, "region", path + ".region", wanted)
    if kind == "player":
        yield from _field(value, "player", path + ".player", wanted)
    if value.get("kind") == kind:
        yield from _field(value, "definitionId", path + ".definitionId", wanted)
        if "matchId" not in value:
            yield from _field(value, "instanceId", path + ".instanceId", wanted)


def _attribute_values(record) -> Mapping:
    return _mapping(_mapping(record.get("body")).get("cardAttributes"))


def _attribute_refs(parent, key, path, declaration, kind, wanted) -> Iterator[Reference]:
    if declaration.get("refKind") != kind:
        return
    if declaration.get("type") == "ref":
        yield from _value(parent, key, path, kind, wanted)
    elif declaration.get("type") == "bounded_set" and declaration.get("itemType") == "ref":
        yield from _members(parent.get(key), path, wanted)


def _defaults(record, path, kind, wanted) -> Iterator[Reference]:
    for name, raw in _attribute_values(record).items():
        declaration = _mapping(raw)
        key = "default" if "default" in declaration else "members"
        yield from _attribute_refs(declaration, key, f"{path}.body.cardAttributes[{name!r}].{key}",
                                   declaration, kind, wanted)


def _opening(document, templates, kind, wanted) -> Iterator[Reference]:
    setup = _mapping(document.get("initialSetup"))
    if kind == "region":
        regions = _mapping(_mapping(setup.get("matchOptions")).get("regions"))
        yield from _map_keys(regions, "initialSetup.matchOptions.regions", wanted)
        yield from _members(_mapping(setup.get("attachedCapacity")).get("includeIn"),
                            "initialSetup.attachedCapacity.includeIn", wanted)
    if kind == "player":
        start = _mapping(setup.get("flowStart"))
        for state, path in _records(start, "states", "initialSetup.flowStart."):
            yield from _members(state.get("actors"), path + ".actors", wanted)
    table = _mapping(setup.get("tableSetup"))
    if kind == "player":
        yield from _map_keys(_mapping(table.get("seats")), "initialSetup.tableSetup.seats", wanted)
    for relation, path in _records(table, "relations", "initialSetup.tableSetup."):
        if kind == "player":
            yield from _field(relation, "owner", path + ".owner", wanted)
            yield from _members(relation.get("controllers"), path + ".controllers", wanted)
        elif kind == "region" and relation.get("kind") == "region":
            yield from _field(relation, "id", path + ".id", wanted)
    if kind == "region":
        for placement, path in _records(setup, "placements", "initialSetup."):
            yield from _field(placement, "region", path + ".region", wanted)
    for collection in ("cards", "materials"):
        for instance, path in _records(setup, collection, "initialSetup."):
            declarations = templates.get(instance.get("definitionId"), {})
            values = _mapping(instance.get("values"))
            for name in values:
                if name not in declarations:
                    continue
                yield from _attribute_refs(values, name, f"{path}.values[{name!r}]",
                                           _mapping(declarations[name]), kind, wanted)


def _flows(document, kind, wanted) -> Iterator[Reference]:
    for flow, path in _records(document, "flows", ""):
        for row, spot in _records(flow, "inputRounds", path + "."):
            choice = _mapping(row.get("cardChoice"))
            by_player = _mapping(choice.get("regionByPlayer"))
            map_path = spot + ".cardChoice.regionByPlayer"
            if kind == "player":
                yield from _members(row.get("participantRefs"), spot + ".participantRefs", wanted)
                yield from _map_keys(by_player, map_path, wanted)
            else:
                for player in by_player:
                    yield from _field(by_player, player, f"{map_path}[{player!r}]", wanted)
        if kind == "region":
            cycle = _mapping(flow.get("cardCycle"))
            for key in ("deck", "discard"):
                yield from _field(cycle, key, f"{path}.cardCycle.{key}", wanted)
            yield from _members(cycle.get("scoreRegions"), path + ".cardCycle.scoreRegions", wanted)


def _graphs(document, kind, wanted) -> Iterator[Reference]:
    graphs = []
    for event, path in _records(document, "events", ""):
        condition = _mapping(event.get("condition"))
        graphs.append((_mapping(condition.get("graph")), path + ".condition.graph"))
    for collection in ("queries", "patterns"):
        for entry, path in _records(document, collection, ""):
            graphs.append((_mapping(entry.get("expression")), path + ".expression"))
    for graph, path in graphs:
        for node, spot in _records(graph, "nodes", path + "."):
            if node.get("kind") == "read":
                yield from _field(node, "readFrom", spot + ".readFrom", wanted)
                if kind == "player":
                    yield from _field(_mapping(node.get("readFrom")), "selectedCardOf",
                                      spot + ".readFrom.selectedCardOf", wanted)


def _presentation(document, kind, wanted) -> Iterator[Reference]:
    if kind == "region":
        for view, path in _records(document, "resultViews", ""):
            if view.get("kind") == "compareResult":
                for field, spot in _records(view, "fields", path + "."):
                    if field.get("source") == "score":
                        yield from _field(field, "regionId", spot + ".regionId", wanted)

    presentation = _mapping(document.get("presentation"))
    if kind == "region":
        for element, path in _records(presentation, "elements", "presentation."):
            binding = _mapping(element.get("binding"))
            yield from _field(_mapping(binding.get("regionRef")), "id",
                              path + ".binding.regionRef.id", wanted)
    else:
        for visibility, path in _records(presentation, "actorVisibility", "presentation."):
            yield from _members(visibility.get("actors"), path + ".actors", wanted)


def _parameter_values(invocation, path) -> Iterator[tuple[str, Mapping, str, str]]:
    parameters = invocation.get("parameters")
    if isinstance(parameters, Mapping):
        for key in parameters:
            yield key, parameters, key, f"{path}.parameters.{key}"
    else:
        for entry, spot in _records(invocation, "parameters", path + "."):
            for key in entry:
                yield key, entry, key, f"{spot}.{key}"


def _invocations(document, kind, wanted) -> Iterator[Reference]:
    invocations = list(_records(document, "invocations", "document."))
    if not invocations:
        return
    # 动作参数取编译时使用的目录。快照的依赖声明另按发布版本核验。
    catalog, _ = rules_assembly.catalog_for_version(document.get("schemaVersion"))
    parameter_types = {
        method.get("methodId"): {
            param.get("name"): param.get("type")
            for param, _ in _records(method, "parameters", "")
        }
        for method, _ in _records(catalog or {}, "methods", "")
    }
    # 早期目录只列方法名。沿用首版参数表中同一方法的引用槽，
    # 如 Z.TRANSFER.target.region；这一步不向旧版开放任何新方法。
    if document.get("schemaVersion") in {"0.1.0", "0.1.1", "0.1.2"}:
        signatures, _ = rules_assembly.catalog_for_version("0.1.3")
        for method in signatures["methods"]:
            key = method["methodId"]
            if key in parameter_types and not parameter_types[key]:
                parameter_types[key] = {p["name"]: p["type"] for p in method.get("parameters", [])}
    ref_type = f"{kind}Ref"
    for invocation, path in invocations:
        receiver = _mapping(invocation.get("receiverBinding"))
        if receiver.get("kind") == kind:
            yield from _field(receiver, "instanceId", path + ".receiverBinding.instanceId", wanted)
        method_id = _mapping(invocation.get("methodBinding")).get("methodId")
        types = parameter_types.get(method_id, {}) if isinstance(method_id, str) else {}
        for name, parent, key, spot in _parameter_values(invocation, path):
            param_type = types.get(name)
            if method_id in ("M.CREATE_T", "M.CREATE_Z") and name == "definitionId" and kind == (
                    "material" if method_id == "M.CREATE_T" else "region"):
                yield from _field(parent, key, spot, wanted)
            elif method_id == "M.CREATE_T" and name == "regionId" and kind == "region":
                yield from _field(parent, key, spot, wanted)
            elif method_id == "O.CONTROL" and name == "controllers" and kind == "player":
                yield from _members(parent[key], spot, wanted)
            elif method_id in ("O.OWNER", "O.CONTROL") and name == "target" and _mapping(parent[key]).get("kind") == kind:
                yield from _field(parent[key], "instanceId", spot + ".instanceId", wanted)
            elif param_type == ref_type:
                yield from _value(parent, key, spot, kind, wanted)
            elif param_type in (f"bounded_set<{ref_type}>", f"array<{ref_type}>"):
                yield from _members(parent[key], spot, wanted)
            elif param_type == f"map<{ref_type},seat>":
                yield from _map_keys(_mapping(parent[key]), spot, wanted)


def direct_references(project: Mapping, kind: str, wanted: str) -> Iterator[Reference]:
    document = _mapping(project.get("document"))
    templates = {}
    for snapshot, path in _records(project, "materialImports", ""):
        dependencies = _mapping(snapshot.get("dependencies"))
        for ref in _members(dependencies.get("definitions"), path + ".dependencies.definitions", wanted):
            yield replace(ref, frozen=True)
        for record, spot in _records(snapshot, "materials", path + "."):
            templates[record.get("id")] = _attribute_values(record)
            for ref in _defaults(record, spot, kind, wanted):
                yield replace(ref, frozen=True)

    for record, path in _records(document, "definitions", ""):
        templates[record.get("id")] = _attribute_values(record)
        yield from _defaults(record, path, kind, wanted)
    yield from _opening(document, templates, kind, wanted)
    yield from _invocations(document, kind, wanted)
    yield from _flows(document, kind, wanted)
    yield from _graphs(document, kind, wanted)
    yield from _presentation(document, kind, wanted)
