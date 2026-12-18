"""M030：桌面布局模型（`document.presentation` 的 canvas 与 elements）。

契约依据（**先读后写**，全部引自 `rules-v1/0.2.9`）：

- `presentation.schema.json#/$defs/Presentation`：必填 `canvas`、`elements`，
  `additionalProperties: false`；另有 `actorVisibility`/`objectBindings`/`resultBindings`。
- `Element`：必填 `id`/`kind`/`x`/`y`/`width`/`height`/`zIndex`；
  `x`/`y` 是 number，`width`/`height` 是 `> 0` 的 number，`zIndex` 是 integer，
  `binding`/`style` 是 object，`additionalProperties: false`。
- `presentationForm.ts` 第 191 行注释：schema **没有** elements 唯一 id 约束，
  而 `moveElement` 按 id 匹配**全部** —— 重复 id 会让一次拖动改到多个元素。
  B417-L 据此要求「元素 ID 在同一布局内唯一」。
- 布局元素的命名面引用在 `binding.appearance = {definitionRef: {id}, formId, faceId}`
  （见 `layout_assets.element_references`），用 `resolve_face` 按**三个稳定 ID** 核。

B417-L 的裁定（本模块据此实现，不另猜）：

- **0.2.9 单布局，没有 `layout_id`**，只读写 `document.presentation`；
- 首次创建遇 `presentation` 缺省或 `null`：按旧页默认 **960×640**、空 `elements` 起草；
- `geometry` 是 `{x, y, width, height}`，新增默认 **0/0/120/60**，宽高必须为正；
- `z` 是整数 `zIndex`，默认 **0**；`visibility` 写顶层 `actorVisibility`；
- **保留其他元素与 canvas 扩展键**；
- **几何只接受整数**：遇小数给具名提示并**保留原值**，**禁止取整**
  （小数布局无损迁移由 B 另发新版本）；
- 旧件已重号：**列出 ID 与冲突下标、保留原件，不自动改号、不任选一项、不批量移动**；
- 未知 `kind` **保留**，不拒绝。

只做模型：不弹窗、不改盘。工作台窗口在 `layout_window.py`（后续）。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

# M030-DECIMAL-C424：1.2.0 起四项几何接受小数；其它版本仍是整数口径。
GEOMETRY_FORMAT_VERSION = "1.2.0"
SAFE_INTEGER = md.SAFE_INTEGER

__all__ = [
    "DEFAULT_CANVAS",
    "DEFAULT_GEOMETRY",
    "ELEMENT_OPERATIONS",
    "canvas_size",
    "create_presentation",
    "duplicate_ids",
    "edit_canvas_size",
    "edit_element",
    "read_elements",
    "resolve_element_face",
]

# 旧页（`presentationForm.ts`）的默认值，B417-L 指定沿用
DEFAULT_CANVAS = {"width": 960, "height": 640}
DEFAULT_GEOMETRY = {"x": 0, "y": 0, "width": 120, "height": 60}

ELEMENT_OPERATIONS = ("create", "update", "remove")

_GEOMETRY_KEYS = ("x", "y", "width", "height")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _is_integer(value: Any) -> bool:
    """严格整数：`bool` 不算整数，`10.0` 也不算（几何只收整数）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _presentation(document: Mapping[str, Any]) -> dict | None:
    one = document.get("presentation")
    return one if isinstance(one, dict) else None


def canvas_size(project: Mapping[str, Any]) -> dict | None:
    """当前画布尺寸；没有布局时 `None`。"""
    document = _document(project)
    presentation = _presentation(document)
    if presentation is None:
        return None
    canvas = presentation.get("canvas")
    if not isinstance(canvas, dict):
        return None
    return {"width": canvas.get("width"), "height": canvas.get("height")}


def create_presentation(project: Mapping[str, Any]) -> md.EditResult:
    """显式创建默认尺寸的空白布局。已有布局或异常原值均保留。"""
    path = "document.presentation"
    if _document(project).get("presentation") is not None:
        return _fail(project, [{"code": "LAYOUT-034", "path": path,
                                "message": "当前工程已有布局数据，无法创建空白布局"}])
    candidate = md._deep_copy(dict(project))
    _document(candidate)["presentation"] = _fresh_presentation()
    validation = rd.validate_rules_project(candidate)
    if validation:
        return _fail(project, [{"code": "LAYOUT-900", "path": "document",
                                "message": "；".join(
                                    str(one) for one in validation[:3])}])
    return md.EditResult(candidate, [], {"changed": True})


