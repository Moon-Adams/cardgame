"""最小 demo L0（R7-04）：真实作者保存/载入 → 编译 → 建局 → 视图上下文 →
客户端构造请求 → 服务协调入口执行 → 视图校验；重发/冲突/失败/失效上下文。

运行：.venv/Scripts/python.exe -B tools/demo_l0.py

链路说明：
1) tools/l0_handoff.mjs 用真实 AuthorSession 导出/导入作者配置（含改名链）。
2) 本脚本编译实际导出包并创建对局。
3) 视图的 availableInvocations 提供 Q 的真实 context；TS buildInvocation 用它构造请求。
4) 请求送入 MatchService.submit_invocation（接纳后驱动结果），再读真实视图。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests" / "rules_v1"))

from rules_v1.model.instance import MatchState
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.model.identity import ObjectRef
from rules_v1.application.service import MatchService
from rules_v1.runtime.init import initialize_match
from rules_v1.runtime.host_runtime import HostLifecycle, HostState
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.recovery import commit_host, recover, recover_host, verify_integrity
from rules_v1.runtime.store import SQLiteStore

# R10-06：临时输出改为显式参数（环境变量）或本轮当前运行目录，不再写历史轮次目录
TMP = Path(os.environ.get("DEMO_L0_TMP",
                          ROOT / "reports" / "deepseek" / "rework-round10" / "tmp"))
HANDOFF = ROOT / "tools" / "l0_handoff.mjs"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail: object = None) -> None:
    RESULTS.append({"name": name, "pass": bool(ok), "detail": detail})


def node(*args: str) -> None:
    subprocess.run(
        ["node", "--experimental-strip-types", str(HANDOFF), *args],
        check=True, cwd=ROOT,
    )


def to_author_package(raw: dict) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion=raw["schemaVersion"], semanticVersion=raw["semanticVersion"],
        packageId=raw["packageId"], revision=raw["revision"],
        definitions=tuple(Definition(**d) for d in raw["definitions"]),
        flows=tuple(raw.get("flows", [])), events=tuple(raw.get("events", [])),
        invocations=tuple(raw.get("invocations", [])), initialSetup=raw.get("initialSetup"))


def declared_target(author: dict) -> str | None:
    """从调用已声明参数取转移目标区域（不写死样例名称）。"""
    for inv in author.get("invocations", []):
        for entry in inv.get("parameters") or []:
            target = entry.get("target")
            if isinstance(target, dict) and target.get("region"):
                return str(target["region"])
    return None


def _with_capacity(author: dict, region: str, capacity: int) -> dict:
    """给指定区域定义写入容量上限（initialize_match 读取 body.capacities）。"""
    copy = json.loads(json.dumps(author))
    for definition in copy["definitions"]:
        if definition.get("kind") == "region" and definition.get("id") == region:
            definition["body"] = {"capacities": {"members": capacity}}
    return copy


def initial_state(author: dict, capacity: int | None = None) -> MatchState:
    """TASK-11：统一走 initialize_match 的初始化编排（不再手写建态）。"""
    target = declared_target(author)
    package = to_author_package(author)
    if capacity is not None and target:
        package = to_author_package(_with_capacity(author, target, capacity))
    return initialize_match(package, match_id="m1").state


def request_from_view(svc: MatchService, mid: str, observer: ObjectRef,
                      pkg_path: Path, tag: str) -> InvocationRequest:
    """视图 → TS buildInvocation → InvocationRequest。"""
    view = svc.view(mid, observer)
    entry = view.availableInvocations[0]
    ctx_path = TMP / f"ctx-{tag}.json"
    req_path = TMP / f"req-{tag}.json"
    ctx_path.write_text(json.dumps({
        "matchId": mid,
        "invocationSpecId": entry["invocationSpecId"],
        "context": entry["context"],
    }, ensure_ascii=False), "utf-8")
    node("request", str(ctx_path), str(pkg_path), str(req_path))
    payload = json.loads(req_path.read_text("utf-8"))
    return InvocationRequest(
        requestId=payload["requestId"], matchId=payload["matchId"],
        stateInstance=payload["stateInstance"],
        invocationSpecId=payload["invocationSpecId"],
        batchId=payload.get("batchId"),
        inputVersion=payload.get("inputVersion", 0),
        params=payload.get("params"),
        viewGeneration=payload.get("viewGeneration", 0))


def run_variant(tag: str, author: dict, catalog: dict, profile: dict) -> None:
    """一份导出包跑完整链路：编译 → 建局 → 视图上下文 → 请求 → 提交 → 视图。"""
    svc = MatchService()
    compiled, diags = svc.compile(to_author_package(author), catalog, profile)
    check(f"{tag}:compile", compiled is not None and not diags,
          [d.message for d in diags])
    if compiled is None:
        return

    mid = svc.create_match(compiled, initial_state(author))
    rt = svc.matches[mid]
    check(f"{tag}:flow_index", bool(compiled.flowIndex),
          list((compiled.flowIndex or {}).keys()))
    check(f"{tag}:state_instance", rt.state_instance == "S_wait", rt.state_instance)

    observer = ObjectRef(matchId=mid, kind="player", instanceId="p1")
    view = svc.view(mid, observer)
    entry = view.availableInvocations[0]
    check(f"{tag}:view_context",
          entry["invocationSpecId"] == "Q"
          and entry["context"]["stateInstance"] == "S_wait"
          and entry["context"]["inputVersion"] == 0,
          entry)

    pkg_path = TMP / f"pkg-{tag}.json"
    pkg_path.write_text(json.dumps(author, ensure_ascii=False), "utf-8")
    req = request_from_view(svc, mid, observer, pkg_path, tag)

    receipt = svc.submit_invocation(mid, req)
    check(f"{tag}:submit", receipt.status == "accepted", receipt.status)

    target = declared_target(author)
    placement = next(p for p in author["initialSetup"]["placements"])
    moved = rt.state.member_index().get(placement["member"])
    check(f"{tag}:transfer", moved == target, {placement["member"]: moved})
    check(f"{tag}:flow_done", rt.flow_states.get("F") == "S_done",
          rt.flow_states)

    final_view = svc.view(mid, observer)
    regions = dict(final_view.visibleRegions)
    check(f"{tag}:view_consistent",
          final_view.phase == "S_done" and regions.get(placement["member"]) == target,
          {"phase": final_view.phase, "regions": regions})

    # 重发原请求：复用原回执，不产生第二次效果
    revision = rt.revision
    again = svc.submit_invocation(mid, req)
    check(f"{tag}:resend_once",
          again.status == "accepted" and again.executionRef == receipt.executionRef
          and rt.revision == revision, rt.revision)

    # 同 ID 改内容：冲突，且不执行
    changed = InvocationRequest(
        requestId=req.requestId, matchId=req.matchId, stateInstance=req.stateInstance,
        invocationSpecId=req.invocationSpecId, inputVersion=req.inputVersion,
        params={"members": ["__other__"]}, viewGeneration=req.viewGeneration)
    conflict = svc.submit_invocation(mid, changed)
    check(f"{tag}:conflict", conflict.status == "conflict" and rt.revision == revision,
          conflict.status)

    # 未知调用：拒绝且无效果
    unknown = InvocationRequest(
        requestId="unknown-1", matchId=mid, stateInstance=rt.state_instance,
        invocationSpecId="MISSING", inputVersion=rt.revision,
        viewGeneration=rt.revision)
    rejected = svc.submit_invocation(mid, unknown)
    check(f"{tag}:unknown_rejected",
          rejected.status == "rejected" and rt.revision == revision, rejected.status)

    # 失效上下文：拒绝且无效果
    stale = InvocationRequest(
        requestId="stale-1", matchId=mid, stateInstance="stale-instance",
        invocationSpecId="Q", inputVersion=7, viewGeneration=11)
    stale_receipt = svc.submit_invocation(mid, stale)
    check(f"{tag}:stale_rejected",
          stale_receipt.status == "rejected" and rt.revision == revision,
          stale_receipt.status)

    # 容量失败：保持物料、流程与 revision
    blocked = MatchService()
    blocked_mid = blocked.create_match(compiled, initial_state(author, capacity=0))
    blocked_rt = blocked.matches[blocked_mid]
    blocked_observer = ObjectRef(matchId=blocked_mid, kind="player", instanceId="p1")
    blocked_req = request_from_view(blocked, blocked_mid, blocked_observer,
                                    pkg_path, f"{tag}-blocked")
    capacity_receipt = blocked.submit_invocation(blocked_mid, blocked_req)
    check(f"{tag}:capacity_keeps_state",
          capacity_receipt.status == "rejected"
          and blocked_rt.revision == 0
          and blocked_rt.flow_states.get("F") == "S_wait"
          and blocked_rt.state.member_index().get(placement["member"]) == placement["region"],
          {"status": capacity_receipt.status,
           "member": blocked_rt.state.member_index().get(placement["member"]),
           "flow": blocked_rt.flow_states.get("F")})

    # 段提交 + 重启恢复：宿主能力状态与对局快照同事务落盘
    db_path = TMP / f"db-{tag}.db"
    for suffix in ("", "-wal", "-shm"):
        stale = Path(str(db_path) + suffix)
        if stale.exists():
            stale.unlink()
    store = SQLiteStore(str(db_path))
    try:
        host = HostState(lifecycle=HostLifecycle(match_id=mid, lifecycle="active"))
        commit_host(store, mid, rt.revision, rt.state, host,
                    receipts=((req.requestId, "accepted"),))
        problems = verify_integrity(store, mid)
    finally:
        store.close()
    check(f"{tag}:persist_commit", problems == (), problems)

    reopened = SQLiteStore(str(db_path))
    try:
        host_back = recover_host(reopened, mid)
        snapshot = recover(reopened, mid)
    finally:
        reopened.close()
    recovered_region = (snapshot.snapshot or {}).get("placements", {}).get(
        placement["member"], {}).get("region_id")
    check(f"{tag}:persist_recover",
          host_back is not None
          and host_back.lifecycle.instance_id == "inst-1"
          and snapshot.revision == rt.revision
          and recovered_region == target,
          {"revision": snapshot.revision, "member": recovered_region})


def main() -> int:
    TMP.mkdir(parents=True, exist_ok=True)
    export = TMP / "author-export.json"
    node("export", str(export))
    exported = json.loads(export.read_text("utf-8"))
    check("author_session_roundtrip",
          exported["original"]["definitions"] and exported["renamed"]["definitions"],
          {"original": len(exported["original"]["definitions"]),
           "renamed": len(exported["renamed"]["definitions"])})
    renamed_ids = {d["id"] for d in exported["renamed"]["definitions"]}
    check("rename_applied", {"C10", "p2", "Hand", "Discard"} <= renamed_ids,
          sorted(renamed_ids))

    scenario = json.loads(
        (ROOT / "tests/rules_v1/fixtures/contracts/scenario-l0.json").read_text("utf-8"))
    catalog = scenario["input"]["methodCatalog"]
    profile = scenario["input"].get("capabilityProfile", {})

    run_variant("original", exported["original"], catalog, profile)
    run_variant("renamed", exported["renamed"], catalog, profile)

    print(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    failed = [r for r in RESULTS if not r["pass"]]
    print(f"demo_l0: {len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
