"""M033 作者编译与开局（M033-DEBUG-C464）。

细则：「规则窗从作者选择的游戏包、配置代次和初始化选项调用拟建
`debug_adapter.compile_and_start(game_package, generation, setup)`。读取**已校验**的
导出包，并复用 `compile_run_driver` 的 `build_package`、`describe_compiled`、
`serialize_diagnostic`。用 `RegionEventSessionManager.open` 的 `package`、`setup`、
`entries` 建立**真实会话**；调试区显示当前配置、最近成功编译与运行身份。
坏字段返回**作者来源路径**，保留上一成功身份。」

设计要点：

- **不模拟编译**：一律走 `rules_v1.compiler.compile_package` 这个产品入口，
  与 `tools/compile_run_driver.py` 同一套 `build_package`/`describe_compiled`；
- **会话是真的**：`RegionEventSessionManager.open` 建会话，`open` 本身不执行事件；
- **坏字段定位**：诊断经 `serialize_diagnostic` 保留 `source`/`fieldPath`/`nodePath`，
  再把 `fieldPath` 抬成**作者能找的路径**；**不去解析 message 猜位置**；
- **保留上一成功身份**：失败时 `last_success` 一律不动。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

# `compile_run_driver` 与 `region_event_session` 都在 `tools/` 下，
# 而 `rules_v1` 在 `python/` 下；两个目录都必须在 path 上。
ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(ROOT / "python"), str(ROOT / "tools")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

__all__ = [
    "DebugResult",
    "compile_and_start",
    "describe_generation",
    "diagnostics_of",
]


class DebugResult:
    """一次「编译并开局」的结果。

    - `ok`：编译与建会话都成功；
    - `compiled`：`describe_compiled` 的摘要（页面展示流程与出口用）；
    - `session`：`RegionEventSessionManager.open` 回的那份（`ok` 时有）；
    - `diagnostics`：`serialize_diagnostic` 后的列表，**保留来源路径**；
    - `generation`：本次配置代次（作者选中哪一代导出包）；
    - `identity`：本局的运行身份（`flowId` 与已声明身份），失败为 `None`。
    """

    def __init__(self, ok: bool, *, compiled: dict | None = None,
                 session: dict | None = None,
                 diagnostics: list[dict] | None = None,
                 generation: str | None = None,
                 identity: dict | None = None,
                 stage: str = "") -> None:
        self.ok = ok
        self.compiled = compiled
        self.session = session
        self.diagnostics = list(diagnostics or [])
        self.generation = generation
        self.identity = identity
        self.stage = stage

    def first_source(self) -> str | None:
        """第一条诊断的**作者可读路径**（坏字段定位用）。

        `serialize_diagnostic` 把定位放在嵌套的 `source` 里
        （`definitionId` / `fieldPath` / `nodePath`），顶层也可能直接给。
        这里按「顶层 → 嵌套」顺序取第一个有值的，拼成作者能找的路径。
        """
        for one in self.diagnostics:
            direct = one.get("fieldPath") or one.get("nodePath")
            if direct:
                return str(direct)
            source = one.get("source")
            if isinstance(source, Mapping):
                field = source.get("fieldPath") or source.get("nodePath")
                owner = source.get("definitionId")
                if field and owner:
                    return f"{field}（{owner}）"
                if field:
                    return str(field)
                if owner:
                    return str(owner)
            elif source:
                return str(source)
        return None

    def __repr__(self) -> str:            # pragma: no cover - 调试用
        return (f"DebugResult(ok={self.ok}, stage={self.stage!r}, "
                f"diagnostics={len(self.diagnostics)})")


def _package_payload(game_package: Mapping[str, Any]) -> dict | None:
    """从**已校验的游戏包**里取作者包载荷。

    导出包有两种合法形状（与 `game_export.container_text` 一致）：

    - `cardgame-project` 容器：`{"format", "formatVersion", "document", "files"}`
      → 取 `document`；
    - 无素材时导出的**原作者 JSON** → 本身就是载荷。
    """
    if not isinstance(game_package, Mapping):
        return None
    document = game_package.get("document")
    if isinstance(document, Mapping):
        return dict(document)
    if game_package.get("format") == "cardgame-project":
        return None                  # 声明是容器却没有 document：坏包
    return dict(game_package)


def _identity_of(payload: Mapping[str, Any],
                 compiled: Any = None,
                 flow_id: str | None = None) -> dict:
    """本局的运行身份：`flowId` 与已声明身份。

    C469：`flowId` 不能再一律取**第一个**流程——作者可能选了别的流程开局，
    页面要显示**选定且实际运行**的那个。`flow_id` 缺省时才回退到第一个。
    """
    flows: list[str] = []
    for one in payload.get("flows") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            flows.append(one["id"])
    index = getattr(compiled, "flowIndex", None) or {}
    chosen = flow_id if flow_id in flows else None
    if chosen is None and flow_id is None:
        chosen = flows[0] if flows else (next(iter(index), None))
    return {"flowId": chosen,
            "flows": flows,
            "states": (index.get(chosen) if chosen and index else None)}


def diagnostics_of(diagnostics: Any) -> list[dict]:
    """把编译诊断序列化成页面形状（保留 `source`/`fieldPath`/`nodePath`）。"""
    from compile_run_driver import serialize_diagnostic

    found: list[dict] = []
    for one in diagnostics or []:
        try:
            found.append(serialize_diagnostic(one))
        except (AttributeError, TypeError) as error:
            # 诊断本身形状不认识 → 说清是哪一条，别静默丢
            found.append({"severity": "error", "code": "DEBUG-ADAPTER-001",
                          "message": f"诊断序列化失败（{type(error).__name__}）：{one}"})
    return found


def describe_generation(generation: str | None) -> dict:
    """配置代次的展示形状（页面顶部显示"当前配置"用）。"""
    return {"generation": generation,
            "label": (f"代次 {generation}" if generation else "（未指定代次）")}


def compile_and_start(game_package: Mapping[str, Any],
                      generation: str | None = None,
                      setup: Mapping[str, Any] | None = None,
                      *, entries: list | None = None,
                      flow_id: str | None = None,
                      plan_source: str | None = None,
                      method_catalog: Mapping[str, Any] | None = None,
                      capability_profile: Mapping[str, Any] | None = None,
                      manager=None, resume_path=None) -> DebugResult:
    """编译作者游戏包并**真实开局**。

    步骤与 `tools/compile_run_driver.py` 一致，只是多建一个运行会话：

    1. `build_package(payload)` —— 作者包载荷 → `AuthorPackage`；
    2. `compile_package(...)` —— 走产品编译器，不模拟；
    3. 有诊断 → `serialize_diagnostic` 保留来源，**不开局**；
    4. `RegionEventSessionManager.open({"package", "setup", "entries"})`
       —— 建真实会话（`open` 本身不执行事件）。
    """
    from compile_run_driver import build_package, describe_compiled
    from region_event_session import RegionEventSessionManager
    from rules_v1.compiler import compile_package

    payload = _package_payload(game_package)
    if payload is None:
        return DebugResult(
            False, stage="package", generation=generation,
            diagnostics=[{
                "severity": "error", "code": "DEBUG-ADAPTER-002",
                "message": "游戏包里没有可用的 document（可能是声明为容器但缺 document）",
                "source": "$.document", "fieldPath": "$.document"}])
    try:
        package = build_package(payload)
    except TypeError as error:
        return DebugResult(
            False, stage="package", generation=generation,
            diagnostics=[{
                "severity": "error", "code": "DEBUG-ADAPTER-003",
                "message": f"作者包字段不认识：{error}",
                "source": "$", "fieldPath": "$"}])

    try:
        compiled, problems = compile_package(
            package, dict(method_catalog or {}),
            dict(capability_profile or {}))
    except Exception as error:                # noqa: BLE001 - 编译期任何异常都要报
        return DebugResult(
            False, stage="compile", generation=generation,
            diagnostics=[{
                "severity": "error", "code": "DEBUG-ADAPTER-004",
                "message": f"编译抛错（{type(error).__name__}）：{error}",
                "source": "$", "fieldPath": "$"}])

    if problems or compiled is None:
        return DebugResult(False, stage="compile", generation=generation,
                           diagnostics=diagnostics_of(problems))

    identity = _identity_of(payload, compiled, flow_id)
    summary = describe_compiled(compiled)

    # 建真实会话：`entries` 缺省时按事件声明补**完整**形状。
    # `open` 要求每项带 `paymentInvocationIds` 与 `resultInvocationIds`
    # （两个键都必须有，缺一个就 `entries[i].… is required`），
    # 所以从事件的 `segments` 原样取，不自造空键以外的形状。
    #
    # C469：作者模式下 `entries` 允许**只有 `eventId`**——段由包里保存的
    # `segments` 决定，这里按包内容补齐，不去要求作者填调用列表。
    if entries is not None and plan_source == "author":
        # C469：`planSource='author'` 时 `open` **禁止** entries 带调用列表
        # （段一律按包里保存的 `segments` 执行），所以这里只保留 `eventId`。
        entries = [{"eventId": str(one["eventId"])}
                   for one in entries
                   if isinstance(one, Mapping) and one.get("eventId")]
    # C470：**experiment** 模式把显式 entries **原样**交给 manager——
    # 缺 `paymentInvocationIds` 的坏形状要照旧被拒，不能在这里被补成合法双段。
    if entries is None:
        entries = []
        for one in payload.get("events") or []:
            if not isinstance(one, Mapping) or not one.get("id"):
                continue
            segments = one.get("segments") or {}
            entries.append({
                "eventId": one["id"],
                "paymentInvocationIds": list(
                    segments.get("paymentInvocationIds") or []),
                "resultInvocationIds": list(
                    segments.get("resultInvocationIds") or []),
            })
    session_payload: dict = {
        "package": payload,
        "setup": dict(setup or {}),
        "entries": list(entries),
    }
    # C469：作者模式显式传 `planSource=author`（段按包里保存的 `segments` 执行）；
    # 不传则保持 `open` 的既有缺省 `experiment` 语义。
    if plan_source is not None:
        session_payload["planSource"] = plan_source
    # C470：**实际选中的 flowId 必须真的进请求**——否则窗口显示第二个流程、
    # 会话里却仍按第一个/缺省流程跑。
    if flow_id:
        session_payload["flowId"] = str(flow_id)
    runner = manager if manager is not None else RegionEventSessionManager()
    opened = (runner.open(session_payload, resume_path=resume_path) if resume_path is not None
              else runner.open(session_payload))
    if not isinstance(opened, Mapping) or not opened.get("ok"):
        session_problems = diagnostics_of(
            (opened or {}).get("diagnostics") if isinstance(opened, Mapping)
            else None)
        if not session_problems:
            session_problems = [{
                "severity": "error", "code": "DEBUG-ADAPTER-005",
                "message": "开局被拒：" + str(
                    (opened or {}).get("error") if isinstance(opened, Mapping)
                    else opened),
                "source": "$.setup", "fieldPath": "$.setup"}]
        return DebugResult(False, stage="open", generation=generation,
                           compiled=summary, diagnostics=session_problems,
                           identity=identity)

    return DebugResult(True, stage="open", generation=generation,
                       compiled=summary, session=dict(opened),
                       identity=identity)


def keep_last_success(previous: DebugResult | None,
                      attempt: DebugResult) -> DebugResult:
    """失败时**保留上一成功身份**：成功用新的，失败把旧的带出来。

    页面照这个口径显示"最近成功编译与运行身份"——失败不清空上一次的成功。
    """
    if attempt.ok:
        return attempt
    if previous is not None and previous.ok:
        # C469: 代次保留**本次**的（失败后页面要显示本次选的包），
        # 身份在本次为空时才沿用上一次；上次成功身份另挂 last_success 并列展示。
        attempt.compiled = attempt.compiled or previous.compiled
        if not attempt.identity:
            attempt.identity = previous.identity
        attempt.last_success = previous          # type: ignore[attr-defined]
    return attempt
