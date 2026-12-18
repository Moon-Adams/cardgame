"""Metadata only. Imported assets and files stay local."""
from copy import deepcopy
from ..native_author.rules_invocation import editable_methods, load_catalog


def read_context(project):
    doc = project["document"]
    if (project["format"] != "cardgame-rules-project" or project["formatVersion"] != "1.0.0"
            or (doc["schemaVersion"], doc["semanticVersion"]) not in {
                ("0.2.9", "0.2.9"), ("0.2.11", "0.2.10"), ("0.2.11", "0.2.11"), ("0.2.12", "0.2.12")}):
        raise ValueError("仅支持规则工程 1.0.0，规则/语义 0.2.9/0.2.9、0.2.11/0.2.10、0.2.11/0.2.11 或 0.2.12/0.2.12")
    setup = doc.get("initialSetup") or {}
    definitions = [(o, None) for o in doc.get("definitions", [])]
    for slot in project.get("materialImports", []):
        definitions.extend((o, slot["importId"]) for o in slot.get("materials", []))
    objects = []
    for o, slot in definitions:
        obj = dict(id=o["id"], kind=o.get("kind"), source="definition")
        if slot:
            obj["importId"] = slot
        body = o.get("body") or {}
        if "materialKind" in body:
            obj["materialKind"] = body["materialKind"]
        if "cardAttributes" in body:
            obj["attributes"] = [dict(name=k, type=v["type"])
                                 for k, v in body["cardAttributes"].items()]
        objects.append(obj)
    for kind in ("cards", "materials"):
        objects.extend(dict(id=o["id"], definitionId=o["definitionId"], source=kind)
                       for o in setup.get(kind, []))
    return deepcopy(dict(format=project["format"], formatVersion=project["formatVersion"],
                         schemaVersion=doc["schemaVersion"], semanticVersion=doc["semanticVersion"],
                         packageId=doc["packageId"], objects=objects, placements=setup.get("placements", []),
                         **{key: setup[key] for key in ("landingRules", "finishOrders") if key in setup},
                         flows=doc.get("flows", []), events=doc.get("events", []),
                         invocations=doc.get("invocations", []), queries=doc.get("queries", [])))


def methods():
    return [m for m in editable_methods(load_catalog()) if m["methodId"] == "Z.FACE"]
