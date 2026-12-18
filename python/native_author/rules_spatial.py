"""M020：地图移动与空间方法（Z.TRANSFER 等区域方法）。

契约依据（**先读后写**）：

- `tool-catalog` 之外的方法契约在 `rules-v1/0.2.9/method-catalog.json`：`Z.TRANSFER`
  的 `receiverType` 是 **`region`**，参数是 `members`（`bounded_set<objectRef>`）与
  `target`（`regionRef`），`readPhase="segment"`；
  `directWrites` = `region.members`、`placement.region_id`、`placement.membership_revision`。
- **运行端唯一来源**是 `rules_v1.runtime.wiring.EXECUTABLE_METHODS`（13 个）。目录里有
  56 个方法、14 个 region 方法，其中 `Z.QUANTITY`/`Z.REMOVE`/`Z.SELECT`/`Z.STOCK`/`Z.VIEW`
  **没有接入运行端**——作者配了也是"编译通过、运行必失败"，所以本模块**不给它们建调用**，
  而是**给出原因**（C412 第 3 点）。
- 地点引用是 `{mapId, locationId}`（`rules_locations.location_candidates` 的口径），
  与**区域 id 是两个命名空间**。C412 明确：「区域和地图地点分别选择，**地点 ID 不可充作区域**」。

调用记录的形状交给 `rules_invocation.edit_invocation`（复用，不重写）。本模块只做三件事：
① 按地图实例列地点；② 把"移动一次"翻译成 Z.TRANSFER 的 receiver + 具名参数并核对区域/地点
命名空间；③ 对未接入的方法给具名原因。

只做模型：不弹窗、不改盘。方法页接线在 `rules_invocation_dialog.py`。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd
from . import rules_invocation as ri
from . import rules_locations as rl

__all__ = [
    "MOVE_METHODS",
    "edit_move",
    "location_choices",
    "move_method_status",
    "region_ids",
]

# 地图"移动一次"相关的方法。
#
# C419 `QA-M020-METHOD01`：修前这里只有 `Z.TRANSFER`，`move_method_status` 又只收
# `receiverType == "region"` 的方法，于是**卡牌/物料接收者的 `T.MOVE`、`T.RELOCATE`
# 整个不出现**——作者在方法页看不到它们，也看不到"运行端没接处理器"的原因。
# 现在把四个"移动"方法都列进来，按 `EXECUTABLE_METHODS` 判可执行性：
# `Z.TRANSFER` 有处理器（可建），`T.MOVE`/`T.RELOCATE`/`Z.QUANTITY` 没有（具名拒绝）。
MOVE_METHODS = ("Z.TRANSFER", "T.MOVE", "T.RELOCATE", "Z.QUANTITY")

_CATALOG_PATH = ("rules-v1", "0.2.9", "method-catalog.json")


def _catalog() -> dict:
    import json
    from . import rules_document as rd_module
    path = rd_module.document_schema_dir("0.2.9").joinpath("method-catalog.json")
    return json.loads(path.read_text(encoding="utf-8"))


def _executable() -> set[str]:
    """运行端接入的方法清单（**唯一来源**，不在这里另抄一份）。"""
    from rules_v1.runtime.wiring import executable_methods
    return set(executable_methods("0.2.9"))


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _definitions(project: Mapping[str, Any]) -> dict[str, dict]:
    """定义表：**同时**读 `document.definitions` 与 `materialImports` 快照。

    这是我 M018 学到的教训——`black` 这类只存在于快照里的定义，只读
    `document.definitions` 会漏。
    """
    table: dict[str, dict] = {}
    document = _document(project)
    for one in document.get("definitions") or []:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            table.setdefault(one["id"], one)
    for snapshot in project.get("materialImports") or []:
        if not isinstance(snapshot, dict):
            continue
        for one in snapshot.get("definitions") or []:
            if isinstance(one, dict) and isinstance(one.get("id"), str):
                table.setdefault(one["id"], one)
        for one in snapshot.get("materials") or []:
            if isinstance(one, dict) and isinstance(one.get("id"), str):
                table.setdefault(one["id"], {"id": one["id"],
                                             "kind": "material"})
    return table


def region_ids(project: Mapping[str, Any]) -> list[str]:
    """工程里已定义的**区域** id（按定义表顺序，去重）。"""
    return [identifier for identifier, one in _definitions(project).items()
            if one.get("kind") == "region"]


def location_choices(project: Mapping[str, Any],
                     map_instance_id: str) -> list[dict]:
    """给**指定地图实例**的地点候选（`[{mapId, locationId}]`）。

    直接复用 `rules_locations.location_candidates`：实例与地点的**组合身份**
    必须保留，否则重开后就分不清作者指的是哪张地图上的地点。
    """
    return rl.location_candidates(project, map_instance_id)


def move_method_status(project: Mapping[str, Any] | None = None
                       ) -> list[dict]:
    """地图移动方法的可用状态：`{methodId, status, reason}`。

    `status` 取 `ok` / `not_executable` / `not_found`。这就是 C412 第 3 点要的
    「无实际执行处理器的地图移动方法**显示原因**」。

    C419 `QA-M020-METHOD01`：`T.MOVE`、`T.RELOCATE` 是**卡牌/物料**接收者的移动
    方法（`receiverType == "material"`），修前只收 `region` 就把它们整个过滤掉了，
    作者在方法页**看不到**这两个方法，更看不到"运行端没接处理器"的原因。
    现在按**是不是地图移动方法**收录，不按接收者类型卡：
    区域移动（`Z.*`）与卡牌/物料移动（`T.MOVE`/`T.RELOCATE`）都列出来。
    """
    catalog = _catalog()
    from rules_v1.runtime.wiring import executable_methods
    version = (project or {}).get("document", {}).get("schemaVersion", "0.2.9")
    executable = executable_methods(version)
    by_id = {one.get("methodId"): one for one in catalog.get("methods") or []
             if isinstance(one, dict)}
    found: list[dict] = []
    for method_id in sorted(by_id):
        method = by_id[method_id]
        if method_id not in MOVE_METHODS:
            continue
        if method_id in executable:
            found.append({"methodId": method_id, "status": "ok",
                          "reason": ""})
            continue
        editor = "余额与库存" if method_id == "Z.QUANTITY" else "地图与走棋"
        found.append({
            "methodId": method_id,
            "status": "not_executable",
            "reason": f"{version} 运行端不可执行 {method_id}。请先升级到 0.2.12，再打开「{editor}」。",
        })
    return found


def _fail(project: Mapping[str, Any], code: str, path: str,
          message: str) -> md.EditResult:
    return md.EditResult(dict(project),
                         [{"code": code, "path": path, "message": message}],
                         {"changed": False})


def edit_move(project: Mapping[str, Any], invocation_id: str,
              method_id: str, member_id: str, destination: str,
              parameters: Mapping[str, Any] | None = None
              ) -> md.EditResult:
    """把"**把某个成员移到目标区域**"写成一条区域方法调用。

    - `method_id` 目前支持 `Z.TRANSFER`；目录里有但运行端没接入的方法**给原因**；
    - 接收者是**源区域**，由 `parameters["source"]` 给；`members` 是成员集合
      （本片一次一个成员）、`target` 是目标区域；
    - `destination` / `source` **必须是区域 id**；**地点 ID 不可充作区域**，
      会被具名拒绝并列出该名字属于哪个地图实例的地点；
    - `parameters` 也可以直接给完整的 `members`/`target`（高级用法），
      但 `target` 仍要过区域校验。

    失败时原工程不变。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)
    options = dict(parameters or {})

    method_status = next((one for one in move_method_status()
                          if one["methodId"] == method_id), None)
    if method_status is None:
        known = "、".join(one["methodId"] for one in move_method_status())
        return _fail(package, "MOVE-001", "$.methodId",
                     f"{method_id} 不是区域方法；可选：{known}")
    if method_status["status"] != "ok":
        # 未接入运行端 → 给**原因**，不硬建
        return _fail(package, "MOVE-002", "$.methodId",
                     method_status["reason"])
    if method_id not in MOVE_METHODS:
        return _fail(package, "MOVE-003", "$.methodId",
                     f"{method_id} 不属于本片的「移动一次」范围；"
                     f"本片支持：{'、'.join(MOVE_METHODS)}")

    regions = region_ids(package)
    source = str(options.pop("source", "") or "").strip()
    target = str(destination or "").strip()

    # **地点 ID 不可充作区域**：这是 C412 点名的错法，要能说清它属于哪张地图
    def looks_like_location(name: str) -> dict | None:
        for map_instance in _map_instances(package):
            for one in location_choices(package, map_instance):
                if one.get("locationId") == name:
                    return one
        return None

    for role, value in (("source", source), ("destination", target)):
        if not value:
            return _fail(package, "MOVE-004", f"$.{role}",
                         f"{role} 不能为空")
        if value in regions:
            continue
        spot = looks_like_location(value)
        if spot is not None:
            return _fail(
                package, "MOVE-005", f"$.{role}",
                f"{value} 是地图 {spot.get('mapId')} 上的**地点**，不是区域；"
                f"区域与地图地点是两个命名空间，地点 ID 不可充作区域。"
                f"请从区域里选：{'、'.join(regions) or '（无）'}")
        return _fail(package, "MOVE-006", f"$.{role}",
                     f"工程里没有区域 {value}；可选：{'、'.join(regions) or '（无）'}")

    member = str(member_id or "").strip()
    if not member:
        return _fail(package, "MOVE-007", "$.memberId", "成员不能为空")

    bindings = {
        "members": list(options.pop("members", [member]) or [member]),
        # **运行端要 `target.region`**：`region_method_plan.py` 写明
        # "TRANSFER 固定 `members` 非空字符串列表 + `target.region`"，
        # 而 `_coerce` 对 regionRef 只做透传，所以这里必须给对象形式。
        # 裸字符串会编译通过、运行期报 `transfer needs target.region`。
        "target": {"region": target},
    }
    # 归属事件：调用要挂进某事件的 `segments.resultInvocationIds` 就必须声明
    # `eventId`（否则编译期报"该调用属于事件 None"）。`flowId` 可选。
    event_id = options.pop("eventId", None)
    flow_id = options.pop("flowId", None)
    if options:
        return _fail(package, "MOVE-008", "$.parameters",
                     f"不认识的参数：{'、'.join(sorted(options))}；"
                     f"本片只接受 source、members、eventId、flowId")

    result = ri.edit_invocation(
        package, invocation_id, source, method_id, bindings,
        operation="create" if not _has_invocation(document, invocation_id)
        else "update",
        catalog=_catalog(), executable=_executable())
    if not result.ok:
        return result

    # 把归属事件补到调用记录上（`edit_invocation` 不管这两个字段）
    if event_id is not None or flow_id is not None:
        for one in result.package["document"].get("invocations") or []:
            if not isinstance(one, dict) or one.get("id") != invocation_id:
                continue
            if event_id is not None:
                one["eventId"] = str(event_id)
            if flow_id is not None:
                one["flowId"] = str(flow_id)
            break

    problems = rd.validate_rules_project(result.package)
    if problems:
        return _fail(result.package, "MOVE-900", "document",
                     "；".join(str(one) for one in problems[:3]))
    return md.EditResult(result.package, result.diagnostics,
                         {"changed": True, "invocationId": invocation_id,
                          "methodId": method_id})


def _has_invocation(document: Mapping[str, Any], invocation_id: str) -> bool:
    for one in document.get("invocations") or []:
        if isinstance(one, dict) and one.get("id") == invocation_id:
            return True
    return False


def _map_instances(project: Mapping[str, Any]) -> list[str]:
    """工程里出现过实例的地图 id（地点校验按实例逐个看）。"""
    try:
        return rl.map_instance_ids(project)
    except Exception:      # 没有 map 实例时按空处理，不因此中断
        return []
