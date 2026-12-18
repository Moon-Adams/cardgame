"""M005：卡牌字段的**来源**（`source`）编辑。

`set_field_source(package, material_id, field, source) -> md.EditResult`

只编辑卡牌上**现有可持久化**的引用字段（单值 `ref` 或 `itemType=ref` 的
`bounded_set`）的 `source`。

契约与编译依据（`author-package.schema.json` 的 `CardField` +
`python/rules_v1/compiler/compile.py`）：

- `source` 的合法值是 `fixed` / `instance` / `derived`；
- **省略 `source` 等价于 `instance`** —— 所以"当前来源"要按
  `decl.get("source") or "instance"` 读，不能把缺省当成"没有来源"；
- `source=fixed` 时**不得**同时有 `writes` 或 `resets`（固定值不接受写入授权
  与重置），转 `fixed` 前必须先把它们去掉；
- `derived` 字段只读：它的来源由派生表达式决定，本入口不改。

一条实测出来的重要事实：`material_document.validate_material_package`
**不**校验 `source` 的枚举（连 `bogus` 都能通过），也不校验
`fixed` + `writes` 的冲突——真正的约束在编译器里。所以本模块**自己做**
这两道检查，不指望整包校验兜住。

本模块只改副本的 `source`：默认值、可空性、容量与其他元数据一概保留。
不写窗口、对话框、正式契约或内核。
"""

from __future__ import annotations

import copy
import re
from typing import Any, Mapping

from . import material_document as md

__all__ = [
    "set_field_source",
    "FIELD_SOURCES",
    "DEFAULT_FIELD_SOURCE",
]

#: 本入口接受的来源值（`derived` 只读，不在此列）。
FIELD_SOURCES = ("fixed", "instance")

#: 省略 `source` 时的默认来源（编译器口径）。
DEFAULT_FIELD_SOURCE = "instance"

#: 转 `fixed` 时不允许同时存在的键：固定值不接受写入授权与重置。
FIXED_CONFLICT_KEYS = ("writes", "resets")

#: 与其它作者模块一致的字段名规则。
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def set_field_source(package: Mapping[str, Any], material_id: str,
                     field: str, source: str) -> md.EditResult:
    """把字段的来源改成 `fixed` 或 `instance`。

    只接受**已有、非派生、可持久化**的引用字段（单值 `ref`，或
    `bounded_set` 且 `itemType=ref`）。

    转 `fixed` 时若字段已有 `writes` / `resets`，**拒绝**并指出冲突的键——
    不会静默把它们删掉（那是替作者丢授权）。要固定就把授权显式去掉，另片再做。

    成功只在副本上改 `source`，其余元数据（`default`、`nullable`、
    `maxCount`、`minCount`、`label` 等）原样保留；拒绝时输入包不变。
    """
    # ---- ① 形状 ----
    if not isinstance(package, Mapping):
        return _source_fail("$.package", "物料包必须是对象")
    if not isinstance(material_id, str) or material_id == "":
        return _source_fail("$.materialId", "materialId 必须是非空字符串")
    if not isinstance(field, str) or field == "":
        return _source_fail("$.cardAttributes", "字段名必填")
    if not _FIELD_NAME.fullmatch(field):
        return _source_fail(
            f"$.cardAttributes.{field}",
            "字段名只能用字母/数字/下划线且不以数字开头")
    if source not in FIELD_SOURCES:
        return _source_fail(
            f"$.cardAttributes.{field}.source",
            f"来源只接受 {'/'.join(FIELD_SOURCES)}，收到 {source!r}"
            "（derived 由派生表达式决定，本入口只读）")

    # ---- ② 定位 ----
    material = md.find_material(package, material_id)
    if material is None:
        return _source_fail("$.materials", f"没有物料 {material_id!r}")
    body = material.get("body")
    if body is not None and not isinstance(body, Mapping):
        return _source_fail(f"$.materials.{material_id}.body",
                            "body 不是对象")
    attributes = (body or {}).get("cardAttributes")
    if attributes is not None and not isinstance(attributes, Mapping):
        return _source_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    path = f"$.materials.{material_id}.cardAttributes.{field}"
    existing = (attributes or {}).get(field)
    if not isinstance(existing, Mapping):
        return _source_fail(
            path, f"没有可改来源的字段 {field!r}（本入口只改已有的）")

    # ---- ③ 只改"已有可持久化引用字段" ----
    field_type = str(existing.get("type") or "")
    if field_type == "derived" or str(existing.get("source") or "") == "derived":
        return _source_fail(
            path, "derived 字段只读：来源由派生表达式决定，本入口不改")
    is_set = field_type == "bounded_set"
    if is_set and str(existing.get("itemType") or "") != "ref":
        return _source_fail(
            path, "本入口只改**引用**字段（ref 或 itemType=ref 的集合）")
    if not is_set and field_type != "ref":
        return _source_fail(
            path, f"{field_type!r} 字段不是引用，没有引用来源可改")
    ref_kind = str(existing.get("refKind") or "")
    if ref_kind == "":
        return _source_fail(f"{path}.refKind", "引用缺少 refKind")
    if ref_kind == "real_state":
        return _source_fail(
            f"{path}.refKind",
            "refKind='real_state' 是运行态，不写进物料模板")

    # ---- ④ 转 fixed 时不许有写入授权或重置 ----
    if source == "fixed":
        conflicts = [key for key in FIXED_CONFLICT_KEYS if key in existing]
        if conflicts:
            return _source_fail(
                path,
                f"该字段已有 {conflicts}，固定值不接受写入授权与重置；"
                "先显式去掉这些声明再转 fixed（本入口不替你删）")

    # ---- ⑤ 只在副本上改来源，再按版本校验 ----
    candidate = copy.deepcopy(dict(package))
    target = md.find_material(candidate, material_id)
    bucket = target.setdefault("body", {}).setdefault("cardAttributes", {})
    if not isinstance(bucket, dict):
        return _source_fail(
            f"$.materials.{material_id}.cardAttributes",
            "cardAttributes 不是对象")
    changed = dict(bucket[field])
    changed["source"] = source
    bucket[field] = changed

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [],
                         {"field": field, "type": field_type,
                          "refKind": ref_kind,
                          "source": source,
                          "was": str(existing.get("source")
                                     or DEFAULT_FIELD_SOURCE)})


def _source_fail(path: str, message: str) -> md.EditResult:
    """来源编辑的具名拒绝：`package=None` + 一条定位诊断。"""
    return md.EditResult(None, [md.Diagnostic(path, message)])
