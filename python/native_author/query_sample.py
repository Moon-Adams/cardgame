"""M023：条件样例与局内预览（作者侧的条件试算）。

机制来源（**照 C401 的真实调用写，不是自造**）：

- `reports/codex/TASK-00-15/20261209-round401/pipeline/qt-probe.py` 里
  `payload_for_preview(assembled, query_id)` 的做法是：取**选中查询**的 `expression`，
  把事件的 `condition` 换成 `{"graph": expression}`，并且**只保留那一张图**；
- 然后调 `RegionEventSessionManager.preview_condition({"package": ...,
  "eventId": ..., "values": {"obj": {"field": v}}})`；
- `preview_condition` 的契约（其 docstring）：只读、**不建会话、不产生对局**，
  成功返回 `stage="condition_preview"` 与 `outcome`；求值 `error` 也是一次完成的预览。

所以本模块只做三件事，且都在**实验副本**上：

1. 从**应用快照**里按 `query_id` 选图、按 `eventId` 选事件，拼出预览包；
2. 调生产预览入口，把结果**连同 `generation`** 一起交回；
3. `generation` 变了就把旧结果标**过期**；同一 `generation` 正在执行时**不再启动第二次**。

`sample` 里的值**只进实验副本**，永远不写回规则工程。
"""
from __future__ import annotations

import copy
import json
from typing import Any, Mapping

from . import material_document as md

__all__ = [
    "PREVIEW_STAGE",
    "SampleOutcome",
    "SampleRunner",
    "build_preview_package",
    "run_sample",
]

PREVIEW_STAGE = "condition_preview"


class SampleOutcome:
    """一次样例预览的结果。`stale` 由 runner 主代（generation）决定。"""

    __slots__ = ("generation", "ok", "stage", "outcome", "diagnostics",
                 "stale", "skipped", "request")

    def __init__(self, generation: int, ok: bool, stage: str | None = None,
                 outcome: Any = None, diagnostics: Any = None,
                 stale: bool = False, skipped: bool = False,
                 request: tuple | None = None) -> None:
        self.generation = generation
        self.ok = ok
        self.stage = stage
        self.outcome = outcome
        self.diagnostics = diagnostics
        self.stale = stale
        self.skipped = skipped
        # C405 `QA-M023-IDENTITY01`：请求身份（代次 + 图 + 事件 + 实验值完整内容）
        self.request = request

    def as_dict(self) -> dict:
        return {"generation": self.generation, "ok": self.ok,
                "stage": self.stage, "outcome": self.outcome,
                "diagnostics": self.diagnostics, "stale": self.stale,
                "skipped": self.skipped}

    @property
    def judged(self) -> dict:
        """**内层**判定结果（`outcome`）。

        C406：预览回执有两层——外层 `ok` 只表示"服务完成了这个请求"，
        内层 `outcome.ok` / `outcome.kind` 才是判定结果。留空实验值时
        外层成功、内层 `kind="error"`，字段诊断在内层 `diagnostics` 里。
        """
        return dict(self.outcome) if isinstance(self.outcome, dict) else {}

    @property
    def inner_ok(self) -> bool:
        """内层判定是否**成功**（缺省按外层）。"""
        body = self.judged
        if "ok" in body:
            return bool(body.get("ok"))
        return bool(self.ok)

    @property
    def inner_kind(self) -> str:
        return str(self.judged.get("kind") or "")

    @property
    def is_error(self) -> bool:
        """内层是否判成错误（`kind=error` 或内层 `ok=False`）。"""
        return self.inner_kind == "error" or not self.inner_ok

    @property
    def field_problems(self) -> list[dict]:
        """从**内层**诊断里取出可定位的字段问题（缺值等）。

        C406《「字段诊断在 outcome.diagnostics」》：外层诊断只说明服务层面的失败，
        真正的 `field not readable: left.cost` 在内层 `outcome.diagnostics` 里。
        """
        sources = [self.judged.get("diagnostics"), self.diagnostics]
        found: list[dict] = []
        for source in sources:
            for one in _as_list(source):
                text = str(one.get("message") if isinstance(one, dict) else one)
                field = _field_from_message(text)
                found.append({"field": field, "message": text})
            if found:
                break
        return found

    def __repr__(self) -> str:  # 便于测试失败时看清状态
        return (f"SampleOutcome(gen={self.generation}, ok={self.ok}, "
                f"stage={self.stage}, stale={self.stale}, "
                f"skipped={self.skipped})")


