"""原生作者创建环道置业策略时使用的可编辑草案。"""


def _only(items):
    return items[0] if len(items) == 1 else ""


def defaults(project):
    """复用能唯一确认的工程对象，其他引用由作者选择。"""
    document = project.get("document") or {}
    setup = document.get("initialSetup") or {}
    definitions = list(document.get("definitions") or ())
    for snapshot in project.get("materialImports") or ():
        definitions.extend(snapshot.get("materials") or ())
    kinds = {row["id"]: row.get("body", {}).get("materialKind") for row in definitions
             if row.get("kind") == "material"}
    instances = {row["id"]: row["definitionId"] for row in setup.get("materials", ())}
    regions = {row["id"] for row in definitions if row.get("kind") == "region"}
    map_id = _only([key for key, definition in instances.items() if kinds.get(definition) == "map"])
    map_definition = instances.get(map_id)
    ring = next((row.get("body", {}).get("map", {}).get("locations", []) for row in definitions
                 if map_definition and row["id"] == map_definition), [])
    ring = ring[:] if set(ring) <= regions else []
    cash_key = _only([key for key, kind in kinds.items() if kind == "resource"])
    placed = {row["member"]: row["region"] for row in setup.get("placements", ())}
    dice = [key for key, definition in instances.items() if kinds.get(definition) == "die" and key in placed]
    if len(dice) != 2:
        dice = ["", ""]
    store_regions = {store["region"]
                     for row in (setup.get("resourceRules") or {}).get("resources", ())
                     if row.get("definitionId") == cash_key for store in row.get("stores", ())
                     if store.get("kind") == "balance"}
    relations = (setup.get("tableSetup") or {}).get("relations", ())
    seats = []
    for row in definitions:
        if row.get("kind") != "player":
            continue
        player = row["id"]
        pawn = _only([rel["id"] for rel in relations
                      if rel.get("kind") == "material" and rel.get("owner") == player
                      and kinds.get(instances.get(rel["id"])) == "pawn"])
        account = _only([rel["id"] for rel in relations if rel.get("kind") == "region"
                         and rel.get("owner") == player and rel["id"] in store_regions])
        seats.append(dict(playerId=player, pawnId=pawn, cashId=account))
    return dict(kind="estate/1", mapId=map_id, ring=ring, jailRegion="", goToJailRegion="",
                cashKey=cash_key, salary=0, initialCash=0, bail=0,
                dice=dice, seats=seats, properties=[], auction=dict(minimum=1, step=1))

