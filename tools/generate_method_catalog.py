"""从交互目录生成 method-catalog.json 与 trace-matrix.json。

B 唯一发布的方法目录与追踪矩阵骨架；数据来源为 新规则书/对象交互/02-交互目录.json。
59 项规范操作展开为 56 对象方法 + 2 查询配置 + 1 组合配置；295 项基础义务在
trace-matrix 记录总数与分区，14 项 R3 映射见程序计划 §15.1。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from rules_v1._meta import MACHINE_VERSION  # noqa: E402

INTERACTION = ROOT / "新规则书" / "对象交互" / "02-交互目录.json"
SCHEMA_DIR = ROOT / "packages" / "contracts" / "schema" / "rules-v1" / MACHINE_VERSION

KIND_MAP = {"M": "match", "P": "player", "Z": "region", "F": "flow", "T": "material"}

MODULE_MAP = {
    "M": "domain.match", "P": "domain.player", "Z": "domain.region",
    "T": "domain.material", "F": "domain.flow", "H": "domain.capability",
    "Q": "query", "C": "compiler", "O": "domain.ownership",
}

TASK_MAP = {
    "startup": "TASK-03", "segment": "TASK-03", "ingress": "TASK-06",
    "input_close": "TASK-06", "result_control": "TASK-10", "terminal": "TASK-11",
    "recovery": "TASK-10", "query": "TASK-04", "projection": "TASK-06",
    "expanded_segment": "TASK-03", "compiled_configuration": "TASK-05",
}

# 14 项 R3 必修规则的模块/Task 映射，来源程序计划 §15.1；夹具待对应 Task 实现时填充。
R3_RULES = [
    {"id": "R3-01", "summary": "空间唯一与删除关联", "modules": ["model", "domain.region", "map"], "tasks": ["TASK-03", "TASK-13"]},
    {"id": "R3-02", "summary": "销毁闭包、回滚和 end 恰一次", "modules": ["lifecycle", "marker", "timer", "register"], "tasks": ["TASK-11"]},
    {"id": "R3-03", "summary": "同刻合批与跨截止复核", "modules": ["scheduler", "timer"], "tasks": ["TASK-11"]},
    {"id": "R3-04", "summary": "来源、投递及依赖分开", "modules": ["matching", "flow", "record"], "tasks": ["TASK-10", "TASK-11"]},
    {"id": "R3-05", "summary": "外层段唯一归属", "modules": ["compiler", "domain", "executor"], "tasks": ["TASK-10"]},
    {"id": "R3-06", "summary": "stepKey 与续步", "modules": ["movement", "flow"], "tasks": ["TASK-13"]},
    {"id": "R3-07", "summary": "公开阶段信息一致", "modules": ["compiler", "projection", "input"], "tasks": ["TASK-06", "TASK-14"]},
    {"id": "R3-08", "summary": "初始化与入口先后", "modules": ["startup", "application"], "tasks": ["TASK-06", "TASK-11"]},
    {"id": "R3-09", "summary": "接管、必需项门及恢复", "modules": ["termination", "application"], "tasks": ["TASK-11"]},
    {"id": "R3-10", "summary": "视图代次和稳定解析", "modules": ["input", "projection"], "tasks": ["TASK-14"]},
    {"id": "R3-11", "summary": "无截止缺员和目标归零出口", "modules": ["input", "flow"], "tasks": ["TASK-14"]},
    {"id": "R3-12", "summary": "周期和玩家归属、集合原子占额", "modules": ["competition", "quota"], "tasks": ["TASK-10"]},
    {"id": "R3-13", "summary": "完整集合与预算", "modules": ["query", "compiler", "domain"], "tasks": ["TASK-04", "TASK-14"]},
    {"id": "R3-14", "summary": "玩家选择与比较依据版本", "modules": ["pattern query", "flow", "input"], "tasks": ["TASK-14"]},
]


def _receiver_type(receiver: list[str]) -> str:
    if not receiver:
        return "none"
    return "+".join(KIND_MAP[k] for k in receiver)


# 流程/实状态细分：F 拆为 flow 与 real_state；输入与锁定由实状态接收。
RECEIVER_OVERRIDES = {"F.INPUT": "real_state", "F.LOCK": "real_state"}

# 方法参数签名（按对象模型章节语义；覆盖 56 项对象方法）。
METHOD_PARAMS = {
    "M.INIT": [{"name": "packageRef", "type": "packageRef"}, {"name": "players", "type": "bounded_set<playerRef>"}],
    "M.START": [],
    "M.SEAT": [{"name": "assignments", "type": "map<playerRef,seat>"}],
    "M.ROUND": [{"name": "round", "type": "integer"}, {"name": "settlement", "type": "flowRef"}],
    "M.END": [{"name": "reason", "type": "enum"}, {"name": "source", "type": "eventRef"}],
    "M.SEAL": [],
    "M.RECOVER": [{"name": "workItem", "type": "workItemRef"}, {"name": "requestId", "type": "string"}],
    "M.CREATE_T": [{"name": "definitionId", "type": "string"}, {"name": "regionId", "type": "string|null"}],
    "M.CREATE_Z": [{"name": "definitionId", "type": "string"}, {"name": "capacities", "type": "map"}],
    "P.PARTICIPATE": [{"name": "participation", "type": "enum"}],
    "O.OWNER": [{"name": "target", "type": "objectRef"}, {"name": "owner", "type": "playerRef"}],
    "O.CONTROL": [{"name": "target", "type": "objectRef"}, {"name": "controller", "type": "playerRef"}],
    "Z.SELECT": [{"name": "filter", "type": "expression"}],
    "Z.ADJUST": [{"name": "kind", "type": "enum<balance,stock>"}, {"name": "key", "type": "string"}, {"name": "delta", "type": "integer"}],
    "Z.INSERT": [{"name": "member", "type": "objectRef"}, {"name": "facing", "type": "enum"}],
    "Z.TRANSFER": [{"name": "members", "type": "bounded_set<objectRef>"}, {"name": "target", "type": "regionRef"}],
    "Z.QUANTITY": [{"name": "resource", "type": "resourceRef"}, {"name": "quantity", "type": "integer"}, {"name": "target", "type": "regionRef"}],
    "Z.STOCK": [{"name": "definition", "type": "materialDefRef"}, {"name": "count", "type": "integer"}, {"name": "target", "type": "regionRef"}],
    "Z.EXCHANGE": [{"name": "members", "type": "bounded_set<objectRef>"}, {"name": "peerMembers", "type": "bounded_set<objectRef>"}, {"name": "peerRegion", "type": "regionRef"}],
    "Z.SHUFFLE": [{"name": "members", "type": "bounded_set<objectRef>"}, {"name": "permutation", "type": "array"}],
    "Z.ORDER": [{"name": "order", "type": "array<objectRef>"}],
    "Z.FACE": [{"name": "member", "type": "objectRef"}, {"name": "facing", "type": "enum"}],
    "Z.FLIP_BATCH": [{"name": "members", "type": "bounded_set<objectRef>"}, {"name": "facing", "type": "enum"}],
    "Z.VIEW": [{"name": "observer", "type": "playerRef"}],
    "Z.REMOVE": [{"name": "member", "type": "objectRef"}, {"name": "disposition", "type": "enum"}],
    "Z.SPATIAL": [{"name": "spaceRef", "type": "locationRef|null"}],
    "T.CARD_FLIP": [{"name": "facing", "type": "enum"}],
    "T.FORM": [{"name": "form", "type": "enum"}, {"name": "updates", "type": "array"}],
    "T.SPECIAL": [{"name": "action", "type": "string"}, {"name": "targets", "type": "array"}, {"name": "payment", "type": "object"}],
    "T.PLACE": [{"name": "target", "type": "regionRef"}, {"name": "facing", "type": "enum"}],
    "T.MOVE": [{"name": "steps", "type": "integer"}],
    "T.RELOCATE": [{"name": "target", "type": "regionRef"}],
    "T.RECYCLE": [{"name": "target", "type": "regionRef"}],
    "T.DESTROY": [],
    "T.MAP_QUERY": [{"name": "query", "type": "enum<neighbor,path,distance,contents>"}, {"name": "params", "type": "object"}],
    "T.MAP_FIELD": [{"name": "locationId", "type": "string"}, {"name": "fieldPath", "type": "fieldRef"}, {"name": "value", "type": "typedValue"}],
    "T.ROLL": [{"name": "rng", "type": "rngRef"}],
    "T.SET_FACE": [{"name": "face", "type": "enum"}],
    "H.GRANT": [{"name": "host", "type": "hostRef"}, {"name": "markerDef", "type": "string"}, {"name": "params", "type": "object"}],
    "T.MARKER_REMOVE": [],
    "T.MARKER_COUNT": [{"name": "markerDef", "type": "string"}],
    "T.REATTACH": [{"name": "host", "type": "hostRef"}],
    "F.ENTER": [{"name": "stateId", "type": "stateRef"}],
    "F.INPUT": [{"name": "invocationSpecId", "type": "string"}, {"name": "params", "type": "object"}],
    "F.LOCK": [{"name": "batchId", "type": "string"}],
    "F.TRANSITION": [{"name": "targetState", "type": "stateRef"}],
    "F.SUSPEND": [{"name": "resumePoint", "type": "string"}],
    "F.RESUME": [{"name": "resumePoint", "type": "string"}],
    "F.FINISH": [],
    "F.RECOVER": [{"name": "workItem", "type": "workItemRef"}],
    "F.STEP": [{"name": "stepKey", "type": "string"}],
    "H.READ": [{"name": "fieldPath", "type": "fieldRef"}],
    "H.WRITE": [{"name": "fieldPath", "type": "fieldRef"}, {"name": "value", "type": "typedValue"}],
    "H.TIMER": [{"name": "slotRef", "type": "timerSlotRef"}, {"name": "deadline", "type": "integer"}],
    "H.REGISTER": [{"name": "slotRef", "type": "registerSlotRef"}, {"name": "value", "type": "typedValue"}],
    "F.START_CHILD": [{"name": "childFlow", "type": "flowRef"}, {"name": "params", "type": "object"}],
}

# 写集字段路径（按对象 kind 映射到具体字段；记录实际所有者字段路径）。
WRITE_PATHS = {
    "M": "lifecycle", "P": "seat", "Z": "members", "T": "placement", "F": "progress",
    "H": "fields",
}

# 精确写集（按 methodId 覆盖按 kind 的统一映射；记录实际所有者与字段路径）。
METHOD_WRITES = {
    "Z.ADJUST": [
        {"ownerRef": "region", "path": "balances"},
        {"ownerRef": "region", "path": "stocks"},
    ],
    "Z.FLIP_BATCH": [
        {"ownerRef": "placement", "path": "facing"},
        {"ownerRef": "region", "path": "facing_version"},
    ],
    "M.CREATE_T": [
        {"ownerRef": "match", "path": "instance_index"},
        {"ownerRef": "material", "path": "placement"},
    ],
    "F.INPUT": [{"ownerRef": "real_state", "path": "input_batch"}],
    "F.LOCK": [{"ownerRef": "real_state", "path": "locked_input"}],
    "Z.TRANSFER": [
        {"ownerRef": "region", "path": "members"},
        {"ownerRef": "placement", "path": "region_id"},
        {"ownerRef": "placement", "path": "membership_revision"},
    ],
    "Z.INSERT": [
        {"ownerRef": "region", "path": "members"},
        {"ownerRef": "placement", "path": "region_id"},
    ],
    "Z.EXCHANGE": [
        {"ownerRef": "region", "path": "members"},
        {"ownerRef": "placement", "path": "region_id"},
    ],
    "M.SEAT": [{"ownerRef": "player", "path": "seat"}],
    "Z.SPATIAL": [
        {"ownerRef": "region", "path": "space_ref"},
        {"ownerRef": "region", "path": "mapping_revision"},
    ],
    "H.WRITE": [{"ownerRef": "host", "path": "fields"}],
    "H.READ": [],
}

# 操作 → 夹具/测试链接（L0 场景与已实现 domain/query 测试；其余随对应 Task 填充）。
FIXTURE_LINKS = {
    "M.CREATE_Z": "tests/rules_v1/domain/test_match.py",
    "M.CREATE_T": "tests/rules_v1/domain/test_match.py",
    "M.SEAT": "tests/rules_v1/domain/test_match.py",
    "Z.INSERT": "tests/rules_v1/domain/test_match.py",
    "Z.TRANSFER": "tests/rules_v1/domain/test_match.py",
    "Z.EXCHANGE": "tests/rules_v1/domain/test_match.py",
    "Z.ADJUST": "tests/rules_v1/domain/test_region.py",
    "Z.ORDER": "tests/rules_v1/domain/test_region.py",
    "Z.FLIP_BATCH": "tests/rules_v1/domain/test_match.py",
    "Z.SPATIAL": "tests/rules_v1/domain/test_match.py",
    "H.GRANT": "tests/rules_v1/domain/test_attach.py",
    "T.REATTACH": "tests/rules_v1/domain/test_attach.py",
    "Q.PATTERN": "tests/rules_v1/query/test_query.py",
    "Q.COLLECTION": "tests/rules_v1/query/test_query.py",
    "T.MAP_QUERY": "tests/rules_v1/query/test_query.py",
    "F.INPUT": "tests/rules_v1/runtime/test_l0.py",
    "F.TRANSITION": "tests/rules_v1/runtime/test_l0.py",
    "H.GRANT": "tests/rules_v1/domain/test_attach.py",
    "M.ARRANGE": "tests/rules_v1/domain/test_match.py",
    "Z.SET_SPACE": "tests/rules_v1/domain/test_match.py",
    "Z.INSPECT": "tests/rules_v1/domain/test_region.py",
    "T.ATTACH": "tests/rules_v1/domain/test_attach.py",
    "T.ATTACHMENT_CHAIN": "tests/rules_v1/domain/test_attach.py",
    "H.READ": "tests/rules_v1/domain/test_match.py",
    "M.REMOVE_Z": "tests/rules_v1/domain/test_match.py",
}

# 14 项 R3 → 夹具/测试链接（已实现的关联测试，未实现保留 null）。
R3_FIXTURES = {
    "R3-01": "tests/rules_v1/domain/test_match.py",
    "R3-04": "tests/rules_v1/domain/test_match.py",
    "R3-05": "tests/rules_v1/runtime/test_competition.py",
    "R3-06": "tests/rules_v1/domain/test_match.py",
    "R3-07": "tests/rules_v1/runtime/test_l0.py",
    "R3-08": "tests/rules_v1/runtime/test_l0.py",
    "R3-12": "tests/rules_v1/runtime/test_competition.py",
    "R3-13": "tests/rules_v1/query/test_query.py",
}


def build() -> None:
    version = json.loads((SCHEMA_DIR / "version.json").read_text("utf-8"))
    if version.get("frozen"):
        raise SystemExit("FAIL: 契约已冻结，方法目录语义变化请发布新版本目录（0.1.1+）")
    data = json.loads(INTERACTION.read_text("utf-8"))
    operations = data["operations"]
    methods, query_configs, compose_configs = [], [], []
    trace_ops = []
    for op in operations:
        category = op.get("category")
        method_id = op["id"]
        recv_type = RECEIVER_OVERRIDES.get(method_id, _receiver_type(op.get("receiver", [])))
        entry = {
            "methodId": method_id,
            "version": "0.1.1",
            "receiverType": recv_type,
            "parameters": METHOD_PARAMS.get(method_id, []),
            "returnType": "object",
            "readPhase": op.get("phase", ""),
            "allowedSegments": [op.get("commit", "")],
            "preconditions": op.get("guards", []),
            "directWrites": METHOD_WRITES.get(method_id, [
                {"ownerRef": KIND_MAP.get(k, k), "path": WRITE_PATHS.get(k, "")}
                for k in op.get("writes", [])
            ]),
            "runtimeWrites": [],
            "facts": op.get("facts", []),
            "failures": [op.get("failure", "")],
            "delegatedCalls": [
                {"methodId": d} if isinstance(d, str) else d
                for d in op.get("delegates", [])
            ],
            "presentation": {"label": op.get("label", "")},
        }
        if category == "object_method":
            methods.append(entry)
        elif category == "query_config":
            query_configs.append({"queryId": op["id"], "version": "0.1.0"})
        elif category == "method_config":
            compose_configs.append({"composeId": op["id"], "version": "0.1.0"})
        trace_ops.append({
            "operation": op["id"],
            "category": category,
            "receiverKinds": op.get("receiver", []),
            "phase": op.get("phase", ""),
            "commit": op.get("commit", ""),
            "module": MODULE_MAP.get(op["id"].split(".")[0], "domain"),
            "task": TASK_MAP.get(op.get("phase", ""), "TASK-03"),
            "fixture": FIXTURE_LINKS.get(op["id"]),
            "source": op.get("source", ""),
            "anchor": op.get("anchor", ""),
        })

    catalog = {
        "schemaVersion": "0.1.0",
        "version": "0.1.0",
        "methods": methods,
        "queryConfigs": query_configs,
        "composeConfigs": compose_configs,
    }
    op_phase = {op["id"]: op.get("phase", "") for op in operations}
    obl_by_op: dict[str, list[str]] = {}
    for o in data.get("obligations", []):
        obl_by_op.setdefault(o.get("operation"), []).append(o.get("case", ""))
    obligation_partitions = [
        {
            "operation": op,
            "count": len(cases),
            "cases": sorted(set(cases)),
            "module": MODULE_MAP.get(op.split(".")[0], "domain"),
            "task": TASK_MAP.get(op_phase.get(op, ""), "TASK-03"),
        }
        for op, cases in sorted(obl_by_op.items())
    ]

    trace = {
        "version": "0.1.0",
        "baseline": data.get("baseline"),
        "source": "新规则书/对象交互/02-交互目录.json",
        "sourceInventory": data.get("source_inventory"),
        "operations": trace_ops,
        "obligations": {
            "total": len(data.get("obligations", [])),
            "partitions": obligation_partitions,
        },
        "rules": [
            {**r, "fixture": R3_FIXTURES.get(r["id"])} for r in R3_RULES
        ],
    }
    (SCHEMA_DIR / "method-catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", "utf-8")
    (SCHEMA_DIR / "trace-matrix.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print(f"methods={len(methods)} query={len(query_configs)} compose={len(compose_configs)} "
          f"trace_ops={len(trace_ops)} obligations={trace['obligations']['total']}")


if __name__ == "__main__":
    build()