def edit_canvas_size(project: Mapping[str, Any], width: Any,
                     height: Any) -> md.EditResult:
    """改画布宽高（M030-CANVAS-SIZE-C438）。

    照 `presentationForm.ts::editPresentationCanvas`：

    - **复制**已有 `presentation.canvas` 再改宽高——其他键（如 `extra`）、
      元素与绑定**原样保留**；
    - 只接受**正安全整数**；**拒绝布尔**（`True` 会被 `isinstance(int)` 收下）、
      **拒绝零与负数**；
    - 失败**不改原件**。
    """
    if not isinstance(project, Mapping):
        return md.EditResult(None, [{"code": "LAYOUT-001", "path": "$",
                                     "message": "工程必须是对象"}])
    original = md._deep_copy(dict(project))
    problems: list[dict] = []
    for key, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append({
                "code": "LAYOUT-030", "path": f"presentation.canvas.{key}",
                "message": f"{key} 只接受整数，收到 {value!r}"})
            continue
        if value <= 0:
            problems.append({
                "code": "LAYOUT-031", "path": f"presentation.canvas.{key}",
                "message": f"{key} 必须大于 0，收到 {value}"})
            continue
        if value > SAFE_INTEGER:
            problems.append({
                "code": "LAYOUT-032", "path": f"presentation.canvas.{key}",
                "message": f"{key} 超出支持范围（最大 {SAFE_INTEGER}），"
                           f"收到 {value}"})
    if problems:
        return md.EditResult(original, problems)

    document = _document(original)
    presentation = document.get("presentation")
    if not isinstance(presentation, dict):
        # C440 `QA-M030-CANVAS-CREATE01`：**没有布局就拒绝**，不替作者建一份。
        # 改尺寸是"改已有布局"的操作；凭空造 `presentation` 会让作者以为自己
        # 只是调了个数字，其实顺带建了整个布局。定位到 `document.presentation`
        # 并提示先创建布局，**原工程一字不动**。
        return md.EditResult(original, [{
            "code": "LAYOUT-033",
            "path": "document.presentation",
            "message": "这份工程还没有布局（document.presentation）；"
                       "请先用「插入元素」创建布局，再改画布尺寸"}])
    if not isinstance(presentation.get("elements"), list):
        presentation["elements"] = []
    canvas = presentation.get("canvas")
    # **复制**再改：其他键（如 `extra`）保留
    next_canvas = (md._deep_copy(dict(canvas))
                   if isinstance(canvas, dict) else {})
    next_canvas["width"] = width
    next_canvas["height"] = height
    presentation["canvas"] = next_canvas

    validation = rd.validate_rules_project(original)
    if validation:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [{"code": "LAYOUT-900", "path": "document",
              "message": "；".join(str(one) for one in validation[:3])}])
    return md.EditResult(original, [],
                         {"changed": True, "width": width,
                          "height": height})


def read_elements(project: Mapping[str, Any]) -> list[dict]:
    document = _document(project)
    presentation = _presentation(document)
    if presentation is None:
        return []
    return [md._deep_copy(one) for one in presentation.get("elements") or []
            if isinstance(one, dict)]


def duplicate_ids(project: Mapping[str, Any]) -> dict[str, list[int]]:
    """**旧件可能已经重号**：给出 `{id: [冲突下标…]}`（只列重复的）。"""
    document = _document(project)
    presentation = _presentation(document)
    if presentation is None:
        return {}
    seen: dict[str, list[int]] = {}
    for index, one in enumerate(presentation.get("elements") or []):
        if not isinstance(one, dict):
            continue
        identifier = one.get("id")
        if isinstance(identifier, str) and identifier:
            seen.setdefault(identifier, []).append(index)
    return {identifier: places for identifier, places in seen.items()
            if len(places) > 1}


