"""M024 第二片：区域容量目标读取（只读适配）。

契约依据（`packages/editor/src/rules-v1/capacitySelection.ts`，**只读**适配）：

- 回答两个问题：① 这份**规则工程**里有哪些可编辑的 region（列表 + 不可编辑原因）；
  ② 某个 `definitionId` 是否是**有效选择**（失效 id 不得悄悄落到第一项）。
- **数值规则不在这里**：非负安全整数、`0` 有含义、无容量或非法原值不补默认，
  由 `rules_definitions.edit_definition(operation="set_capacity")` 负责。
  本模块只做**定位与可编辑性判断**。
- `diagnostics` 只放「文档无法解析」这类让整个选择不可信的情况；
  「包里没有 region 定义」是**可用性说明**（导航提示），**不是**作者错误，
  页面据此禁用本区但**不得**阻断编译/运行。

**本模块未实现能力绑定**（`bind_capability(package, definition_id, capability_ids)`）：
M024 行提到的这个函数需要物料包里「能力声明与依赖」的契约形状，
我手上没有权威来源（`author-package.schema.json` 里 `capability` 只是
`definitionKind` 的一个取值）。**不按猜测写**，留待 B/C 给出实施参考后再做。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


def _label(definition: Mapping[str, Any]) -> str:
    """页面显示用短标签：优先 `label`/`name`，否则回退到 id。"""
    body = definition.get("body")
    for container in (definition, body if isinstance(body, Mapping) else None):
        if not isinstance(container, Mapping):
            continue
        for key in ("label", "name"):
            value = container.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return str(definition.get("id"))


def _members_of(definition: Mapping[str, Any]) -> Any:
    """取出 `body.capacities.members` 的**原值**（缺失时返回 `_MISSING`）。"""
    body = definition.get("body")
    if not isinstance(body, Mapping):
        return _MISSING
    capacities = body.get("capacities")
    if not isinstance(capacities, Mapping):
        return _MISSING
    return capacities.get("members", _MISSING)


_MISSING = object()


def capacity_targets(project: Mapping[str, Any]) -> dict:
    """列出规则工程里可编辑的 region 容量目标。

    返回 `{"targets": [...], "diagnostics": [...], "guidance": str}`：
    - `targets` 每项 `{id, label, editable, members?, reason?}`；
    - `diagnostics` 只在**文档不可用**时非空（此时页面才该阻断编译/运行）；
    - `guidance` 是**可用性说明**（例如"这份工程里没有区域定义"），
      **不是**作者错误，页面据此禁用本区即可。
    """
    diagnostics: list[md.Diagnostic] = []
    if not isinstance(project, Mapping):
        return {"targets": [],
                "diagnostics": [_diag("$", "规则工程必须是对象")],
                "guidance": ""}
    document = project.get("document")
    if not isinstance(document, Mapping):
        return {"targets": [],
                "diagnostics": [_diag("$.document", "工程里没有可用的 document")],
                "guidance": ""}
    definitions = document.get("definitions")
    if not isinstance(definitions, list):
        return {"targets": [], "diagnostics": [],
                "guidance": "这份工程没有 definitions 数组，容量面板不可用"}

    targets: list[dict] = []
    for index, definition in enumerate(definitions):
        if not isinstance(definition, Mapping) or \
                definition.get("kind") != "region":
            continue
        identifier = definition.get("id")
        if not isinstance(identifier, str) or not identifier:
            continue
        members = _members_of(definition)
        if members is _MISSING:
            targets.append({
                "id": identifier, "label": _label(definition),
                "editable": False,
                "reason": "区域没有 body.capacities.members；按规则**不补默认值**，"
                          "需先显式设置容量",
            })
            continue
        if isinstance(members, bool) or not isinstance(members, int):
            targets.append({
                "id": identifier, "label": _label(definition),
                "editable": False,
                "reason": f"members 原值不是整数（{members!r}）；按规则**不修正**原值",
            })
            continue
        if members < 0 or members > md.SAFE_INTEGER:
            targets.append({
                "id": identifier, "label": _label(definition),
                "editable": False,
                "reason": "members 超出非负安全整数范围；按规则**不修正**原值",
            })
            continue
        targets.append({"id": identifier, "label": _label(definition),
                        "editable": True, "members": members})

    guidance = "" if targets else \
        "这份工程里没有区域定义（region）；容量面板不可用，但工程本身合法"
    return {"targets": targets, "diagnostics": diagnostics,
            "guidance": guidance}


def read_capacity_selection(project: Mapping[str, Any],
                            definition_id: str) -> dict:
    """判断某个 `definitionId` 是否是**有效可选**的容量目标。

    返回 `{"ok", "target", "diagnostics"}`。

    两条边界（C378 `QA-M024-CAP01`）：

    1. **失效 id 不得悄悄落到第一项**——找不到就 `ok=False` 并列出可选项；
    2. **不可编辑的区域也不是有效选择**——`missing`（没有
       `body.capacities.members`）与 `bad.members=true`（原值不是整数）都返回
       `ok=False` 并给出具名原因，与 `set_capacity` 的写入判据一致。
       v1 只要 id 命中就 `ok=True`（C378 实测 `missing`/`bad` 均误通过），
       于是作者选中一个根本不能写的目标，点写入才被拒。

    `ok=False` 时调用方保持当前选择与原工程；`capacity_targets` 仍然列出**全部**区域
    供查看（那是清单的职责，与"能否选中/编辑"分开）。
    """
    outcome = capacity_targets(project)
    targets = outcome["targets"]
    if not targets:
        return {"ok": False, "target": None,
                "diagnostics": [_diag(
                    "$.definitionId",
                    outcome["guidance"] or "没有可选的容量目标")]}
    for one in targets:
        if one["id"] != definition_id:
            continue
        if not one.get("editable"):
            return {"ok": False, "target": None,
                    "diagnostics": [_diag(
                        f"$.definitionId",
                        f"区域 {definition_id!r} 不可编辑："
                        f"{one.get('reason') or '当前不可写入容量'}")]}
        return {"ok": True, "target": dict(one), "diagnostics": []}
    available = "、".join(str(one["id"]) for one in targets)
    return {"ok": False, "target": None,
            "diagnostics": [_diag(
                "$.definitionId",
                f"没有区域 {definition_id!r}；可选：{available}"
                f"（不会自动落到第一项）")]}
