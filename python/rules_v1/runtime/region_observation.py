"""Read the observer's current projection. Never select from the hidden member list."""
from ..domain import region
from ..domain.errors import BusinessFailure
from ..model.identity import ObjectRef


def observe(runtime, player_id):
    if player_id not in runtime.state.players:
        raise BusinessFailure("BUSINESS-001", "请选择本局玩家")
    view = runtime.project(ObjectRef(runtime.state.match_id, "player", player_id))
    visible = set(map(tuple, view.visibleRegions))
    result = {}
    for key, current in runtime.state.regions.items():
        row = region.inspect_visible(runtime.state, key, player_id)
        if row is None:
            continue
        if "members" in row:
            members = [ident for ident in row["members"] if (ident, key) in visible]
            row["members"] = members
            row["ordered"] = bool(current.ordered and region.allows_observation(
                runtime.state, current, player_id, "order"))
            row["facing"] = {ident: side for ident, side in row.get("facing", {}).items()
                             if ident in members}
        result[key] = row
    return result


def select(row, mode, *, member=None, index=1):
    members = row.get("members")
    if not isinstance(members, list):
        raise BusinessFailure("BUSINESS-001", "该玩家看不到物件名称")
    if mode == "all":
        return tuple(members)
    if mode == "member":
        return (member,) if member in members else ()
    if mode in ("face_up", "face_down"):
        return tuple(key for key in members if row.get("facing", {}).get(key) == mode)
    if mode not in ("first", "last", "index") or not row.get("ordered"):
        raise BusinessFailure("BUSINESS-001", "此处无法按顺序选取")
    if type(index) is not int or index < 1:
        raise BusinessFailure("BUSINESS-001", "序号从 1 开始")
    if mode == "first":
        return tuple(members[:1])
    if mode == "last":
        return tuple(members[-1:])
    return tuple(members[index-1:index])
