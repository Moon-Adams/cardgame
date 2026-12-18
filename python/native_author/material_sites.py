"""旗帜与设施定义（M013）。

契约（与网页端 `materialForm.ts` / `cardForm.ts` 及冻结 schema 比对）：
- 设施/旗帜都是 `kind="material"` 的定义，靠 `body.materialKind="site_piece"` 声明类别；
- 1.0.0 物料包 schema 里 `materials[].body` 只声明为 `{"type": "object"}`，
  **没有按类别给字段白名单**；网页端 `cardForm.ts` 也只是要求
  `body.materialKind` 与引用的 refKind 相等。
  所以"本版可用字段"在契约层面**没有枚举**，本模块只能做**按键合并**：
  不丢作者已有的扩展键、不擅自增删字段、不发明 schema 里没有的子类别。
- 外观复用命名面机制（`formId`/`faceId` + 六字段样式），由
  `material_document.set_face_style` 负责，不另造外观模型。

**已知债务**：本模块与 `material_pawns.py` 的结构高度相似（都是"非卡物料的
`materialKind` + 自由 body 编辑"）。为不擅自加排期外的新文件、也不动已交付的 M012，
本轮按单行写权写成独立模块；建议后续由 B 决定是否抽一个共用器。

失败一律 `EditResult(package=None)` 且**不改传入的包**。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

SITE_KIND = "site_piece"
OPERATIONS = ("create", "update")
RESERVED_FIELDS = ("materialKind",)


def _kind_of(body: Any) -> str | None:
    if not isinstance(body, Mapping):
        return None
    declared = body.get("materialKind")
    return declared if isinstance(declared, str) else None


def read_sites(package: Mapping[str, Any]) -> list[dict[str, Any]]:
    """列出全部旗帜/设施定义（保持包内顺序），带上除类别外的扩展字段。"""
    found: list[dict[str, Any]] = []
    for material in package.get("materials") or []:
        if not isinstance(material, Mapping):
            continue
        body = material.get("body")
        if _kind_of(body) != SITE_KIND:
            continue
        fields = {key: value for key, value in body.items()
                  if key not in RESERVED_FIELDS}
        found.append({"materialId": str(material.get("id")), "fields": fields})
    return found


def _index_of(package: Mapping[str, Any], material_id: str) -> int | None:
    for position, material in enumerate(package.get("materials") or []):
        if isinstance(material, Mapping) and material.get("id") == material_id:
            return position
    return None


def _check_fields(fields: Any) -> list[md.Diagnostic]:
    if fields is None:
        return []
    if not isinstance(fields, Mapping):
        return [md.Diagnostic("$.fields", "字段必须是对象（键值）")]
    problems: list[md.Diagnostic] = []
    for key in fields:
        if not isinstance(key, str) or not key.strip():
            problems.append(md.Diagnostic("$.fields", "字段名必须是非空字符串"))
        elif key in RESERVED_FIELDS:
            problems.append(md.Diagnostic(
                f"$.fields.{key}",
                f"{key} 是类别声明，不能用字段编辑改（请用对应操作）"))
    return problems


def edit_site(package: Mapping[str, Any], definition_id: str,
              fields: Mapping[str, Any] | None = None,
              appearance: Mapping[str, Any] | None = None,
              operation: str = "update") -> md.EditResult:
    """新建或修改一个旗帜/设施定义。

    - `create`：新建 `materialKind="site_piece"` 的定义，`fields` 作初始扩展字段；
    - `update`：把 `fields` **按键合并**进已有定义（其余键、顺序、ID 全保留）；
    - `appearance`（可选）形状 `{"formId","faceId","style"}`，转交 `set_face_style`。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的设施操作：{operation!r}（可用 {OPERATIONS}）")])
    wanted = (definition_id or "").strip()
    if wanted == "":
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", "旗帜/设施定义 ID 必填")])
    problems = _check_fields(fields)
    if problems:
        return md.EditResult(None, problems)

    if operation == "create":
        result = _create(package, wanted, fields or {})
    elif fields:
        result = _update(package, wanted, fields)
    elif appearance is not None:
        # 只改外观、不碰字段是合法用法（与 M012 同一处坑，别再踩一次）
        index = _index_of(package, wanted)
        if index is None:
            return md.EditResult(None, [md.Diagnostic(
                "$.materials.id", f"找不到物料：{wanted}")])
        if _kind_of((package.get("materials") or [])[index].get("body")) != SITE_KIND:
            return md.EditResult(None, [md.Diagnostic(
                f"$.materials[{index}].body.materialKind",
                f"物料 {wanted} 不是旗帜/设施定义，不能按设施编辑")])
        result = md.EditResult(md._deep_copy(package), [],
                               {"materialId": wanted})
    else:
        result = _update(package, wanted, fields or {})
    if not result.ok:
        return result
    if appearance is not None:
        return _apply_appearance(result.package, wanted, appearance)
    return result


def _create(package: Mapping[str, Any], material_id: str,
            fields: Mapping[str, Any]) -> md.EditResult:
    if _index_of(package, material_id) is not None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"物料 ID 已存在：{material_id}")])
    body: dict[str, Any] = {"materialKind": SITE_KIND}
    for key, value in fields.items():
        body[key] = md._deep_copy(value)
    candidate = md._deep_copy(package)
    candidate.setdefault("materials", []).append({
        "id": material_id, "kind": "material", "body": body})
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": material_id})


def _update(package: Mapping[str, Any], material_id: str,
            fields: Mapping[str, Any]) -> md.EditResult:
    index = _index_of(package, material_id)
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"找不到物料：{material_id}")])
    body = (package.get("materials") or [])[index].get("body")
    if _kind_of(body) != SITE_KIND:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {material_id} 不是旗帜/设施定义，不能按设施编辑")])
    if not fields:
        return md.EditResult(None, [md.Diagnostic(
            "$.fields", "没有要修改的字段")])
    candidate = md._deep_copy(package)
    target_body = candidate["materials"][index]["body"]
    for key, value in fields.items():
        target_body[key] = md._deep_copy(value)
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": material_id})


def _apply_appearance(package: Mapping[str, Any], material_id: str,
                      appearance: Mapping[str, Any]) -> md.EditResult:
    if not isinstance(appearance, Mapping):
        return md.EditResult(None, [md.Diagnostic(
            "$.appearance", "外观必须是对象")])
    form_id = appearance.get("formId")
    face_id = appearance.get("faceId")
    style = appearance.get("style")
    if not isinstance(form_id, str) or not form_id:
        return md.EditResult(None, [md.Diagnostic(
            "$.appearance.formId", "外观必须指定 formId")])
    if not isinstance(face_id, str) or not face_id:
        return md.EditResult(None, [md.Diagnostic(
            "$.appearance.faceId", "外观必须指定 faceId")])
    if not isinstance(style, Mapping):
        return md.EditResult(None, [md.Diagnostic(
            "$.appearance.style", "外观样式必须是对象")])
    return md.set_face_style(package, material_id, form_id, face_id, style)
