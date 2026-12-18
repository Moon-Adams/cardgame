"""通过常规规则工程事务编辑本局参数和区域规则。"""
from collections.abc import Iterable, Mapping
from copy import deepcopy

from rules_v1.domain.match_options import VERSION, check_match_options

from . import material_document as md
from . import rules_document as rd


def match_option_definitions(project: Mapping) -> list[Mapping]:
    """使用与规则装配相同的定稿材料定义形状。"""
    definitions = list(project["document"].get("definitions") or ())
    for snapshot in project.get("materialImports") or ():
        definitions.extend({"kind": "material", "id": row["id"], "body": row.get("body") or {}}
                           for row in snapshot.get("materials") or ())
    return definitions


def match_options_diagnostics(document: Mapping, path: str,
                              definitions: Iterable | None = None) -> list[md.Diagnostic]:
    setup = document.get("initialSetup")
    if not isinstance(setup, Mapping):
        return []
    return [md.Diagnostic(f"{path}.{field}", reason) for field, reason in
            check_match_options(document.get("schemaVersion"), setup,
                                (document.get("definitions") or ())
                                if definitions is None else definitions)]


def apply_match_options(project: Mapping, edit: Mapping,
                        member_limits: Mapping[str, int | None] | None = None) -> md.EditResult:
    candidate = deepcopy(dict(project))
    document = candidate["document"]
    setup = document.get("initialSetup") or {}
    if edit != {"version": VERSION} or "matchOptions" in setup or member_limits:
        document["initialSetup"] = setup
        setup["matchOptions"] = deepcopy(dict(edit))
    regions = {definition["id"]: definition for definition in document.get("definitions", ())
               if definition["kind"] == "region"}
    for identifier, limit in (member_limits or {}).items():
        if identifier not in regions or (limit is not None and (type(limit) is not int or limit < 0)):
            return md.EditResult(None, [md.Diagnostic(
                f"$.document.definitions.{identifier}.body.capacities.members", "区域或成员容量无效")])
        definition = regions[identifier]
        body = dict(definition.get("body") or {})
        capacities = dict(body.get("capacities") or {})
        if limit is None:
            capacities.pop("members", None)
        else:
            capacities["members"] = limit
        if capacities:
            body["capacities"] = capacities
        else:
            body.pop("capacities", None)
        definition["body"] = body
    problems = rd.validate_rules_project(candidate)
    return md.EditResult(None if problems else candidate, problems)