def resolve_element_face(project: Mapping[str, Any],
                         element_id: str) -> dict | None:
    """按元素的 `binding.appearance` 解析命名面。

    三个稳定 ID 从 `appearance.definitionRef.id` / `formId` / `faceId` 取；
    元素没有面引用时返回 `None`。
    """
    from . import layout_assets as la

    for one in read_elements(project):
        if one.get("id") != element_id:
            continue
        binding = one.get("binding")
        appearance = (binding.get("appearance")
                      if isinstance(binding, Mapping) else None)
        if not isinstance(appearance, Mapping):
            return None
        reference = appearance.get("definitionRef")
        definition_id = (reference.get("id")
                         if isinstance(reference, Mapping) else None)
        form_id = appearance.get("formId")
        face_id = appearance.get("faceId")
        if not (isinstance(definition_id, str) and definition_id
                and isinstance(form_id, str) and form_id
                and isinstance(face_id, str) and face_id):
            return None
        return la.resolve_face(project, definition_id, form_id, face_id)
    return None


def _check_binding_face(project: Mapping[str, Any], binding: Any,
                        problems: list[dict]) -> None:
    """C419 `QA-M030-FACE01`：带 `binding.appearance` 时按稳定 ID 核命名面。

    B417-L 要求「牌面用 `layout_assets.resolve_face` 核稳定引用」。修前这里只把
    `binding` 深拷贝进去，于是 `qaPoster/qaPrint/qaAbsent` 这种指向**不存在**面的
    引用也会被存进候选，直到窗口层才发现没图。

    只在**给了外观**时核；非外观绑定沿旧行为（`binding` 只是对象就能存）。
    """
    if not isinstance(binding, Mapping):
        return
    appearance = binding.get("appearance")
    if not isinstance(appearance, Mapping):
        return
    from . import layout_assets as la

    reference = appearance.get("definitionRef")
    definition_id = reference.get("id") if isinstance(reference, Mapping) else None
    form_id = appearance.get("formId")
    face_id = appearance.get("faceId")
    missing = [name for name, value in (("definitionRef.id", definition_id),
                                        ("formId", form_id),
                                        ("faceId", face_id))
               if not (isinstance(value, str) and value)]
    if missing:
        problems.append({
            "code": "LAYOUT-022",
            "path": "presentation.elements.binding.appearance",
            "message": f"外观引用缺少稳定 ID：{'、'.join(missing)}；"
                       f"需要 definitionRef.id / formId / faceId 三个都非空"})
        return
    outcome = la.resolve_face(project, definition_id, form_id, face_id)
    if outcome.get("ok"):
        return
    detail = ""
    if outcome.get("diagnostics"):
        detail = "：" + str(outcome["diagnostics"][0])
    problems.append({
        "code": "LAYOUT-023",
        "path": "presentation.elements.binding.appearance",
        "message": f"命名面解析失败（{definition_id} / {form_id} / {face_id}）"
                   f"{detail}；绑定未采用，原件保留，请改指向已存在的面"})


def _fail(project: Mapping[str, Any], problems: list[dict]) -> md.EditResult:
    return md.EditResult(dict(project), problems, {"changed": False})


def _fresh_presentation() -> dict:
    """首次创建：旧页默认 960×640、空 elements。"""
    return {"canvas": dict(DEFAULT_CANVAS), "elements": []}


def _geometry_version(project: Mapping[str, Any]) -> str:
    """工程的 `formatVersion`；非对象时给空串（走整数口径）。"""
    if not isinstance(project, Mapping):
        return ""
    version = project.get("formatVersion")
    return version if isinstance(version, str) else ""


