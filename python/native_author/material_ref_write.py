"""M005：实例引用的 `H.WRITE` 赋值授权（`set` 一项）。

`set_reference_write(package, material_id, field, enabled) -> md.EditResult`

依据（rules-v1 0.2.9 `CardField` + `compiler/compile.py` +
`runtime/region_method_plan.py`）：

- `H.WRITE` 的授权读法就是**字段声明**上的
  `writes["H.WRITE"]` 列表，且操作必须在列表里 ——
  `region_method_plan.py` 第 386–393 行明确「字段必须显式授权该操作，
  不能靠"方法可调"推出来」；
- 卡牌允许的写入操作是 `set` / `add` / `subtract` / `reset`
  （`CARD_WRITE_OPERATIONS`），本入口只动 **`set`**；
- `source=fixed` 时不得有 `writes`（编译器条件），所以固定值**不能**借此获权。

接受面（与其它引用编辑入口同一套口径）：

1. 字段已存在，且是**单值 `ref`** 或 **`itemType=ref` 的 `bounded_set`**；
2. **来源是 `instance`**（`source` 缺省按 `instance`，与编译器同口径）——
   固定值、派生、运行态都不给授权；
3. `refKind` 在持久化限制内（`real_state` 等运行态拒绝）。

幂等细节：

- 重复开启不会重复添加；
- 撤销后如果 `H.WRITE` 空了，**去掉这个方法键**；如果 `writes` 也空了，
  **去掉 `writes` 本身**（不留空壳）；
- 同方法的其它操作（`add`/`subtract`/`reset`）、其它方法的授权、
  `default` 与 `resets` 一律保留。

本模块只改副本；失败返回定位诊断，输入包不变。不改 `T.FORM`、方法目录或内核，
也不签运行时写入。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Mapping

from . import material_document as md

__all__ = [
    "set_reference_write",
    "WRITE_METHOD",
    "WRITE_OPERATION",
    "DEFAULT_FIELD_SOURCE",
]

#: 卡牌写入的方法 id（`region_method_plan.py` 的授权键）。
WRITE_METHOD = "H.WRITE"

#: 本入口只动这一个操作。
WRITE_OPERATION = "set"

#: 省略 `source` 时的默认来源（编译器口径）。
DEFAULT_FIELD_SOURCE = "instance"

#: 只有这个来源的字段能拿到实例赋值授权。
WRITABLE_SOURCE = "instance"

_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def set_reference_write(package: Mapping[str, Any], material_id: str,
                        field: str, enabled: bool) -> md.EditResult:
    """开启 / 撤销该字段的 `H.WRITE` `set` 授权。

    成功只在副本上改 `writes`；`default`、`resets`、其它授权与元数据保留。
    拒绝时输入包不变。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _write_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _write_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _write_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _write_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if not isinstance(enabled, bool):
        return _write_fail(
            f"$.cardAttributes.{field}.writes",
            f"enabled 必须是布尔，收到 {type(enabled).__name__}")

    # ---- ② 定位 ----
    material = md.find_material(package, material_id)
    if material is None:
        return _write_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _write_fail(f"$.materials.{material_id}.body", "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _write_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _write_fail(
            path, f"没有可授权的字段 {field!r}（本入口只改已有的）")

    # ---- ③ 只对"实例来源的可持久化引用"开放 ----
    field_type = str(existing.get("type") or "")
    declared_source = str(existing.get("source") or "")
    if field_type == "derived" or declared_source == "derived":
        return _write_fail(
            path, "derived 字段只读：它的值由派生表达式算，不能拿写入授权")
    is_set = field_type == "bounded_set"
    if is_set and str(existing.get("itemType") or "") != "ref":
        return _write_fail(
            path, "本入口只授权**引用**字段（ref 或 itemType=ref 的集合）")
    if not is_set and field_type != "ref":
        return _write_fail(
            path, f"{field_type!r} 字段不是引用，没有引用赋值授权可改")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind == "":
        return _write_fail(f"{path}.refKind", "引用缺少 refKind")
    if ref_kind == "real_state":
        return _write_fail(
            f"{path}.refKind",
            "refKind='real_state' 是运行态，不写进物料模板")
    source = declared_source or DEFAULT_FIELD_SOURCE
    if source != WRITABLE_SOURCE:
        return _write_fail(
            path,
            f"来源是 {source!r}：只有实例来源（instance）的字段能拿实例赋值授权"
            "（固定值不接受写入，派生另有来源）")

    # ---- ④ 在副本上改授权 ----
    candidate = copy.deepcopy(dict(package))
    target = md.find_material(candidate, material_id)
    bucket = target.setdefault("body", {}).setdefault("cardAttributes", {})
    if not isinstance(bucket, dict):
        return _write_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    changed = dict(bucket[field])
    granted = changed.get("writes")
    writes: dict[str, Any] = dict(granted) if isinstance(granted, Mapping) else {}
    current = writes.get(WRITE_METHOD)
    operations = list(current) if isinstance(current, (list, tuple)) else []

    if enabled:
        if WRITE_OPERATION not in operations:
            operations.append(WRITE_OPERATION)      # 重复开启不重复添加
    else:
        operations = [one for one in operations if one != WRITE_OPERATION]

    if operations:
        writes[WRITE_METHOD] = operations
    else:
        writes.pop(WRITE_METHOD, None)              # 空了就去掉方法键
    if writes:
        changed["writes"] = writes
    else:
        changed.pop("writes", None)                 # 再空就去掉 writes 本身
    bucket[field] = changed

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "type": field_type,
                          "refKind": ref_kind, "source": source,
                          "enabled": enabled,
                          "operations": list(operations)})


def _write_fail(path: str, message: str) -> md.EditResult:
    """授权编辑的具名拒绝：`package=None` + 一条定位诊断。"""
    return md.EditResult(None, [md.Diagnostic(path, message)])
