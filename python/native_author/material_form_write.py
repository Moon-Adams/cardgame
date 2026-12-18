"""M024 卡模板形态写权限 —— 只做 `T.FORM` 的 `set` 授权。

依据（**先读后写**）：

- C383 派工：`set_form_write(package, definition_id, field_id, enabled) -> EditResult`，
  放在**独立文件**（本文件），直接由物料窗调用，以便返修同时独写 `material_capabilities.py`。
- C378 [M024 能力绑定的实施依据](../../../reports/codex/TASK-00-15/20261208-round378/m024-interface.md)：
  定位 `body.cardAttributes[field_id]`，在候选中增删 `writes["T.FORM"]` 的 `"set"`，
  **保留其他方法权限及未知字段**；未知模板、字段或非卡类型给具名诊断；
  显示 `rank`、从 `plain` 到 `strong` 改 `rank` 为 8 的依赖；
  **取消仍被既有变换消费的授权要给出具体变换位置并保留输入**。
- 真实夹具 `tests/rules_v1/runtime/test_published_example_r268.py` 的形状：

```json
"cardAttributes": {
  "rank": {"type": "integer", "default": 3, "integerMin": 0,
           "integerMax": 10, "writes": {"T.FORM": ["set"]}}
},
"cardForms": {"initial": "plain", "transitions": [
  {"from": "plain", "to": "strong", "set": {"rank": 8}}]}
```

**本片只开放 `T.FORM` 的 `set`**。通用能力 ID、marker 与 event 模板绑定仍缺物料持久化
与编译消费约定，是后续契约项——不能因为 schema 允许额外键就宣称通用绑定已完成。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

METHOD = "T.FORM"
PERMISSION = "set"


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def is_card_template(body: Any) -> bool:
    """UI-created cards declare cardAttributes, legacy files may also specify card."""
    return (isinstance(body, Mapping) and body.get("materialKind", "card") == "card"
            and isinstance(body.get("cardAttributes"), Mapping))


def _attributes(body: Any) -> Mapping | None:
    if not isinstance(body, Mapping):
        return None
    attributes = body.get("cardAttributes")
    return attributes if isinstance(attributes, Mapping) else None


def _writes(attribute: Any) -> Mapping | None:
    if not isinstance(attribute, Mapping):
        return None
    writes = attribute.get("writes")
    return writes if isinstance(writes, Mapping) else None


def form_write_grants(package: Mapping[str, Any],
                      definition_id: str) -> dict:
    """读出该模板每个字段当前的 `T.FORM` 授权状态。

    返回 `{"definitionId", "fields": {fieldId: {"enabled", "transitions"}}, "diagnostics"}`；
    `transitions` 列出**用该字段做 set** 的变换位置（取消授权时要能指出去处）。
    """
    materials = package.get("materials") if isinstance(package, Mapping) else None
    target = None
    for one in materials or []:
        if isinstance(one, Mapping) and one.get("id") == definition_id:
            target = one
            break
    if target is None:
        return {"definitionId": definition_id, "fields": {},
                "diagnostics": [_diag("$.materials",
                                      f"物料包里没有模板 {definition_id!r}")]}
    body = target.get("body")
    if not is_card_template(body):
        return {"definitionId": definition_id, "fields": {},
                "diagnostics": [_diag(
                    "$.materials",
                    f"{definition_id!r} 不是卡模板（materialKind="
                    f"{(body or {}).get('materialKind')!r}）；形态写权限只对卡开放")]}
    attributes = _attributes(body) or {}
    used = _transition_sites(body)
    fields: dict[str, dict] = {}
    for field_id in attributes:
        attribute = attributes[field_id]
        writes = _writes(attribute) or {}
        granted = writes.get(METHOD)
        fields[str(field_id)] = {
            "enabled": isinstance(granted, list) and PERMISSION in granted,
            "transitions": list(used.get(field_id, [])),
        }
    return {"definitionId": definition_id, "fields": fields,
            "diagnostics": []}


def _transition_sites(body: Mapping[str, Any]) -> dict[str, list[str]]:
    """找出每个字段被 `cardForms.transitions[].set` 消费的位置。"""
    sites: dict[str, list[str]] = {}
    forms = body.get("cardForms")
    if not isinstance(forms, Mapping):
        return sites
    for index, transition in enumerate(forms.get("transitions") or []):
        if not isinstance(transition, Mapping):
            continue
        sets = transition.get("set")
        if not isinstance(sets, Mapping):
            continue
        for field_id in sets:
            sites.setdefault(str(field_id), []).append(
                f"body.cardForms.transitions[{index}].set.{field_id}")
    return sites


def set_form_write(package: Mapping[str, Any], definition_id: str,
                   field_id: str, enabled: bool) -> md.EditResult:
    """给某个卡模板字段开启/关闭 `T.FORM` 的 `set` 权限。

    - 只动 `body.cardAttributes[field_id].writes["T.FORM"]` 里的 `"set"`；
    - **保留**其他方法权限（例如 `writes` 里还有别的键）与**未知字段**；
    - 未知模板 / 未知字段 / 非卡类型 → 具名诊断；
    - **取消**仍被 `cardForms.transitions[].set` 消费的授权 → 报出具体变换位置并**保留输入**；
    - 失败时整包保旧（返回 `package=None`）。
    """
    if not isinstance(package, Mapping):
        return md.EditResult(None, [_diag("$", "物料包必须是对象")])
    if not isinstance(definition_id, str) or not definition_id:
        return md.EditResult(None, [_diag("$.definitionId", "模板 ID 必填")])
    if not isinstance(field_id, str) or not field_id:
        return md.EditResult(None, [_diag("$.fieldId", "字段 ID 必填")])
    if not isinstance(enabled, bool):
        return md.EditResult(None, [_diag("$.enabled", "enabled 必须是布尔")])

    materials = package.get("materials")
    if not isinstance(materials, list):
        return md.EditResult(None, [_diag("$.materials", "物料包里没有 materials 数组")])
    position = next((index for index, one in enumerate(materials)
                     if isinstance(one, Mapping) and one.get("id") == definition_id),
                    None)
    if position is None:
        return md.EditResult(None, [_diag(
            "$.materials", f"物料包里没有模板 {definition_id!r}")])
    body = materials[position].get("body")
    if not isinstance(body, Mapping):
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body", "模板没有 body")])
    if not is_card_template(body):
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body.materialKind",
            f"{definition_id!r} 不是卡模板（materialKind="
            f"{body.get('materialKind')!r}）；形态写权限只对卡开放")])
    attributes = _attributes(body)
    if attributes is None:
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body.cardAttributes",
            "卡模板没有 cardAttributes，无法授权形态写权限")])
    if field_id not in attributes:
        known = "、".join(str(one) for one in attributes) or "（空）"
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body.cardAttributes",
            f"卡模板没有字段 {field_id!r}；已声明字段：{known}")])
    attribute = attributes[field_id]
    if not isinstance(attribute, Mapping):
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body.cardAttributes.{field_id}",
            "该字段的声明不是对象")])

    sites = _transition_sites(body).get(field_id, [])
    if not enabled and sites:
        # 取消仍被变换消费的授权：报出位置并**保留输入**
        return md.EditResult(None, [_diag(
            f"$.materials[{definition_id}].body.cardAttributes"
            f".{field_id}.writes.{METHOD}",
            f"该字段的 {METHOD} 写权限仍被形态变换消费（{'、'.join(sites)}）；"
            "先改那些变换再取消授权（本次输入未改）")])

    candidate = md._deep_copy(dict(package))
    target_body = candidate["materials"][position]["body"]
    target_attribute = target_body["cardAttributes"][field_id]
    writes = target_attribute.get("writes")
    if not isinstance(writes, dict):
        writes = {}
        target_attribute["writes"] = writes
    current = writes.get(METHOD)
    permissions = list(current) if isinstance(current, list) else []
    if enabled:
        if PERMISSION not in permissions:
            permissions.append(PERMISSION)
        writes[METHOD] = permissions
    else:
        permissions = [one for one in permissions if one != PERMISSION]
        if permissions:
            writes[METHOD] = permissions
        else:
            # 只删这一个权限；没有别的权限时整条方法键去掉，但**不动其它方法**
            writes.pop(METHOD, None)
        if not writes:
            target_attribute.pop("writes", None)

    problems = md.validate_material_package(candidate)
    if problems:
        return md.EditResult(None, list(problems)[:8])
    return md.EditResult(
        candidate, [],
        {"definitionId": definition_id, "fieldId": field_id,
         "enabled": enabled})
