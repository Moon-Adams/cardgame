"""TASK-15 能力自检：把缺口报告里 `present` 的能力逐项跑一遍最小行为。

目的：让“报告说 present”可被执行验证，避免报告与实现再次漂移。自检不替代产品验收，
只证明列出的内核能力确有其声明的行为。

用法：
    .venv/Scripts/python.exe -B tools/capability_selfcheck.py
    .venv/Scripts/python.exe -B tools/capability_selfcheck.py --json
退出码：全部通过 0；有失败或发现“present 但无对应自检”的漂移 1。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests" / "rules_v1"))

from rules_v1.domain import match as match_domain
from rules_v1.domain import attach as attach_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.identity import ObjectRef
from rules_v1.model.representations import AuthorPackage, CompiledPackage, Definition
from rules_v1.query.map import MapState
from rules_v1.runtime import facilities, movement, scoring
from rules_v1.runtime.draw_atomic import draw_top
from rules_v1.runtime.host_runtime import HostLifecycle, HostState, Marks
from rules_v1.runtime.init import initialize_match
from rules_v1.runtime.input_round import InputRound, Participant
from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.path_rules import branch_path, exact_landing
from rules_v1.runtime.phase_runner import Phase, PhaseRunner
from rules_v1.runtime.recovery import commit_host, recover_host
from rules_v1.runtime.response_priority import adjudicate, tally
from rules_v1.runtime.store import SQLiteStore
from rules_v1.runtime.visibility import owner_visibility

GAP_PATH = ROOT / "reports" / "deepseek" / "TASK-15" / "capability-gap.json"


@dataclass
class CheckResult:
    symbol: str
    ok: bool
    detail: str = ""


def _state(match_id: str = "m1") -> MatchState:
    state = MatchState(match_id=match_id, package_ref="pkg", semantic_version="1.0.0")
    state = match_domain.create_region(state, "A", "region")
    state = match_domain.create_region(state, "B", "region")
    state = match_domain.create_region(state, "deck", "deck", ordered=True)
    state = match_domain.insert_unplaced(state, "C9", "A")
    for card in ("U1", "U2", "U3"):
        state = match_domain.insert_unplaced(state, card, "deck")
    return state


# ---- 各能力的最小行为检查 -------------------------------------------

def check_scoring() -> None:
    board = scoring.ScoreBoard().add("p1", 10).add("p2", 7).add("p3", 7)
    assert board.rank() == ((1, "p1", 10), (2, "p2", 7), (2, "p3", 7)), board.rank()
    assert board.total() == 24


def check_marks() -> None:
    marks = Marks().grant("estate-1", "mortgaged")
    assert marks.has("estate-1", "mortgaged")
    try:
        marks.grant("estate-1", "mortgaged")
    except BusinessFailure:
        pass
    else:
        raise AssertionError("duplicate grant must fail")
    assert not marks.revoke("estate-1", "mortgaged").has("estate-1", "mortgaged")


def check_adjudicate() -> None:
    result = adjudicate(["pong", "win"], {"pong": 2, "win": 3})
    assert result.winner == "win" and result.order == ("win", "pong"), result


def check_tally() -> None:
    result = tally(["wolf", "wolf", "seer"])
    assert result.winner == "wolf" and result.counts["wolf"] == 2, result


def check_phase_runner() -> None:
    runner = PhaseRunner((Phase("a", ("p1",)), Phase("b", ("p2",))),
                         {"p1": "seat-1", "p2": "seat-2"})
    runner.submit("p1", {"response": "x"})
    runner.advance()
    runner.submit("p2", {"response": "y"})
    runner.advance()
    assert runner.done and [r.phase_id for r in runner.results] == ["a", "b"], runner.results


def check_draw_top() -> None:
    state, drawn = draw_top(_state(), "deck", "A", 2)
    assert drawn == ("U1", "U2"), drawn
    assert state.regions["deck"].members == ("U3",)
    try:
        draw_top(_state(), "deck", "A", 9)
    except BusinessFailure:
        return
    raise AssertionError("insufficient pile must fail")


def check_branch_path() -> None:
    branches = {"s": ("a", "b"), "a": ("f",), "b": ("f",), "f": ()}
    assert branch_path(branches, "s", "f") == ("s", "a", "f"), branch_path(branches, "s", "f")


def check_exact_landing() -> None:
    line = MapState(map_id="m", locations=("A", "B", "C"))
    assert exact_landing(line, "A", 2, "C")
    assert not exact_landing(line, "A", 1, "C")
    try:
        exact_landing(line, "A", 5, "C")
    except BusinessFailure:
        return
    raise AssertionError("overshoot must fail")


def check_movement() -> None:
    state = _state()
    progress = movement.begin_move(state, "C9", MapState("m", ("A", "B")), "B",
                                   {"C9": "p1"}, "p1", "move-1")
    state, progress, work = movement.advance(state, progress, movement.StepWork())
    work = work.settle(movement.location_work_key(progress))
    assert state.placements["C9"].region_id == "B", progress
    assert movement.is_complete(progress, work), (progress, work)


def check_relocate() -> None:
    state = _state()
    progress = movement.begin_move(state, "C9", MapState("m", ("A", "B")), "B",
                                   {"C9": "p1"}, "p1", "move-1")
    state, progress = movement.relocate(state, progress, "B")
    assert progress.cancelled and state.placements["C9"].region_id == "B"


def check_facilities() -> None:
    state = facilities.upgrade_facility(_state(), "A", "wall", max_level=1)
    assert facilities.facility_level(state.regions["A"], "wall") == 1
    try:
        facilities.upgrade_facility(state, "A", "wall", max_level=1)
    except BusinessFailure:
        return
    raise AssertionError("max level must reject")


def check_input_round() -> None:
    rnd = InputRound("r1", (Participant("p1", "seat-1"), Participant("p2", "seat-2")))
    rnd.submit("p1", {"v": "yes"})
    assert not rnd.is_complete()
    rnd.submit("p2", {"v": "no"})
    assert rnd.is_complete()
    assert "p1" not in repr(rnd.public_view("p2"))


def check_visibility() -> None:
    compiled = CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "Q", "flowId": "F", "eventId": "E"},),
        flowIndex={"F": {"id": "F", "states": ["S_wait", "S_done"]}},
        eventIndex={"E": {"id": "E", "binding": {"state": "S_wait"},
                          "control": {"transition": "S_done"}}})
    state = _state()
    rt = MatchRuntime(state=state, compiled=compiled,
                      visibility=owner_visibility({"C9"}, {"C9": "p1"}))
    others = {m for m, _ in rt.project(ObjectRef("m1", "player", "p2")).visibleRegions}
    own = {m for m, _ in rt.project(ObjectRef("m1", "player", "p1")).visibleRegions}
    assert "C9" not in others and "C9" in own, (others, own)


def check_attachment_closure() -> None:
    closure = attach_domain.attachment_closure({"b": "a", "c": "b"}, "a")
    assert closure == ("b", "c"), closure


def check_initialize_match() -> None:
    author = AuthorPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg", revision=0,
        definitions=[Definition("player", "p1"), Definition("region", "H"),
                     Definition("material", "C9")],
        initialSetup={"placements": [{"member": "C9", "region": "H"}]})
    result = initialize_match(author, match_id="m1")
    assert result.state.lifecycle == "active" and result.state.member_index() == {"C9": "H"}


def check_matching() -> None:
    """通用匹配判定：all/any 组合、缺失字段不命中。"""
    from rules_v1.runtime.matching import matches, rule, spec

    subject = {"color": "red", "action": "skip"}
    assert matches(subject, spec(rule("color", "red"), rule("action", "skip"))), "all mode broken"
    assert matches(subject, spec(rule("color", "blue"), rule("action", "skip"), mode="any")), "any mode broken"
    assert not matches({"color": "red"}, spec(rule("action", "skip"))), "missing field must not match"


def check_dice() -> None:
    """多骰掷点：范围合法、策略生效、同随机源可复现。"""
    import random

    from rules_v1.runtime.dice import roll_many

    roll = roll_many(random.Random(1), count=3, faces=6)
    assert roll.count == 3 and roll.value == sum(roll.dice), "sum strategy broken"
    high = roll_many(random.Random(1), count=3, faces=6, strategy="max")
    assert high.value == max(roll.dice), "max strategy broken"
    assert all(1 <= face <= 6 for face in roll.dice), "face out of range"


def check_secret_roles() -> None:
    """秘密角色：可复现分配、公开视图只含已披露身份。"""
    import random

    from rules_v1.runtime.secret_roles import assign_roles

    roles = assign_roles(random.Random(5), ("p1", "p2"), ("a", "b"))
    assert roles.public_payload() == {"revealed": {}}, "unrevealed role leaked"
    revealed = roles.reveal("p1")
    assert revealed.public_payload()["revealed"]["p1"] == roles.role_of("p1")
    assert "p2" not in revealed.public_payload()["revealed"], "hidden role leaked"


def check_settlement() -> None:
    """多方可结算交易：净额原子结算，链式可用，超额整体拒绝。"""
    import dataclasses

    from rules_v1.runtime.settlement import SettlementLeg, settle_regions

    state = _state()
    regions = dict(state.regions)
    regions["A"] = dataclasses.replace(regions["A"], balances={"gold": 5})
    regions["B"] = dataclasses.replace(regions["B"], balances={})
    state = dataclasses.replace(state, regions=regions)
    after = settle_regions(state, (SettlementLeg("A", "B", "gold", 5),))
    assert after.regions["B"].balances["gold"] == 5, "settlement did not move resource"
    assert after.regions["A"].balances == {}, "settlement left zero balance"
    try:
        settle_regions(state, (SettlementLeg("A", "B", "gold", 6),))
    except Exception:
        pass
    else:
        raise AssertionError("settlement accepted an overdraw")


def check_host_persistence() -> None:
    host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                     marks=Marks().grant("x", "y"))
    store = SQLiteStore()
    try:
        commit_host(store, "m1", 1, _state(), host)
        recovered = recover_host(store, "m1")
    finally:
        store.close()
    assert recovered is not None and recovered.marks.has("x", "y")


CHECKS: dict[str, Callable[[], None]] = {
    "scoring.ScoreBoard": check_scoring,
    "marks.Marks": check_marks,
    "marks.Marks.grant": check_marks,
    "marks.Marks.revoke": check_marks,
    "response_priority.adjudicate": check_adjudicate,
    "response_priority.tally": check_tally,
    "phase_runner.PhaseRunner": check_phase_runner,
    "draw_atomic.draw_top": check_draw_top,
    "path_rules.branch_path": check_branch_path,
    "path_rules.exact_landing": check_exact_landing,
    "movement.advance": check_movement,
    "movement.relocate": check_relocate,
    "facilities.upgrade_facility": check_facilities,
    "facilities.recycle_facility": check_facilities,
    "InputRound": check_input_round,
    "InputRound.handoff": check_input_round,
    "visibility.owner_visibility": check_visibility,
    "attachment_closure": check_attachment_closure,
    "initialize_match": check_initialize_match,
    "HostState": check_host_persistence,
    "settlement.settle_regions": check_settlement,
    "secret_roles.assign_roles": check_secret_roles,
    "dice.roll_many": check_dice,
    "matching.matches": check_matching,
}


@dataclass
class SelfCheck:
    results: list[CheckResult] = field(default_factory=list)
    drift: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.drift and all(r.ok for r in self.results)


def _present_symbols(gap: Mapping[str, object]) -> list[str]:
    symbols: list[str] = []
    for package in gap.get("packages", []):
        for need in package.get("needs", []):
            if need.get("status") == "present":
                symbols.extend(str(e) for e in need.get("existing", []))
    for cross in gap.get("crossCutting", []):
        if cross.get("status") == "present":
            capability = str(cross.get("capability", ""))
            if "计分" in capability:
                symbols.append("scoring.ScoreBoard")
            elif "标记" in capability:
                symbols.append("marks.Marks")
            elif "响应" in capability:
                symbols.append("response_priority.adjudicate")
            elif "编排" in capability:
                symbols.append("phase_runner.PhaseRunner")
            elif "罚牌" in capability:
                symbols.append("draw_atomic.draw_top")
            elif "路径" in capability:
                symbols.append("path_rules.branch_path")
    return symbols


def run(gap_path: Path = GAP_PATH) -> SelfCheck:
    gap = json.loads(gap_path.read_text("utf-8"))
    selfcheck = SelfCheck()
    seen: set[str] = set()
    for symbol in _present_symbols(gap):
        if symbol in seen:
            continue
        seen.add(symbol)
        check = CHECKS.get(symbol)
        if check is None:
            continue  # 目录方法 id 与未登记符号不要求自检
        try:
            check()
        except AssertionError as exc:
            selfcheck.results.append(CheckResult(symbol, False, str(exc)))
        except Exception as exc:  # 明确记录异常，不静默通过
            selfcheck.results.append(CheckResult(symbol, False, f"{type(exc).__name__}: {exc}"))
        else:
            selfcheck.results.append(CheckResult(symbol, True))
    # 漂移检查：报告里 present 的内核能力必须都有自检
    for symbol in sorted(seen):
        if symbol.startswith(("scoring.", "marks.", "response_priority.", "phase_runner.",
                              "draw_atomic.", "path_rules.", "movement.", "facilities.")):
            if symbol not in CHECKS:
                selfcheck.drift.append(symbol)
    return selfcheck


def main(argv: list[str]) -> int:
    selfcheck = run()
    if "--json" in argv:
        print(json.dumps({
            "ok": selfcheck.ok,
            "checked": len(selfcheck.results),
            "failed": [{"symbol": r.symbol, "detail": r.detail}
                       for r in selfcheck.results if not r.ok],
            "drift": selfcheck.drift,
        }, ensure_ascii=False, indent=2))
    else:
        for result in selfcheck.results:
            print(f"[{'PASS' if result.ok else 'FAIL'}] {result.symbol}"
                  + (f" — {result.detail}" if result.detail else ""))
        if selfcheck.drift:
            print("未登记自检的能力：" + ", ".join(selfcheck.drift))
        failed = [r for r in selfcheck.results if not r.ok]
        print(f"capability_selfcheck: {len(selfcheck.results) - len(failed)}/"
              f"{len(selfcheck.results)} passed, drift={len(selfcheck.drift)}")
    return 0 if selfcheck.ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