def _is_decimal_ok(value: Any) -> tuple[bool, str]:
    """1.2.0 的**小数几何**判据：有限、范围内、**精度合规**。

    - 布尔**不是**数（`True` 会被 `isinstance(int)` 接受，必须单独排除）；
    - 绝对值 ≤ `SAFE_INTEGER`（与契约同口径）；
    - **双精度往返后最短十进制必须数值相等**——否则读回会变成别的值。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False, "必须是数（布尔不算）"
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return False, "必须是有限数"
    if abs(number) > SAFE_INTEGER:
        return False, f"绝对值超出 {SAFE_INTEGER}"
    if float(repr(number)) != number:
        return False, "无法经最短十进制往返表示（读回会变成别的值）"
    return True, ""


def _check_geometry(raw: Any, *, creating: bool,
                    problems: list[dict],
                    project_version: str = "") -> dict:
    """校验几何：按**工程版本**分流；**不给就取默认/不改**。

    - `project_version == "1.2.0"`：四项几何接受合规小数（见 `_is_decimal_ok`）；
    - 其它版本：**只收整数**（1.0.0/1.1.0 的行为一行不改）。
    宽高恒须为正；`zIndex` 不在本函数范围（它永远是整数）。
    """
    decimal = project_version == GEOMETRY_FORMAT_VERSION
    if raw is None:
        return dict(DEFAULT_GEOMETRY) if creating else {}
    if not isinstance(raw, Mapping):
        problems.append({"code": "LAYOUT-010",
                         "path": "presentation.elements.geometry",
                         "message": "geometry 必须是对象（x/y/width/height）"})
        return {}
    unknown = [str(one) for one in raw if one not in _GEOMETRY_KEYS]
    if unknown:
        problems.append({"code": "LAYOUT-011",
                         "path": "presentation.elements.geometry",
                         "message": f"geometry 里有未定义的键：{'、'.join(unknown)}；"
                                    f"只接受 {'/'.join(_GEOMETRY_KEYS)}"})
    accepted: dict = {}
    for key in _GEOMETRY_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if decimal:
            ok, why = _is_decimal_ok(value)
            if not ok:
                problems.append({
                    "code": "LAYOUT-012",
                    "path": f"presentation.elements.geometry.{key}",
                    "message": f"{key} 不是合规的几何值：{why}（收到 {value!r}）；"
                               f"原值保留，不取整"})
                continue
            number = float(value)
            if key in ("width", "height") and number <= 0:
                problems.append({
                    "code": "LAYOUT-013",
                    "path": f"presentation.elements.geometry.{key}",
                    "message": f"{key} 必须大于 0，收到 {value}"})
                continue
            accepted[key] = int(number) if number.is_integer() else number
            continue
        if not _is_integer(value):
            # **禁止取整**：给具名提示并保留原值（B417-L 明确）
            problems.append({
                "code": "LAYOUT-012",
                "path": f"presentation.elements.geometry.{key}",
                "message": f"{key} 只接受整数，收到 {value!r}；"
                           f"本片不取整，原值保留（1.2.0 起才接受小数）"})
            continue
        if key in ("width", "height") and value <= 0:
            problems.append({
                "code": "LAYOUT-013",
                "path": f"presentation.elements.geometry.{key}",
                "message": f"{key} 必须大于 0，收到 {value}"})
            continue
        accepted[key] = value
    if creating:
        for key, value in DEFAULT_GEOMETRY.items():
            accepted.setdefault(key, value)
    return accepted


def edit_element(project: Mapping[str, Any], element_id: str, operation: str,
                 *, kind: str | None = None,
                 geometry: Any = None,
                 z: Any = None,
                 style: Any = None,
                 binding: Any = None,
                 visibility: Any = None) -> md.EditResult:
    """增/改/删一个布局元素。**只读写工程副本的 `document.presentation`。**

    - `create`：要非空 `kind`；缺 `geometry` 取 0/0/120/60、缺 `z` 取 0；
    - `update`：**只改给出的字段**，未给出的保持原值；
    - `remove`：按 id 删除元素及对应显示条件；`visibility` 用于增改；
    - 失败时原工程逐字节不变。
    """
    package = md._deep_copy(dict(project))
    # C419 `QA-M030-ATOMIC01`：**输入副本与工作候选分离**。所有失败一律返回
    # `original`（逐字节等于输入），不能把已经改了一半的候选（例如已写进 z、
    # 或已挂上空布局）带回去。修前 `_fail(original, …)` 交的就是被局部改过的候选。
    original = md._deep_copy(dict(project))
    document = _document(package)
    problems: list[dict] = []

    identifier = str(element_id or "")
    if operation != "remove":
        identifier = identifier.strip()
    if not identifier.strip():
        return _fail(original, [{"code": "LAYOUT-001",
                                 "path": "presentation.elements.id",
                                 "message": "元素 id 不能为空"}])
    if operation not in ELEMENT_OPERATIONS:
        return _fail(original, [{"code": "LAYOUT-002",
                                 "path": "presentation.elements",
                                 "message": f"未知操作 {operation!r}；"
                                            f"可选：{'、'.join(ELEMENT_OPERATIONS)}"}])

    presentation = _presentation(document)
    if presentation is None:
        if operation != "create":
            return _fail(original, [{"code": "LAYOUT-003",
                                     "path": "document.presentation",
                                     "message": f"工程还没有布局，无法 {operation}；"
                                                f"先 create 一个元素"}])
        presentation = _fresh_presentation()
        document["presentation"] = presentation

    elements = presentation.get("elements")
    if not isinstance(elements, list):
        elements = []
        presentation["elements"] = elements

    places = [index for index, one in enumerate(elements)
              if isinstance(one, dict) and one.get("id") == identifier]

    # ── 旧件重号：**任何**重号都先拦下 ──────────────────────────────────
    # C419 `QA-M030-DUP01`：修前只查"本次目标是否在重复集里"，于是布局里
    # `qaLeft` 在下标 0/2 重号时，改**别的**唯一元素仍被放行，把重号留在原处。
    # 作者侧要求同布局 ID 唯一，重号状态下任何写入都不该发生。
    existing_dupes = duplicate_ids(package)
    if existing_dupes:
        detail = "；".join(
            f"元素 {one} 重复（下标 {'、'.join(str(place) for place in places_)}）"
            for one, places_ in sorted(existing_dupes.items()))
        return _fail(original, [{
            "code": "LAYOUT-004",
            "path": "presentation.elements",
            "message": f"布局里已有重号：{detail}；"
                       f"本片不改号、不任选、不批量移动，"
                       f"请作者先手工消歧再编辑"}])

    if operation == "create":
        if places:
            return _fail(original, [{
                "code": "LAYOUT-005",
                "path": "presentation.elements",
                "message": f"元素 id {identifier} 已存在（下标 {places[0]}）；"
                           f"新增撞名被拒"}])
        label = str(kind or "").strip()
        if not label:
            return _fail(original, [{"code": "LAYOUT-006",
                                    "path": "presentation.elements.kind",
                                    "message": "新增元素必须给非空 kind"}])
        accepted = _check_geometry(geometry, creating=True, problems=problems,
                                 project_version=_geometry_version(package))
        depth = 0 if z is None else z
        if not _is_integer(depth):
            problems.append({"code": "LAYOUT-014",
                             "path": "presentation.elements.zIndex",
                             "message": f"z 只接受整数，收到 {depth!r}"})
        if problems:
            return _fail(original, problems)
        element: dict[str, Any] = {
            "id": identifier, "kind": label,
            "x": accepted["x"], "y": accepted["y"],
            "width": accepted["width"], "height": accepted["height"],
            "zIndex": depth,
        }
        if style is not None:
            element["style"] = md._deep_copy(dict(style)) if isinstance(
                style, Mapping) else style
        if binding is not None:
            _check_binding_face(package, binding, problems)
            if problems:
                return _fail(original, problems)
            element["binding"] = md._deep_copy(dict(binding)) if isinstance(
                binding, Mapping) else binding
        elements.append(element)
    elif operation == "update":
        if not places:
            return _fail(original, [{
                "code": "LAYOUT-007", "path": "presentation.elements",
                "message": f"布局里没有元素 {identifier}"}])
        element = elements[places[0]]
        if kind is not None:
            label = str(kind).strip()
            if not label:
                return _fail(original, [{
                    "code": "LAYOUT-006", "path": "presentation.elements.kind",
                    "message": "kind 不能改成空"}])
            element["kind"] = label
        geometry_changes = _check_geometry(
            geometry, creating=False, problems=problems,
            project_version=_geometry_version(package))
        if z is not None:
            if _is_integer(z):
                element["zIndex"] = z
            else:
                problems.append({"code": "LAYOUT-014",
                                 "path": "presentation.elements.zIndex",
                                 "message": f"z 只接受整数，收到 {z!r}"})
        if style is not None:
            if isinstance(style, Mapping):
                element["style"] = md._deep_copy(dict(style))
            else:
                problems.append({"code": "LAYOUT-015",
                                 "path": "presentation.elements.style",
                                 "message": "style 必须是对象"})
        if binding is not None:
            if isinstance(binding, Mapping):
                _check_binding_face(package, binding, problems)
                element["binding"] = md._deep_copy(dict(binding))
            else:
                problems.append({"code": "LAYOUT-016",
                                 "path": "presentation.elements.binding",
                                 "message": "binding 必须是对象"})
        if problems:
            return _fail(original, problems)
        for key, value in geometry_changes.items():
            element[key] = value
    else:  # remove
        if not places:
            return _fail(original, [{
                "code": "LAYOUT-007", "path": "presentation.elements",
                "message": f"布局里没有元素 {identifier}"}])
        for key in ("objectBindings", "resultBindings"):
            bindings = presentation.get(key)
            if isinstance(bindings, list) and bindings:
                return _fail(original, [{
                    "code": "LAYOUT-035", "path": f"presentation.{key}",
                    "message": f"{key} 还有 {len(bindings)} 条未解释的绑定，"
                               "无法确认引用关系，暂不删除元素"}])
        elements.pop(places[0])
        entries = presentation.get("actorVisibility")
        if isinstance(entries, list):
            kept = [one for one in entries
                    if not isinstance(one, dict) or one.get("elementId") != identifier]
            if len(kept) != len(entries):
                if kept:
                    presentation["actorVisibility"] = kept
                else:
                    del presentation["actorVisibility"]

    # `visibility` 写**顶层** `actorVisibility`（旧页口径），不动其他键。
    #
    # 形状照 `presentationForm.ts` 第 1148-1199 行：`actorVisibility` 是**数组**，
    # 每条是 `{elementId, actors: [非空字符串…]}`；**每个元素只能有一条**，
    # 重复要定位、**不自动去重**、保留原值。我最初按"字典合并"实现是错的
    # （`actorVisibility` 不是对象），这里按契约改正。
    if visibility is not None and operation != "remove":
        actors = visibility
        if isinstance(visibility, Mapping):
            # 给对象就必须带 `actors`；`{"p1": true}` 这种结构错正是旧页点名的
            # `actorVisibility: {...}` 误用，不能静默当成空处理
            if "actors" not in visibility:
                return _fail(original, [{
                    "code": "LAYOUT-017",
                    "path": "presentation.actorVisibility",
                    "message": "visibility 是对象时必须带 actors 键"
                               "（`actorVisibility` 是数组，每条 "
                               "{elementId, actors}）；要给行动者列表"}])
            actors = visibility.get("actors")
        if actors is not None and not isinstance(actors, (list, tuple)):
            return _fail(original, [{
                "code": "LAYOUT-017",
                "path": "presentation.actorVisibility",
                "message": "visibility 要给行动者列表（或含 actors 的对象）；"
                           "`actorVisibility` 是数组，不是字典"}])
        cleaned: list[str] = []
        trouble: list[dict] = []
        seen_actors: set[str] = set()
        for position, one in enumerate(list(actors or [])):
            if not isinstance(one, str) or not one.strip():
                trouble.append({
                    "code": "LAYOUT-018",
                    "path": f"presentation.actorVisibility.actors[{position}]",
                    "message": f"行动者标识必须是非空字符串，收到 {one!r}"})
                continue
            label = one.strip()
            if label in seen_actors:
                trouble.append({
                    "code": "LAYOUT-019",
                    "path": f"presentation.actorVisibility.actors[{position}]",
                    "message": f"行动者标识重复：{label}"})
                continue
            seen_actors.add(label)
            cleaned.append(label)
        if trouble:
            return _fail(original, trouble)

        current = presentation.get("actorVisibility")
        if current is not None and not isinstance(current, list):
            return _fail(original, [{
                "code": "LAYOUT-020",
                "path": "presentation.actorVisibility",
                "message": "已有 actorVisibility 不是数组；本片不改它的结构，"
                           "请作者先修正为数组"}])
        entries = [md._deep_copy(one) for one in current or []
                   if isinstance(one, dict)]
        targets = [position for position, one in enumerate(entries)
                   if one.get("elementId") == identifier]
        if len(targets) > 1:
            return _fail(original, [{
                "code": "LAYOUT-021",
                "path": "presentation.actorVisibility",
                "message": f"元素 {identifier} 的显示条件重复"
                           f"（下标 {'、'.join(str(one) for one in targets)}）；"
                           f"本片不自动去重，原值保留"}])
        if cleaned:
            entry = {"elementId": identifier, "actors": cleaned}
            if targets:
                entries[targets[0]] = entry
            else:
                entries.append(entry)
        elif targets:
            # 空列表 = 不再按行动者过滤 → 去掉该条（无条目即不过滤）
            entries.pop(targets[0])
        presentation["actorVisibility"] = entries

    validation = rd.validate_rules_project(package)
    if validation:
        return _fail(original, [{"code": "LAYOUT-900", "path": "document",
                                "message": "；".join(
                                    str(one) for one in validation[:3])}])
    return md.EditResult(package, [], {"changed": True,
                                       "elementId": identifier})
