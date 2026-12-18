"""棋子定义（M012）。

契约（与网页端 `materialForm.ts` 比对）：
- 棋子也是 `kind="material"` 的定义，靠 `body.materialKind="pawn"` 声明类别；
- 网页端**没有**棋子专属字段白名单——`body` 除 `materialKind` 外是自由扩展区，
  所以"编辑字段"只能是**按键合并**，不得整块替换、不得丢掉作者已有的扩展键；
- 外观**只复用**该种类已支持的命名面机制（`formId`/`faceId` + 六字段样式），
  由 `material_document.set_face_style` 负责，本模块不另造外观模型。

本模块只做模型：不改盘、不弹窗。失败一律 `EditResult(package=None)` 且**不改传入的包**。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

PAWN_KIND = "pawn"
OPERATIONS = ("create", "update")
# `materialKind` 是类别声明本身，不许当普通字段改
RESERVED_FIELDS = ("materialKind",)


def _kind_of(body: Any) -> str | None:
    if not isinstance(body, Mapping):
        return None
    declared = body.get("materialKind")
    return declared if isinstance(declared, str) else None


def read_pawns(package: Mapping[str, Any]) -> list[dict[str, Any]]:
    """列出全部棋子定义（保持包内顺序），带上除类别外的扩展字段。"""
    found: list[dict[str, Any]] = []
    for material in package.get("materials") or []:
        if not isinstance(material, Mapping):
            continue
        body = material.get("body")
        if _kind_of(body) != PAWN_KIND:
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


def edit_pawn(package: Mapping[str, Any], definition_id: str,
              fields: Mapping[str, Any] | None = None,
              appearance: Mapping[str, Any] | None = None,
              operation: str = "update") -> md.EditResult:
    """新建或修改一个棋子定义。

    - `create`：新建 `materialKind="pawn"` 的定义，`fields` 作为初始扩展字段；
    - `update`：把 `fields` **按键合并**进已有棋子（其余键、顺序、ID 全部保留）；
    - `appearance`（可选）形如 `{"formId":..,"faceId":..,"style":{...}}`，
      转交 `set_face_style`，**不在这里另造外观模型**。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的棋子操作：{operation!r}（可用 {OPERATIONS}）")])
    wanted = (definition_id or "").strip()
    if wanted == "":
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", "棋子定义 ID 必填")])
    problems = _check_fields(fields)
    if problems:
        return md.EditResult(None, problems)

    if operation == "create":
        result = _create(package, wanted, fields or {})
    elif fields:
        result = _update(package, wanted, fields)
    elif appearance is not None:
        # 只改外观、不碰字段：合法用法，不能因为"没有字段"就报错。
        # 但仍要确认目标存在且确实是棋子（后面 _apply_appearance 也会经 _face_target 验）。
        index = _index_of(package, wanted)
        if index is None:
            return md.EditResult(None, [md.Diagnostic(
                "$.materials.id", f"找不到物料：{wanted}")])
        if _kind_of((package.get("materials") or [])[index].get("body")) != PAWN_KIND:
            return md.EditResult(None, [md.Diagnostic(
                f"$.materials[{index}].body.materialKind",
                f"物料 {wanted} 不是棋子定义，不能按棋子编辑")])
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
    body: dict[str, Any] = {"materialKind": PAWN_KIND}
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
    material = (package.get("materials") or [])[index]
    body = material.get("body")
    if _kind_of(body) != PAWN_KIND:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {material_id} 不是棋子定义，不能按棋子编辑")])
    if not fields:
        # 没有任何字段可改：**不当成功**，也不假装改过（调用方需要知道是空操作）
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
    # 复用既有命名面机制，不在这里另造一套
    return md.set_face_style(package, material_id, form_id, face_id, style)
