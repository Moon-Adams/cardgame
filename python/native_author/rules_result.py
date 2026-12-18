"""M028 比点结果展示（M028-MODEL-C434）。

只做模型：不弹窗、不改盘。界面待模型验收。

## 契约（`result-view-binding-v1.json`，`frozen-for-implementation`）

- `authorPath: resultViews[]`，`kind: "compareResult"`，**最多一项**
  （`maxMatchingEntries: 1`）；
- `sources`: `exit` / `sourceEventId` / `lifecycle` / `score`；
  `score` **必须带 `regionId`**，且是**已声明的计分区域**；
- `visibleTo`: `public` 或**一个已声明的玩家 ID**；
- `ordering`: `fields` 数组顺序；**零是值**（0 分要显示，不是缺省）；
- `recordSource`: 只从上次提交的 `match-end-binding-v1` 结果读分数，
  **不读实时余额**；
- 不发散：只读写 `kind=compareResult` 的单项，**其他项原样保留**。

## 三件事**分开**（C434 第 2 点）

1. **轮内比较**：`sources` 里的 `exit`/`sourceEventId`/`lifecycle`/`score` 与顺序；
2. **终局判定**：`end_condition` —— 本模块**不改**既有终止逻辑，只做只读投影；
3. **展示配置**：`visibleTo` 与 `fields` 顺序。

`declaredPlayerIds` / `declaredScoringRegions` 只**引用工程已声明**的玩家与计分区域，
不在本模块里新造。

## 操作名与参数

```python
edit_result(project, operation="apply",
            display={"fields": [{"source": "exit", "visibleTo": "public"},
                                {"source": "score", "regionId": "tableA",
                                 "visibleTo": "p1"}]})

edit_result(project, operation="remove")          # 清除展示配置
edit_result(project, operation="project", display={...})   # 只读投影，不改工程
```
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

__all__ = [
    "RESULT_KIND",
    "RESULT_OPERATIONS",
    "RESULT_SOURCES",
    "declared_player_ids",
    "declared_scoring_regions",
    "edit_result",
    "project_result_view",
    "read_result_view",
]

#: 契约里唯一的 `kind`。
RESULT_KIND = "compareResult"
#: 契约里唯一允许的四类来源。
RESULT_SOURCES = ("exit", "sourceEventId", "lifecycle", "score")
#: 公开可见的标记。
PUBLIC = "public"
#: 操作名。
RESULT_OPERATIONS = ("apply", "remove", "project")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document") if isinstance(project, Mapping) else None
    return document if isinstance(document, dict) else {}


def _problem(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def _fail(project: Mapping[str, Any], problems: list[dict]) -> md.EditResult:
    return md.EditResult(md._deep_copy(dict(project)), problems)


def declared_player_ids(project: Mapping[str, Any]) -> list[str]:
    """工程里**已声明**的玩家 ID（`initialSetup.players` 与 `definitions[kind=player]`）。"""
    document = _document(project)
    found: list[str] = []

    def push(value: Any) -> None:
        if isinstance(value, str) and value and value not in found:
            found.append(value)

    setup = document.get("initialSetup") or {}
    for one in setup.get("players") or []:
        push(one)
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("kind") == "player":
            push(one.get("id"))
    return found


def declared_scoring_regions(project: Mapping[str, Any]) -> list[str]:
    """工程里**已声明**的计分区域 ID（按出现顺序去重）。

    C438 `QA-M028-SOURCE01`：真相在 `document.invocations` 里——凡是
    `methodBinding.methodId == "Z.ADJUST"` 且 `parameters`（单对象或列表）中
    **有 `key` 为 `"score"` 的项**，就取它的 `receiverBinding.instanceId`。
    与网页 `declaredScoringRegions` 及 `tools/region_event_session.py::_score_regions`
    同一口径（都只读方法绑定，不猜"余额里有什么"）。

    v1 查的是 `definitions[kind=region].body.scoring`——那个字段在这些工程里根本
    不存在，于是永远返回空列表，`tableA`/`tableB` 被判成"未声明的计分区域"。
    **不使用 `gold` 或虚构字段**；`scoringRegions`/`definitions` 只作为兜底来源保留。
    """
    document = _document(project)
    found: list[str] = []

    def push(value: Any) -> None:
        if isinstance(value, str) and value and value not in found:
            found.append(value)

    # ① 主线：扫调用绑定（**唯一来源**）
    for one in document.get("invocations") or []:
        if not isinstance(one, Mapping):
            continue
        method = one.get("methodBinding")
        if not isinstance(method, Mapping):
            continue
        if str(method.get("methodId") or "") != "Z.ADJUST":
            continue
        if not _has_score_key(one.get("parameters")):
            continue
        receiver = one.get("receiverBinding")
        if isinstance(receiver, Mapping):
            push(receiver.get("instanceId"))
    # C441：**只**返回真实调用的扫描结果，零项就返回空。
    # v1 还留了 `scoringRegions` 兜底，会把工程里一条并不存在的区域名
    # （如 `phantom`）当成已声明来源，从而放过一次非法配置。
    return found


def _has_score_key(parameters: Any) -> bool:
    """`parameters` 是否是「单对象或列表中有 `key == "score"` 的项」。"""
    if isinstance(parameters, Mapping):
        entries = [parameters]
    elif isinstance(parameters, (list, tuple)):
        entries = parameters
    else:
        return False
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("key") or "") == "score":
            return True
    return False


def _compare_views(document: Mapping[str, Any]) -> list[dict]:
    """挑出 `kind=compareResult` 的项（**不改其他项**）。"""
    views = document.get("resultViews")
    if not isinstance(views, list):
        return []
    return [one for one in views
            if isinstance(one, Mapping) and one.get("kind") == RESULT_KIND]


def read_result_view(project: Mapping[str, Any]) -> dict:
    """读当前展示配置（只读）。

    `conflict` 在工程里有**多于一个** `compareResult` 时给出原因——
    契约是 `maxMatchingEntries: 1`，这时读第一个但要**如实说清**。
    """
    document = _document(project)
    matched = _compare_views(document)
    conflict = None
    if len(matched) > 1:
        conflict = (f"工程里有 {len(matched)} 个 {RESULT_KIND}；"
                    f"契约要求最多 1 个，这里只读第一个")
    first = matched[0] if matched else {}
    fields = []
    for one in first.get("fields") or []:
        if isinstance(one, Mapping):
            fields.append({
                "source": one.get("source"),
                "regionId": one.get("regionId"),
                "visibleTo": one.get("visibleTo"),
            })
    return {
        "configured": bool(matched),
        "kind": RESULT_KIND,
        "fields": fields,
        "conflict": conflict,
    }


def edit_result(project: Mapping[str, Any], operation: str,
                end_condition: Any = None, scoring: Any = None,
                display: Any = None, visible_to: Any = None, *,
                result: Any = None) -> md.EditResult:
    """应用 / 清除 / 投影展示配置。

    - `apply`：把 `display["fields"]` 写进 `resultViews`（只动 `compareResult` 项）；
    - `remove`：**删掉** `compareResult` 项，其他项原样保留；
    - `project`：**只读投影**，不改工程（返回原样候选 + 投影明细）。
      C438 `QA-M028-PROJECTION01`：接收与 `project_result_view` **相同的身份**
      （`visible_to`）与**最后已提交终局结果**（`result`），共用同一投影。
    `end_condition` / `scoring` 本片**不写**——既有终止与计分逻辑保持不动。
    """
    if not isinstance(project, Mapping):
        return md.EditResult(None, [_problem("$", "$", "工程必须是对象")])
    if operation not in RESULT_OPERATIONS:
        return _fail(project, [_problem(
            "RES-001", "operation",
            f"未知操作 {operation!r}；只接受 {'/'.join(RESULT_OPERATIONS)}")])

    if operation == "project":
        view = read_result_view(project)
        projected = project_result_view(project, visible_to, result=result)
        return md.EditResult(md._deep_copy(dict(project)),
                             [{"code": "RES-900", "path": "resultViews",
                               "message": view["conflict"]}]
                             if view["conflict"] else [],
                             {"projection": projected, "changed": False})

    if operation == "remove":
        package = md._deep_copy(dict(project))
        document = _document(package)
        views = document.get("resultViews")
        if not isinstance(views, list):
            return md.EditResult(package, [], {"changed": False})
        kept = [one for one in views
                if not (isinstance(one, Mapping)
                        and one.get("kind") == RESULT_KIND)]
        if len(kept) == len(views):
            return md.EditResult(package, [], {"changed": False})
        document["resultViews"] = kept
        return md.EditResult(package, [], {"changed": True,
                                           "removed": len(views) - len(kept)})

    return _apply(project, display)


def _apply(project: Mapping[str, Any], display: Any) -> md.EditResult:
    """写入展示配置：**只引用**已声明的玩家与计分区域。"""
    if not isinstance(display, Mapping):
        return _fail(project, [_problem(
            "RES-002", "resultViews",
            "apply 要给 {fields: [...]}")])
    raw_fields = display.get("fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        return _fail(project, [_problem(
            "RES-003", "resultViews.fields",
            "fields 要给非空数组（顺序即显示顺序）")])

    document = _document(project)
    players = declared_player_ids(project)
    regions = declared_scoring_regions(project)
    if len(_compare_views(document)) > 1:
        return _fail(project, [_problem(
            "RES-004", "resultViews",
            f"工程里已经有多个 {RESULT_KIND}；契约要求最多 1 个，"
            f"请先清理再配置")])

    fields: list[dict] = []
    for position, one in enumerate(raw_fields):
        path = f"resultViews.fields[{position}]"
        if not isinstance(one, Mapping):
            return _fail(project, [_problem(
                "RES-005", path, "每一项都要是对象 {source, visibleTo}")])
        source = one.get("source")
        if source not in RESULT_SOURCES:
            return _fail(project, [_problem(
                "RES-006", f"{path}.source",
                f"source 只接受 {'/'.join(RESULT_SOURCES)}，收到 {source!r}")])
        visible_to = one.get("visibleTo")
        if not isinstance(visible_to, str) or not visible_to:
            return _fail(project, [_problem(
                "RES-007", f"{path}.visibleTo",
                "visibleTo 要给 'public' 或一个已声明的玩家 ID")])
        if visible_to != PUBLIC and visible_to not in players:
            return _fail(project, [_problem(
                "RES-008", f"{path}.visibleTo",
                f"visibleTo={visible_to!r} 不是已声明的玩家"
                f"（已声明：{'、'.join(players) or '（无）'}）")])
        entry: dict = {"source": source, "visibleTo": visible_to}
        region_id = one.get("regionId")
        if source == "score":
            if not isinstance(region_id, str) or not region_id:
                return _fail(project, [_problem(
                    "RES-009", f"{path}.regionId",
                    "source=score 必须给 regionId")])
            if region_id not in regions:
                return _fail(project, [_problem(
                    "RES-010", f"{path}.regionId",
                    f"regionId={region_id!r} 不是已声明的计分区域"
                    f"（已声明：{'、'.join(regions) or '（无）'}）")])
            entry["regionId"] = region_id
        elif region_id is not None:
            return _fail(project, [_problem(
                "RES-011", f"{path}.regionId",
                f"只有 source=score 才带 regionId，{source!r} 不该有")])
        fields.append(entry)

    package = md._deep_copy(dict(project))
    target = _document(package)
    views = target.get("resultViews")
    if not isinstance(views, list):
        views = []
    matched = [position for position, one in enumerate(views)
               if isinstance(one, Mapping) and one.get("kind") == RESULT_KIND]
    entry_view = {"kind": RESULT_KIND, "fields": fields}
    if matched:
        views[matched[0]] = entry_view
    else:
        views.append(entry_view)
    target["resultViews"] = views
    return md.EditResult(package, [], {"changed": True,
                                       "fields": len(fields)})


def _identity_kind(visible_to: Any) -> tuple[str, str | None]:
    """把 `visible_to` 归一成 `(种类, 玩家 ID)`。

    C441：身份改用**显式种类**——`{"kind": "author"}`、
    `{"kind": "player", "playerId": "…"}`；`None` 是公共视角；
    旧式的**普通玩家字符串**按玩家处理。

    **不通过**去空格、翻译或忽略大小写把玩家提升为作者——作者身份只能显式声明，
    否则一个名叫 "Author" 的玩家就会看到别人的分数。之前那句
    `identity.strip().lower() in ("author", "作者")` 正是这种提权，已删除。
    """
    if isinstance(visible_to, Mapping):
        kind = str(visible_to.get("kind") or "")
        if kind == "author":
            return ("author", None)
        if kind == "player":
            player = visible_to.get("playerId")
            return ("player", str(player) if player else None)
        return ("other", None)
    if visible_to is None:
        return ("public", None)
    if isinstance(visible_to, str):
        return ("player", visible_to)
    return ("other", None)


def project_result_view(project: Mapping[str, Any],
                        visible_to: Any = None, *,
                        result: Any = None) -> dict:
    """按可见性**投影**结果视图。

    C438 `QA-M028-PROJECTION01` / C441 `QA-M028-C438-v2`：

    - 与 `edit_result(project, …)` 的 `project` 操作**共用同一投影**；
    - `visible_to=None` → 只看公共；`{"kind":"author"}` → 全部，**外加仅作者可见的
      `sourceEventId` 行**；`{"kind":"player","playerId":…}`（或旧式玩家字符串）
      → 公共 + 本人；
    - `result` 为 `None`（未结算/等待）：`rows` 为空；
    - 已结算：按字段顺序读 `exit`、`lifecycle`、`sourceEventId`、`scores[regionId]`，
      **保留 0**；`sourceEventId` **已有来源行就不重复加**。
    """
    view = read_result_view(project)
    fields = view["fields"]
    kind, player = _identity_kind(visible_to)
    if kind == "author":
        visible = list(fields)
    elif kind == "public":
        visible = [one for one in fields if one.get("visibleTo") == PUBLIC]
    elif kind == "player":
        visible = [one for one in fields
                   if one.get("visibleTo") == PUBLIC
                   or one.get("visibleTo") == player]
    else:
        visible = [one for one in fields if one.get("visibleTo") == PUBLIC]

    settled = isinstance(result, Mapping)
    if not settled:
        # 未结算（等待）：**没有任何行**——不能拿配置行冒充结果
        return {"kind": view.get("kind") or RESULT_KIND,
                "settled": False, "rows": []}

    rows: list[dict] = []
    for field in visible:
        rows.append({"source": field.get("source"),
                     "regionId": field.get("regionId"),
                     "visibleTo": field.get("visibleTo"),
                     "value": _field_value(field, result)})

    # 仅作者可见的 `sourceEventId`：**已有来源行就不重复**
    if kind == "author" and not any(
            one.get("source") == "sourceEventId" for one in rows):
        if "sourceEventId" in result:
            rows.append({"source": "sourceEventId",
                         "regionId": None,
                         "visibleTo": "author",
                         "value": result.get("sourceEventId")})
    return {"kind": view.get("kind") or RESULT_KIND,
            "settled": True,
            "rows": rows}


def _field_value(field: Mapping[str, Any], result: Mapping[str, Any]) -> Any:
    """按 `source` 从终局结果里取一个值；`score` 走 `scores[regionId]`。

    **显式用 `in` 判断**，不用 `or`——否则 0 会被当成空值吞掉。
    """
    source = str(field.get("source") or "")
    if source == "score":
        scores = result.get("scores")
        region = field.get("regionId")
        if isinstance(scores, Mapping) and region in scores:
            return scores[region]
        return None
    if source in ("exit", "lifecycle", "sourceEventId"):
        return result.get(source)
    return None