def _as_list(value: Any) -> list:
    """诊断可能是 list / 单个 dict / 字符串 / None，统一成 list。"""
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _field_from_message(text: str) -> str | None:
    """从求值诊断里认出**字段路径**，例如 `field not readable: left.cost`。"""
    marker = "field not readable:"
    if marker in text:
        candidate = text.split(marker, 1)[1].strip()
        candidate = candidate.split()[0] if candidate else ""
        return candidate or None
    return None


def _document(snapshot: Mapping[str, Any]) -> dict:
    """应用快照可能是原生工程（带 `document`），也可能已经是内层文档。"""
    if isinstance(snapshot.get("document"), dict):
        return snapshot["document"]
    if "schemaVersion" in snapshot:
        return dict(snapshot)
    raise ValueError("不是应用快照：既没有 document，也不是内层规则文档")


def _compilable(snapshot: Mapping[str, Any]) -> dict:
    """拿到**可编译**的文档。

    原生工程里的卡模板可能只存在于 `materialImports` 快照（样例就是这样），
    直接把内层文档交给编译器会报 `black` 悬空。所以原生工程要先按装配规则合并，
    这也是「应用快照」的真实含义：**作者看到的是装配后的那份**。
    """
    document = _document(snapshot)
    if isinstance(snapshot.get("document"), dict):
        from . import rules_assembly as ra
        assembled = ra.assemble_project(snapshot)
        if not assembled.ok or assembled.document is None:
            raise ValueError(
                "应用快照装配失败："
                + "；".join(str(one) for one in assembled.diagnostics[:3]))
        return assembled.document
    return copy.deepcopy(document)


def _find_query(document: Mapping[str, Any], query_id: str) -> dict:
    for one in document.get("queries") or []:
        if isinstance(one, dict) and one.get("id") == query_id:
            return one
    available = "、".join(
        str(one.get("id")) for one in document.get("queries") or []
        if isinstance(one, dict)) or "（无）"
    raise ValueError(f"应用快照里没有查询 {query_id}；可选：{available}")


def _find_event(document: Mapping[str, Any], event_id: str) -> dict:
    for one in document.get("events") or []:
        if isinstance(one, dict) and one.get("id") == event_id:
            return one
    available = "、".join(
        str(one.get("id")) for one in document.get("events") or []
        if isinstance(one, dict)) or "（无）"
    raise ValueError(f"应用快照里没有事件 {event_id}；可选：{available}")


def build_preview_package(snapshot: Mapping[str, Any], query_id: str,
                          event_id: str) -> dict:
    """拼出**预览用实验副本**：选中图接到该事件的 condition，只保留这一张图。

    返回的是**深拷贝**，调用方改它不会碰到应用快照。原生工程会先按装配规则合并，
    所以拿真实的 `playable-0.2.9.json` 也能直接预览。
    """
    document = copy.deepcopy(_compilable(snapshot))
    query = _find_query(document, query_id)
    expression = query.get("expression")
    if not isinstance(expression, dict):
        raise ValueError(f"查询 {query_id} 没有 expression")
    event = _find_event(document, event_id)
    # 与 C401 探针同一做法：只留选中图，事件条件指向它
    document["queries"] = [{"id": query_id, "expression": copy.deepcopy(expression)}]
    event["condition"] = {"graph": copy.deepcopy(expression)}
    return document


