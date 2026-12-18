"""Build a portable Qt project with an independent material source and private hands."""
from pathlib import Path
from runpy import run_path

from native_author import material_document as md, rules_document as rd


def face(key, label, color, attributes):
    style = dict(text=label, backgroundColor=color, color="#fffaf3")
    appearance = dict(version="1.0.0", forms=[dict(formId="front", faces=[
        dict(faceId="default", displayName=label, style=style)])])
    return dict(id=key, kind="material", body=dict(materialKind="card",
                cardAttributes=attributes, appearance=appearance))


def project(name, labels, assets, cards, rules, import_id):
    people = list(labels)
    hands = {player: player + "手牌" for player in people}
    deck, discard = rules["deck"], rules["discard"]
    rules["seats"] = [dict(playerId=p, handId=z) for p, z in hands.items()]
    definitions = [dict(id=p, kind="player", name=labels[p]) for p in people]
    regions = {**{zone: labels[p] + "手牌" for p, zone in hands.items()}, deck: deck, discard: discard}
    definitions.extend(dict(kind="region", id=k, name=label, fields=["members"],
                            body=dict(capacities=dict(members=len(cards)))) for k, label in regions.items())
    owners = [dict(kind="region", id=zone, owner=p, controllers=[p]) for p, zone in hands.items()]
    areas = {zone: dict(visibility={key: "owner" for key in ("identity", "front", "back", "order")})
             for zone in hands.values()}
    areas[deck] = dict(visibility={key: "hidden" for key in ("identity", "front", "back", "order")})
    flow, leaf = "轮流操作", "出牌回合"
    config = dict(version="turn-policy/1", flowId=flow, stateId=leaf, players=people, rules=rules)
    setup = dict(cards=cards, placements=[dict(member=c["id"], region=deck, facing="face_up") for c in cards],
                 tableSetup=dict(version="table-setup/1", seats=labels, relations=owners),
                 matchOptions=dict(version="match-options/1", regions=areas), turnPolicy=config,
                 flowStart=dict(version="flow-start/1", flowId=flow, entryState=leaf, groups=[],
                                startEvents=[], states=[dict(id=leaf, actors=people, input="open", enterEvents=[])]))
    document = dict(schemaVersion="0.2.12", semanticVersion="0.2.12", packageId=name,
                    metadata=dict(name=name), revision=1, definitions=definitions, initialSetup=setup,
                    flows=[dict(id=flow, states=[leaf])], events=[], invocations=[])
    materials = md.empty_material_package(name + "物料", 1)
    materials["materials"] = assets
    editor = dict(format="cardgame-rules-project", formatVersion="1.0.0", document=document,
                  materialImports=[rd.build_snapshot(materials, import_id)])
    return materials, editor


def export(pair, folder, name):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    material, editor = pair
    dest = folder / (name + "·物料.json")
    if dest.exists():
        raise FileExistsError(dest)
    result = md.save_material_package(material, dest)
    assert result.ok, result.diagnostics
    helper = Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg2/p10/export_qt.py"
    run_path(str(helper))["save_export"](editor, folder, name)
