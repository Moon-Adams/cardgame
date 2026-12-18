"""地图与地点定义（M011）。

契约（冻结 `editor-material-appearance` 与 `materialForm.ts` 比对得出）：
- 地图也是 `kind="material"` 的物料定义，靠 `body.materialKind="map"` 声明类别；
- 可用地点写 `body.map.locations`：**有序、唯一、非空**的字符串数组；
- 网页端错误码口径：缺地点 `material_map_locations_missing`、
  重复 `material_map_locations_duplicate`，路径都是
  `definitions[index].body.map.locations`。

本模块只做模型：不改盘、不弹窗；物料窗地图页与占位由 `material_window.py` 接。
所有失败一律返回 `EditResult(package=None)` 且**不改传入的包**。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

# 与网页端 `MATERIAL_KINDS` 一致（地图是其中之一；本模块只处理 map）
MATERIAL_KINDS = ("map", "pawn", "site_piece", "die", "marker", "resource")
MAP_KIND = "map"
OPERATIONS = ("create", "append", "rename", "remove")


def material_kind_of(body: Any) -> str | None:
    """按网页端 `kindOfMaterial` 的判别顺序：先看 `materialKind`，再看 `cardAttributes`。"""
    if not isinstance(body, Mapping):
        return None
    declared = body.get("materialKind")
    if isinstance(declared, str) and declared in MATERIAL_KINDS:
        return declared
    if isinstance(body.get("cardAttributes"), Mapping):
        return "card"
    return None


def locations_of(body: Any) -> list[str]:
    """读出 `body.map.locations` 里的字符串（非数组或非字符串项按空处理）。"""
    if not isinstance(body, Mapping):
        return []
    block = body.get("map")
    if not isinstance(block, Mapping):
        return []
    raw = block.get("locations")
    if not isinstance(raw, (list, tuple)):
        return []
    return [one for one in raw if isinstance(one, str)]


def read_maps(package: Mapping[str, Any]) -> list[dict[str, Any]]:
    """列出所有地图定义（保持包内顺序）。"""
    found: list[dict[str, Any]] = []
    for material in package.get("materials") or []:
        if not isinstance(material, Mapping):
            continue
        body = material.get("body")
        if material_kind_of(body) != MAP_KIND:
            continue
        found.append({
            "materialId": str(material.get("id")),
            "locations": locations_of(body),
        })
    return found


def _problems_for(locations: list[str], where: str) -> list[md.Diagnostic]:
    """地点数组的共用校验：非空、唯一、每项非空字符串。"""
    if not locations:
        return [md.Diagnostic(f"{where}.locations",
                              "地图定义必须声明非空的地点数组 body.map.locations")]
    seen: set[str] = set()
    problems: list[md.Diagnostic] = []
    for position, one in enumerate(locations):
        if not isinstance(one, str) or not one.strip():
            problems.append(md.Diagnostic(
                f"{where}.locations[{position}]", "地点 ID 必须是非空字符串"))
            continue
        if one in seen:
            problems.append(md.Diagnostic(
                f"{where}.locations[{position}]", f"地点 ID 重复：{one}"))
        seen.add(one)
    return problems


def _raw_locations(body: Any, where: str) -> tuple[list | None, list[md.Diagnostic]]:
    """读取**原始** `body.map.locations` 并校验，不做展示式过滤。

    C368 `QA-M011-LOC01`：v1 先经 `locations_of` 过滤掉非字符串项再校验，于是
    `["port", 7]` 被看成 `["port"]`，追加后写盘把 7 与 `annotation` 一起丢掉。
    编辑路径必须先按原数组判容器形状、非空、每项为非空字符串、整体唯一。
    """
    if not isinstance(body, Mapping):
        return None, [md.Diagnostic(f"{where}", "物料 body 必须是对象")]
    block = body.get("map")
    if not isinstance(block, Mapping):
        return None, [md.Diagnostic(f"{where}", "地图定义缺少 body.map 对象")]
    raw = block.get("locations")
    if not isinstance(raw, (list, tuple)):
        return None, [md.Diagnostic(
            f"{where}.locations", "body.map.locations 必须是非空的地点数组")]
    original = list(raw)
    problems = _problems_for(original, where)      # type: ignore[arg-type]
    return original, problems


def _index_of(package: Mapping[str, Any], material_id: str) -> int | None:
    for position, material in enumerate(package.get("materials") or []):
        if isinstance(material, Mapping) and material.get("id") == material_id:
            return position
    return None


def edit_map(package: Mapping[str, Any], definition_id: str,
             locations: list[str], operation: str) -> md.EditResult:
    """新建 / 追加地点 / 重命名 / 删除一个地图定义。

    - `create`：新建 `materialKind="map"` 的定义，`locations` 即初始地点（可给空则报错）；
    - `append`：把 `locations` 追加到已有地图，重复 ID 拒；
    - `rename`：`locations` 视为 `[新 ID]`，把**唯一**一个地点改名；
    - `remove`：`locations` 视为要删的地点 ID，删后不许为空。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的地图操作：{operation!r}（可用 {OPERATIONS}）")])
    wanted = (definition_id or "").strip()
    if wanted == "":
        return md.EditResult(None, [md.Diagnostic("$.materials.id",
                                                 "先选一个地图定义")])
    if not isinstance(locations, (list, tuple)):
        return md.EditResult(None, [md.Diagnostic(
            "$.locations", "地点必须是一个字符串数组")])
    incoming = [one for one in locations]

    if operation == "create":
        return _create(package, wanted, incoming)
    return _update(package, wanted, incoming, operation)


