"""资源、骰子、状态标记定义（M014）。

契约（与网页端 `materialForm.ts` / `cardForm.ts` 及冻结 schema 比对）：
- 三者都是 `kind="material"` 的定义，靠 `body.materialKind` 区分：
  `resource` / `die` / `marker`；
- 1.0.0 物料包 schema 里 `materials[].body` 只声明为 `{"type": "object"}`，
  **没有按类别的字段白名单**；网页端也只要求 `body.materialKind` 与引用 refKind 相等。
  所以"编辑可用专属字段"只能做**按键合并**，不发明字段、不丢已有扩展键。
- 外观复用命名面机制，由 `material_document.set_face_style` 负责。

**行内明确不在本项的**（不要顺手做）：
- 完整库存 → E06a
- 骰权重与掷骰 → E06c
- 标记到期 → E05c

本模块是这一族里**唯一带 `kind` 参数**的（`edit_family(..., kind, ...)`），
实现本身就是通用的；M012/M013 的两个模块结构与之相似，可在 B 同意后改成委托，
本轮不擅自改动已交付文件。

失败一律 `EditResult(package=None)` 且**不改传入的包**。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

FAMILY_KINDS = ("resource", "die", "marker")
OPERATIONS = ("create", "update")
RESERVED_FIELDS = ("materialKind",)


def _kind_of(body: Any) -> str | None:
    if not isinstance(body, Mapping):
        return None
    declared = body.get("materialKind")
    return declared if isinstance(declared, str) else None


def read_families(package: Mapping[str, Any],
                  kind: str | None = None) -> list[dict[str, Any]]:
    """列出资源/骰子/标记定义（保持包内顺序）；给了 `kind` 就只列这一类。"""
    found: list[dict[str, Any]] = []
    for material in package.get("materials") or []:
        if not isinstance(material, Mapping):
            continue
        body = material.get("body")
        current = _kind_of(body)
        if current not in FAMILY_KINDS:
            continue
        if kind is not None and current != kind:
            continue
        fields = {key: value for key, value in body.items()
                  if key not in RESERVED_FIELDS}
        found.append({"materialId": str(material.get("id")),
                      "kind": current, "fields": fields})
    return found


def _index_of(package: Mapping[str, Any], material_id: str) -> int | None:
    for position, material in enumerate(package.get("materials") or []):
        if isinstance(material, Mapping) and material.get("id") == material_id:
            return position
    return None


def _check_kind(kind: Any) -> list[md.Diagnostic]:
    if kind not in FAMILY_KINDS:
        return [md.Diagnostic(
            "$.kind",
            f"类别必须是 {FAMILY_KINDS} 之一（当前 {kind!r}）；"
            f"地图/棋子/设施见各自入口")]
    return []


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
                f"{key} 是类别声明，不能用字段编辑改（请在类别参数里选）"))
    return problems


def edit_family(package: Mapping[str, Any], definition_id: str, kind: str,
                fields: Mapping[str, Any] | None = None,
                operation: str = "update",
                appearance: Mapping[str, Any] | None = None) -> md.EditResult:
    """新建或修改一个资源/骰子/标记定义。

    - `create`：新建 `body.materialKind=kind` 的定义，`fields` 作初始扩展字段；
    - `update`：把 `fields` **按键合并**进已有定义；`kind` 必须与现状一致
      （改类别要走新建，不允许原地偷换）；
    - `appearance`（可选）形状 `{"formId","faceId","style"}`，转交 `set_face_style`。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的家族操作：{operation!r}（可用 {OPERATIONS}）")])
    problems = _check_kind(kind)
    if problems:
        return md.EditResult(None, problems)
    wanted = (definition_id or "").strip()
    if wanted == "":
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", "定义 ID 必填")])
    problems = _check_fields(fields)
    if problems:
        return md.EditResult(None, problems)

    if operation == "create":
        result = _create(package, wanted, kind, fields or {})
    elif fields:
        result = _update(package, wanted, kind, fields)
    elif appearance is not None:
        index = _index_of(package, wanted)
        if index is None:
            return md.EditResult(None, [md.Diagnostic(
                "$.materials.id", f"找不到物料：{wanted}")])
        current = _kind_of((package.get("materials") or [])[index].get("body"))
        if current not in FAMILY_KINDS:
            return md.EditResult(None, [md.Diagnostic(
                f"$.materials[{index}].body.materialKind",
                f"物料 {wanted} 不是资源/骰子/标记定义")])
        result = md.EditResult(md._deep_copy(package), [],
                               {"materialId": wanted})
    else:
        result = _update(package, wanted, kind, fields or {})
    if not result.ok:
        return result
    if appearance is not None:
        return _apply_appearance(result.package, wanted, appearance)
    return result


def _create(package: Mapping[str, Any], material_id: str, kind: str,
            fields: Mapping[str, Any]) -> md.EditResult:
    if _index_of(package, material_id) is not None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"物料 ID 已存在：{material_id}")])
    body: dict[str, Any] = {"materialKind": kind}
    for key, value in fields.items():
        body[key] = md._deep_copy(value)
    candidate = md._deep_copy(package)
    candidate.setdefault("materials", []).append({
        "id": material_id, "kind": "material", "body": body})
    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], {"materialId": material_id})


def _update(package: Mapping[str, Any], material_id: str, kind: str,
            fields: Mapping[str, Any]) -> md.EditResult:
    index = _index_of(package, material_id)
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.materials.id", f"找不到物料：{material_id}")])
    body = (package.get("materials") or [])[index].get("body")
    current = _kind_of(body)
    if current not in FAMILY_KINDS:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {material_id} 不是资源/骰子/标记定义")])
    if current != kind:
        return md.EditResult(None, [md.Diagnostic(
            f"$.materials[{index}].body.materialKind",
            f"物料 {material_id} 现在是 {current}，不能用 {kind} 编辑；"
            f"要换类别请新建一个定义")])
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
