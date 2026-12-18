"""Plan the visits and owner field change for one selected branch."""
from types import SimpleNamespace

from ..compiler.branch_routes import KIND
from ..domain.errors import BusinessFailure
from ..query.map import MapState
from .host_fields import plan_write
from .path_rules import advance_exact


def rule_for(runtime, invocation_id):
    return next((row for row in runtime.compiled.readPlans
                 if isinstance(row, dict) and row.get("kind") == KIND
                 and row["invocationId"] == invocation_id), None)


def owner_of(owners, piece):
    return owners.get(("material", piece)) or owners.get(("pawn", piece))


def visits(rule, start, steps):
    """Return the locations to visit and whether this roll exactly reaches the finish."""
    path = next(row["locations"] for row in rule["paths"] if row["id"] == rule["pathId"])
    if start not in path or start == rule["finish"]:
        raise BusinessFailure("BUSINESS-001", "棋子须从所选分叉路径的未完成地点出发")
    remaining = len(path) - 1 - path.index(start)
    if steps > remaining and rule["overshoot"] == "stay":
        return (), False
    if steps > rule["limit"]:
        raise BusinessFailure("BUSINESS-001", "走棋步数超过分叉的访问预算")
    model = MapState(rule["mapId"], tuple(path), False)
    if steps <= remaining:
        return advance_exact(model, start, steps)[1:], steps == remaining
    if steps - remaining >= len(path):
        raise BusinessFailure("BUSINESS-001", "回弹步数超过分叉起点")
    forward = advance_exact(model, start, remaining)[1:]
    backward = advance_exact(model, rule["finish"], steps - remaining, "prev")[1:]
    return forward + backward, False


def add_finish(runtime, board, branch, progress, context, segment):
    """Use the ordinary host write planner for an increment in the landing step."""
    from .region_segment_execution import RegionMethodCall

    if context is None:
        context = SimpleNamespace(item_id=progress.active_work, event_id=branch["eventId"])
    call = RegionMethodCall(
        method_id="H.WRITE", receiver_id=branch["owner"], receiver_kind="player",
        invocation_id=f"{context.item_id}/{segment}/branch/{branch['id']}/{progress.active_work}",
        params=dict(fieldPath=branch["finishField"], operation="add", value=branch.get("finishDelta", 1)),
    )
    return plan_write(runtime, board, call, context, segment)
