"""M005：绑定已发布的卡牌引用重置（`resets[调用] = 目标卡实例`）。

`set_reference_reset(package, material_id, field, project, invocation_id,
                     target_id) -> md.EditResult`

只处理**已有实例来源、`refKind=card` 的单值引用**：

- 调用归属由已签的 `rules_reference_reset.list_reset_candidates` 确认 ——
  用**选定工程 + 定义 + 字段 + 调用 id** 一起判，不能只看 id 文字；
- 目标由已签的 `material_refs.reference_candidates(project, "card")` 校验 ——
  凭文字 id 接受一个不存在的卡是不允许的；
- 成功只在副本上写两处：
  1. 字段声明的 `resets[invocation_id] = target_id`；
  2. 字段声明的 `writes["H.WRITE"]` 里补 `reset`（**已授权不重复添加**）；
- 不动当前 `default`、其它调用已配的重置值、其它授权与元数据；
- 按版本走 `validate_material_package`；失败返回定位诊断，输入包不变。

本片只做**既有契约的绑定**：清除绑定、其它 refKind、窗口操作都留后续。
作者侧回读不等于实际执行 —— 运行时结论由单独工单负责。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Mapping

from . import material_document as md
from . import material_refs as mr
from . import rules_reference_reset as rrr

__all__ = ["set_reference_reset", "remove_reference_reset",
           "RESET_METHOD", "RESET_OPERATION", "SUPPORTED_REF_KIND"]

#: 写入方法 id。
RESET_METHOD = "H.WRITE"

#: 重置操作名。
RESET_OPERATION = "reset"

#: 本片只接这一种引用种类。
SUPPORTED_REF_KIND = "card"

#: 省略 `source` 时的默认来源。
DEFAULT_FIELD_SOURCE = "instance"

_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def set_reference_reset(package: Mapping[str, Any], material_id: str,
                        field: str, project: Mapping[str, Any],
                        invocation_id: str,
                        target_id: str) -> md.EditResult:
    """把该字段的重置绑定到 `invocation_id`，目标为卡实例 `target_id`。"""
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _reset_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _reset_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _reset_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _reset_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if not isinstance(project, Mapping):
        return _reset_fail("$.project", "规则工程必须是对象")
    if not isinstance(invocation_id, str) or invocation_id == "":
        return _reset_fail("$.invocationId", "invocationId 必须是非空字符串")
    if not isinstance(target_id, str) or target_id == "":
        return _reset_fail("$.targetId", "targetId 必须是非空字符串")

    # ---- ② 定位字段（与其它引用入口同一套口径）----
    material = md.find_material(package, material_id)
    if material is None:
        return _reset_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _reset_fail(f"$.materials.{material_id}.body", "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _reset_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _reset_fail(
            path, f"没有可绑定的引用字段 {field!r}（本入口只改已有的）")

    # ---- ③ 只接"已有实例来源的单值 card 引用" ----
    field_type = str(existing.get("type") or "")
    if field_type == "derived" or str(existing.get("source") or "") == "derived":
        return _reset_fail(path, "derived 字段只读（本入口不改派生来源）")
    if field_type == "bounded_set":
        return _reset_fail(path, "本片只绑定**单值**引用；集合重置留后续")
    if field_type != "ref":
        return _reset_fail(path, f"{field_type!r} 字段不是引用")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind != SUPPORTED_REF_KIND:
        return _reset_fail(
            f"{path}.refKind",
            f"本片只接 refKind={SUPPORTED_REF_KIND!r}，收到 {ref_kind!r}")
    source = str(existing.get("source") or DEFAULT_FIELD_SOURCE)
    if source != "instance":
        return _reset_fail(
            path,
            f"来源是 {source!r}：只有实例来源的引用能绑定重置")

    # ---- ④ 调用归属：用已签候选确认（不是只看 id 文字）----
    candidates = rrr.list_reset_candidates(project, material_id, field)
    matched = [one for one in candidates
               if one.get("invocationId") == invocation_id]
    if not matched:
        return _reset_fail(
            f"$.invocationId",
            f"调用 {invocation_id!r} 不是该字段的重置候选"
            f"（已签候选：{[one.get('invocationId') for one in candidates]}）；"
            "错宿主、脱离段或 operation 不是 reset 的调用都不算")

    # ---- ⑤ 目标：必须真的在当前工程的卡实例候选里 ----
    targets = mr.reference_candidates(project, SUPPORTED_REF_KIND)
    if target_id not in targets:
        return _reset_fail(
            f"$.targetId",
            f"目标卡实例 {target_id!r} 不在当前工程的卡候选里"
            f"（候选：{list(targets)}）；不能凭文字 id 接受不存在的卡")

    # ---- ⑥ 在副本上写绑定与 reset 授权 ----
    candidate = copy.deepcopy(dict(package))
    target_material = md.find_material(candidate, material_id)
    bucket = target_material.setdefault("body", {}).setdefault(
        "cardAttributes", {})
    if not isinstance(bucket, dict):
        return _reset_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    changed = dict(bucket[field])
    resets = changed.get("resets")
    resets_map: dict[str, Any] = dict(resets) if isinstance(resets, Mapping) else {}
    resets_map[invocation_id] = target_id
    changed["resets"] = resets_map

    granted = changed.get("writes")
    writes: dict[str, Any] = dict(granted) if isinstance(granted, Mapping) else {}
    operations = list(writes.get(RESET_METHOD) or [])
    if RESET_OPERATION not in operations:      # 已授权不重复添加
        operations.append(RESET_OPERATION)
    writes[RESET_METHOD] = operations
    changed["writes"] = writes
    bucket[field] = changed

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "refKind": ref_kind,
                          "invocationId": invocation_id,
                          "targetId": target_id,
                          "segment": matched[0].get("segment"),
                          "operations": operations})


def _reset_fail(path: str, message: str) -> md.EditResult:
    """重置绑定的具名拒绝：`package=None` + 一条定位诊断。"""
    return md.EditResult(None, [md.Diagnostic(path, message)])


def remove_reference_reset(package: Mapping[str, Any], material_id: str,
                           field: str,
                           invocation_id: str) -> md.EditResult:
    """解除该字段上 `invocation_id` 这一条重置绑定。

    与 `set_reference_reset` 的两处**有意**差别（C504）：

    1. **不查候选**：按物料里**已存**的字段与调用键显式删除，所以能清理
       「已不在来源工程里的旧调用」；若也要求当前候选，这类脏绑定就删不掉。
    2. **不动 `reset` 权限**：解除绑定与撤销权限是两种操作，原权限保留。

    只删这一个键：别的绑定、当前 `default`、任何方法的授权都不动。
    删掉最后一条后去掉空 `resets` 键。绑定不存在时给具名诊断并保留原包。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _reset_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _reset_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _reset_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _reset_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if not isinstance(invocation_id, str) or invocation_id == "":
        return _reset_fail("$.invocationId", "invocationId 必须是非空字符串")

    # ---- ② 定位字段（与绑定同一套口径）----
    material = md.find_material(package, material_id)
    if material is None:
        return _reset_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _reset_fail(f"$.materials.{material_id}.body", "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _reset_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _reset_fail(
            path, f"没有可解除的引用字段 {field!r}（本入口只改已有的）")

    field_type = str(existing.get("type") or "")
    if field_type == "derived" or str(existing.get("source") or "") == "derived":
        return _reset_fail(path, "derived 字段只读（本入口不改派生来源）")
    if field_type == "bounded_set":
        return _reset_fail(path, "本片只解除**单值**引用的绑定；集合重置留后续")
    if field_type != "ref":
        return _reset_fail(path, f"{field_type!r} 字段不是引用")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind != SUPPORTED_REF_KIND:
        return _reset_fail(
            f"{path}.refKind",
            f"本片只接 refKind={SUPPORTED_REF_KIND!r}，收到 {ref_kind!r}")

    # ---- ③ 绑定必须真的存在 ----
    resets = existing.get("resets")
    stored = resets if isinstance(resets, Mapping) else {}
    if invocation_id not in stored:
        return _reset_fail(
            f"{path}.resets",
            f"字段 {field!r} 上没有调用 {invocation_id!r} 的重置绑定"
            f"（已有：{list(stored)}）；未改动物料包")

    # ---- ④ 在副本上只删这一个键 ----
    candidate = copy.deepcopy(dict(package))
    target_material = md.find_material(candidate, material_id)
    bucket = target_material.setdefault("body", {}).setdefault(
        "cardAttributes", {})
    if not isinstance(bucket, dict):
        return _reset_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    changed = dict(bucket[field])
    remaining = {key: value for key, value in dict(stored).items()
                 if key != invocation_id}
    if remaining:
        changed["resets"] = remaining
    else:
        changed.pop("resets", None)      # 最后一条删掉就去掉空 resets
    # 注意：**不动** `writes` —— 解除绑定不等于撤销 reset 权限
    bucket[field] = changed

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "refKind": ref_kind,
                          "removed": invocation_id,
                          "remaining": list(remaining),
                          "authorizationKept": bool(
                              (existing.get("writes") or {}).get(
                                  RESET_METHOD))})