def run_sample(applied_snapshot: Mapping[str, Any], query_id: str,
               sample: Mapping[str, Any] | None = None,
               generation: int = 0, manager: Any = None) -> SampleOutcome:
    """跑一次条件预览。

    - `applied_snapshot`：**已采用**的规则工程（或其内层文档）；
    - `query_id` 选图、`eventId` 由 `sample["eventId"]` 给（缺省取第一个事件）；
    - `sample["values"]` 是逐对象的字段覆盖，形如 `{"left": {"cost": 5}}`；
    - `generation` 原样带回，供调用方判过期。
    """
    values = dict((sample or {}).get("values") or {})
    requested_event = (sample or {}).get("eventId")
    try:
        document = _compilable(applied_snapshot)
        event_id = requested_event
        if not event_id:
            # 只有**带 id** 的事件才能作为预览目标；没有 id 的事件不算可用
            events = [one for one in document.get("events") or []
                      if isinstance(one, dict)
                      and isinstance(one.get("id"), str) and one.get("id")]
            if not events:
                return SampleOutcome(generation, False,
                                     diagnostics=[{"code": "SAMPLE-000",
                                                   "path": "events",
                                                   "message": "工程没有可选定的事件（缺 id），无法预览"}])
            event_id = events[0].get("id")
        package = build_preview_package(applied_snapshot, query_id, str(event_id))
    except ValueError as error:
        return SampleOutcome(generation, False,
                             diagnostics=[{"code": "SAMPLE-001", "path": "queries",
                                           "message": str(error)}])

    if manager is None:
        from region_event_session import RegionEventSessionManager
        manager = RegionEventSessionManager()
    reply = manager.preview_condition(
        {"package": package, "eventId": str(event_id), "values": values})
    ok = bool(reply.get("ok"))
    return SampleOutcome(
        generation, ok, stage=reply.get("stage"), outcome=reply.get("outcome"),
        diagnostics=reply.get("diagnostics") if not ok else None)


def _request_key(generation: int, query_id: str, event_id: Any,
                 values: Mapping[str, Any]) -> tuple:
    """一次预览的**完整请求身份**（C405 `QA-M023-IDENTITY01`）。

    只看主代和"上一条 ok"是不够的：同一个窗口里把 `left.cost` 从 5 改成 7，
    代次未必变，但请求已经不同，必须重新求值。这里把
    **代次 + 图 + 事件 + 实验值完整内容**一起做身份。
    """
    return (generation, query_id, event_id,
            json.dumps(values, sort_keys=True, ensure_ascii=False,
                       default=str))


class SampleRunner:
    """带主代（`generation`）与并发门的一次性样例运行器。

    - `bump()`：作者改动 → 主代 +1，**旧结果立刻标记为过期**；
    - `run(...)`：只有**同一请求**（代次 + 图 + 事件 + 实验值）的有效结果才复用，
      其余每次用户确认预览都**重新求值**；执行中不重复启动（`skipped=True`）；
    - 回执返回时对照启动代与当前代：不一致就标 `stale=True`，
      且**不覆盖**当前有效结果（C405 `QA-M023-STALE01`）。
    """

    def __init__(self, manager: Any = None) -> None:
        self._manager = manager
        self._generation = 0
        self._last: SampleOutcome | None = None
        self._running = False

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def last(self) -> SampleOutcome | None:
        return self._last

    def bump(self) -> int:
        """作者改了工程/样例 → 主代前进，旧结果变过期。"""
        self._generation += 1
        if self._last is not None:
            self._last.stale = True
        return self._generation

    def run(self, applied_snapshot: Mapping[str, Any], query_id: str,
            sample: Mapping[str, Any] | None = None,
            retry: bool = False) -> SampleOutcome:
        if self._running:
            return SampleOutcome(self._generation, False, skipped=True,
                                 diagnostics=[{"code": "SAMPLE-002",
                                               "path": "sample",
                                               "message": "同一请求正在执行，不重复启动"}])
        values = dict((sample or {}).get("values") or {})
        event_id = (sample or {}).get("eventId")
        started = self._generation
        key = _request_key(started, query_id, event_id, values)
        # 只有**同一请求**且**内层判定成功**的结果才复用；内层 error（如缺值）
        # 一律重算——C406：相同缺值连续两次确认要**调用预览两次**。
        if (not retry and self._last is not None
                and not self._last.stale
                and self._last.ok
                and not self._last.is_error
                and self._last.request == key):
            return self._last
        self._running = True
        try:
            outcome = run_sample(applied_snapshot, query_id, sample,
                                 started, self._manager)
        finally:
            self._running = False
        outcome.request = key
        # C405 `QA-M023-STALE01`：完成时对照当前代，过期结果不覆盖有效结果
        if self._generation != started:
            outcome.stale = True
            return outcome
        self._last = outcome
        return outcome