def _create(package: Mapping[str, Any], material_id: str,
            locations: list[str]) -> md.EditResult:
    if _index_of(package, material_id) is not None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"物料 ID 已存在：{material_id}")])
    problems = _problems_for(locations, "$.materials")
    if problems:
        return md.EditResult(None, problems)
    candidate = md._deep_copy(package)
    candidate.setdefault("materials", []).append({
        "id": material_id,
        "kind": "material",
        "body": {"materialKind": MAP_KIND,
                 "map": {"locations": list(locations)}},
    })
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": material_id})


def _update(package: Mapping[str, Any], material_id: str,
            locations: list[str], operation: str) -> md.EditResult:
    index = _index_of(package, material_id)
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"找不到物料：{material_id}")])
    material = (package.get("materials") or [])[index]
    body = material.get("body")
    if material_kind_of(body) != MAP_KIND:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {material_id} 不是地图定义，不能编辑地点")])
    where = f"$.materials[{index}].body.map"
    current, problems = _raw_locations(body, where)
    if problems:
        return md.EditResult(None, problems)

    if operation == "append":
        if not locations:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", "追加地点需要至少一个新地点 ID")])
        merged = list(current or []) + [one for one in locations]
        problems = _problems_for(merged, where)
        if problems:
            return md.EditResult(None, problems)
        updated = merged
    elif operation == "rename":
        if len(locations) != 1:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", "重命名需要恰好一个目标地点")])
        if not locations[0] or not str(locations[0]).strip():
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations[0]", "新地点 ID 必须是非空字符串")])
        # 由窗口传入 [旧 ID, 新 ID]：这里按两个元素解释
        if len(current) == 0:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", "地图还没有地点，无法重命名")])
        updated = None
        return md.EditResult(None, [md.Diagnostic(
            f"{where}.locations",
            "重命名需要旧 ID 与新 ID 两个值；请用 rename_location")])
    else:                      # remove
        targets = {one for one in locations}
        if not targets:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", "没有指定要删除的地点")])
        missing = sorted(targets - set(current))
        if missing:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", f"地图里没有这些地点：{'、'.join(missing)}")])
        updated = [one for one in current if one not in targets]
        if not updated:
            return md.EditResult(None, [md.Diagnostic(
                f"{where}.locations", "不能删掉最后一个地点（地图至少要有一个）")])

    candidate = md._deep_copy(package)
    material = candidate["materials"][index]
    block = material["body"].setdefault("map", {})
    block["locations"] = list(updated)
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": material_id})


def rename_location(package: Mapping[str, Any], definition_id: str,
                    old_id: str, new_id: str) -> md.EditResult:
    """把一个地点改名，**保持它在数组里的位置**（顺序即界面顺序）。"""
    index = _index_of(package, definition_id)
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"找不到物料：{definition_id}")])
    body = (package.get("materials") or [])[index].get("body")
    if material_kind_of(body) != MAP_KIND:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {definition_id} 不是地图定义")])
    where = f"$.materials[{index}].body.map"
    current, problems = _raw_locations(body, where)
    if problems:
        return md.EditResult(None, problems)
    if old_id not in current:
        return md.EditResult(None, [md.Diagnostic(
            f"{where}.locations", f"地图里没有这个地点：{old_id}")])
    if not isinstance(new_id, str) or not new_id.strip():
        return md.EditResult(None, [md.Diagnostic(
            f"{where}.locations", "新地点 ID 必须是非空字符串")])
    if new_id in current and new_id != old_id:
        return md.EditResult(None, [md.Diagnostic(
            f"{where}.locations", f"地点 ID 重复：{new_id}")])
    updated = [new_id if one == old_id else one for one in current]
    problems = _problems_for(updated, where)
    if problems:
        return md.EditResult(None, problems)
    candidate = md._deep_copy(package)
    candidate["materials"][index]["body"]["map"]["locations"] = updated
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": definition_id})
