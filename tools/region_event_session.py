"""R173 后置 71：本地显式事件实验会话（工具协议，非作者包版本）。

PLAN 71 的目标：
> 目标是**同一对局跨命令保留支付/流程/队列状态**，供 72 真实页面消费。
> 既有 `compile_bridge` 按次 spawn，只适合原一次性试玩；**新入口使用一份长驻 worker**，
> **旧 `compile` 接口保持**。

PLAN 71 的边界（逐条）：
> 本片由 DS 单写 `tools/region_event_session.py`、`tools/region_event_worker.py`（均拟建）、
> `tests/rules_v1/runtime/test_region_event_session.py`（拟建）、必要 docs06/quickstart。
> **只读** `tools/compile_run_driver.py` 的 `build_package`/`apply_setup`/`region_summary`/
> `serialize_diagnostic`、`compile_package`、`load_method_catalog`、修后 69/70 和 `MatchRuntime`。
> **新 tools 模块以既有 tools 在 `sys.path` 中的本地入口加载，不让 `rules_v1` 反向导入 `tools`。**
"""
from __future__ import annotations

import copy
import json
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from rules_v1.compiler import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import (load_method_catalog,
                                  schema_dir_for_version)

def _method_catalog(version: object = "") -> dict:
    """按**包版本**取方法目录（**R272-2**）。

    版本经 `loader.schema_dir_for_version` 在**已支持表**里查，
    不是把调用方给的字符串当路径；空/未知一律回落到默认钉定目录
    （旧的调用行为不变）。

    实验区编译必须与页面编译用**同一份目录** —— 否则页面说"编译通过"、
    这里却说"缺少参数 updates"。
    """
    return load_method_catalog(schema_dir_for_version(version))

from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.input_request import InputRequest
from rules_v1.runtime.region_event_debug import (
    RegionEventDebugPort, RegionEventItem)
from rules_v1.model import expression as expression_model
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits
from rules_v1.runtime.region_event_plan import build_region_event_plan
from rules_v1.runtime.region_segment_execution import (
    RegionFlowControl, execute_region_segments)
from rules_v1.runtime.region_occurrence import record_to_json
from rules_v1.runtime.region_occurrence_match import (
    match_region_records,
    report_to_json,
)
# R202 / PLAN 84：同检查点批次条件结果（纯模型 + 既有求值器）
from rules_v1.runtime.region_condition_batch import (
    batch_to_json,
    evaluate_region_match_batch,
)
from rules_v1.runtime.event_condition import runtime_condition_values
import local_player as _local_play
# R206 / PLAN 85：检查点资格冻结（protocol `region-checkpoint/1`）
from rules_v1.runtime.region_checkpoint import (
    CHECKPOINT_PROTOCOL_VERSION,
    NO_NEW_MATCHES,
    REJECTED,
    RegionCheckpoint,
    checkpoint_to_json,
    prepare_region_checkpoint,
)


def _checkpoint_fail(stage: str, message: str,
                     diagnostics: list[dict[str, Any]] | None = None
                     ) -> dict[str, Any]:
    """检查点接口的具名拒绝（**错误不改写成 hold**）。"""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "ok": False,
        "stage": "session_region_checkpoint",
        "status": "rejected",
        "checkpoint": None,
        # 具名原因放 error.stage，与既有预览入口一致
        "error": {"stage": stage, "message": message},
        "diagnostics": list(diagnostics or []),
    }



def _arbitration_expired(session: _Session,
                         checkpoint: Any) -> tuple[str, str] | None:
    """首次安装**前**的过期核对；返回 `(stage, message)` 或 `None`。

    C277 的判据：核**活动端口、session/match/digest、revision 与源实例**；
    过期就不扣额、不消耗随机、不追加。
    """
    port = getattr(session, "port", None)
    if port is None:
        return ("port", "会话没有活动端口")
    if getattr(port, "runtime", None) is not session.runtime:
        return ("port", "活动端口不属于当前 runtime")
    if getattr(checkpoint, "match_id", "") != session.match_id:
        return ("match", "检查点属于另一局")
    if getattr(checkpoint, "author_digest", "") != session.author_digest:
        return ("digest", "检查点属于另一份作者修订")
    if getattr(checkpoint, "session_id", "") != session.session_id:
        return ("session", "检查点属于另一会话")
    if checkpoint.round_instances and dict(checkpoint.round_instances) != _round_instances(session.runtime):
        return ("round", "冻结时的输入轮已结束，请重新检查当前轮")
    # **revision**：冻结后运行时又推进过 → 这个冻结点已过期
    if int(getattr(checkpoint, "revision", 0) or 0) != int(
            getattr(session.runtime, "revision", 0) or 0):
        return ("revision",
                f"检查点冻结在 revision {getattr(checkpoint, 'revision', 0)}，"
                f"当前已是 {getattr(session.runtime, 'revision', 0)}，"
                f"该冻结点已过期")
    return None

def _arbitration_fail(stage: str, message: str,
                      diagnostics: list[dict[str, Any]] | None = None
                      ) -> dict[str, Any]:
    """裁决接口的具名拒绝（**与检查点分开**：stage 不同、字段不同）。"""
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "ok": False,
        "stage": "session_region_arbitration",
        "status": "rejected",
        "arbitration": None,
        "queued": [],
        "error": {"stage": stage, "message": message},
        "diagnostics": list(diagnostics or []),
    }

# 只读复用 driver 的既有入口（不修改它）
from compile_run_driver import (apply_setup, build_package, region_summary,
                                serialize_diagnostic)
from rules_v1.runtime.saved_region_event_plan import (
    SUPPORTED_SEGMENTS_SCHEMA_VERSIONS,
    build_saved_region_event_plan,
)
from rules_v1.runtime import quota_resolution, region_commit
from rules_v1.runtime import region_event_install
from rules_v1.runtime import region_scheduler
from rules_v1.runtime.region_event_debug import RegionEventItem
from rules_v1.runtime.event_condition import (
    preview_event_condition,
    preview_runtime_event_condition,
)

__all__ = ["RegionEventSessionManager"]

#: 本工具协议版本（**不是**作者包 schema 版本）。
PROTOCOL_VERSION = 1

#: 支持的会话操作。
OPERATIONS = ("step", "run", "retryStart", "breakpoints", "status", "close",
              # **89**：选牌轮的三个桥接操作（判定全在 MatchRuntime 上）。
              "cardChoices", "submitCardChoice", "chooseAndCompare", "retryPenaltyInput")



# ---- 86：裁决用的三个小助手 ------------------------------------------


def _round_instances(runtime: Any) -> dict[tuple[str, str], str]:
    """输入声明只在对应流程的本次状态、实际绑定轮内有效。"""
    binding = getattr(runtime, "input_binding", None) or {}
    flow = binding.get("flowId")
    state = binding.get("stateId")
    live = getattr(getattr(runtime, "input_round", None), "round_id", None)
    if (not live or not flow or not state or live != binding.get("roundId")
            or runtime.flow_instance(flow) != binding.get("instanceId")
            or runtime.flow_states.get(flow) != state):
        return {}
    row = runtime._input_declaration(flow, state) or {}
    key = row.get("id")
    return {(flow, key): live} if isinstance(key, str) and key else {}



class _RandBelow:
    """把 Python `Random` 适配成裁决算法要的 `randbelow(n)`。

    只做一层转发：`randbelow(n) -> randrange(n)`，**不改变**随机序列语义
    （同一状态、同一调用序 → 同一结果）。
    """

    __slots__ = ("_random",)

    def __init__(self, source):
        self._random = source

    def randbelow(self, n):
        if not isinstance(n, int) or n <= 0:
            raise ValueError("randbelow needs a positive int")
        return self._random.randrange(n)

    def getstate(self):
        return self._random.getstate()

    def setstate(self, state):
        self._random.setstate(state)


def _draw_source(session: _Session) -> Any:
    """裁决用的**随机源副本**（C277：抽签预演复用 `runtime.rng` 的副本）。

    **不再有恒回 0 的后备**——那会让"抽签"看着成功、实际没抽。
    运行时没有可用的随机源就抛，由调用方给定位拒绝（不静默降级）。
    """
    import random as _random

    source = getattr(session, "draw_source", None)
    if source is not None:
        return source
    rng = getattr(session.runtime, "rng", None)
    if rng is None:
        raise RuntimeError("运行时没有随机源（rng），无法做抽签预演")
    # **副本**：预演不推进原 rng；安装时才真正提交。
    state = rng.getstate() if hasattr(rng, "getstate") else None
    if state is None:
        raise RuntimeError("随机源不支持复制（缺 getstate）")
    clone = _random.Random()
    clone.setstate(state)
    # **C279**：纯裁决要 `randbelow`（不是 Python `Random` 的
    # `randrange`），只给 `Random` 会报"Random 没有 randbelow"。
    return _RandBelow(clone)


def _commit_draw_state(session: _Session, draw_source: Any) -> None:
    """把抽签副本的**最终状态**提交回本局随机源（C280 第 3 项）。

    只在**安装成功之后**调用：过期、不可编码、被拒都**不动**随机源。
    没有争用时副本状态与原件相同，提交是幂等的（不会"白抽"）。
    """
    rng = getattr(session.runtime, "rng", None)
    if rng is None or draw_source is None:
        return
    state = getattr(draw_source, "getstate", None)
    if not callable(state) or not hasattr(rng, "setstate"):
        return
    rng.setstate(state())


def _arbitrated_item_id(checkpoint: Any, candidate: Any) -> str:
    """获选项的**稳定事项 ID**。

    同一冻结点 + 同一候选 → 同一 ID，因此重试**不会**入队第二份；
    不同冻结点 -> 不同 ID（同一事件在两个冻结点各触发一次是两件事）。
    """
    return f"ev-{getattr(checkpoint, 'seq', 0)}-{candidate.candidate_id}"

def _card_index_of(compiled: Any) -> dict[str, Any] | None:
    """取编译产物的 `cardIndex`（没有就 `None`）。

    **R229**：建局时把它交给 `initialize_match`，于是桌面（区域）、摆放与牌值
    一次性从作者的 `definitions`/`initialSetup` 建出来。
    """
    index = getattr(compiled, "cardIndex", None)
    if not isinstance(index, Mapping):
        return None
    return dict(index)


def _material_index_of(compiled: Any) -> dict[str, Any] | None:
    """取编译产物的 `materialIndex`（0.2.9 才有；旧版本没有就 `None`）。

    作者调试与普通试玩用**同一条**建局路径，所以两端的位置解析一致：
    作者写的位置地址在这里被解析成本局的 `LocationRef`。
    """
    index = getattr(compiled, "materialIndex", None)
    if not isinstance(index, Mapping):
        return None
    return dict(index)


def _fail(stage: str, message: str, **extra: Any) -> dict[str, Any]:
    """构造一条**结构失败**响应（不改局）。`stage` 指明失败在哪一层。"""
    reply = {"protocolVersion": PROTOCOL_VERSION, "ok": False,
             "stage": stage, "error": message}
    reply.update(extra)
    return reply


class _ShapeError(ValueError):
    """工具协议 v1 的**形状**错误（不是编译/业务错误）。"""



def _cards_summary(state: Any) -> dict[str, Any]:
    """每张牌实例的点数、面与形态（**只读**、深复制）。

    **R273-4**：`cardValues` / `cardForms` 与 `placements[].facing` 本就都在
    `runtime.state` 里，只是响应之前没带出去，于是页面无法显示"左牌 8"。
    """
    values = getattr(state, "cardValues", None) or {}
    forms = getattr(state, "cardForms", None) or {}
    placements = getattr(state, "placements", None) or {}
    out: dict[str, Any] = {}
    for instance in sorted(set(values) | set(forms) | set(placements)):
        record = placements.get(instance)
        out[instance] = {
            "values": dict(values.get(instance) or {}),
            "form": forms.get(instance),
            "region": getattr(record, "region_id", None),
            "facing": getattr(record, "facing", None),
        }
    return out

def _preview_fail(stage: str, message: str,
                  outer_stage: str = "session_condition_preview"
                  ) -> dict[str, Any]:
    """局内只读预览的具名拒绝（形状与会话都走同一外壳）。

    `outer_stage` 允许不同预览入口各有自己的外壳名（R196-83 起
    记录匹配用的是 `session_record_matches`），内层 `error.stage` 仍是具体原因。
    """
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "ok": False,
        "stage": outer_stage,
        "error": {"stage": stage, "message": message},
    }


def _required_object(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """必填对象：**缺省与 `null` 都不算合法**。"""
    if key not in payload:
        raise _ShapeError(f"{key} is required")
    value = payload[key]
    if not isinstance(value, Mapping):
        raise _ShapeError(f"{key} must be an object")
    return dict(value)


def _optional_object(payload: Mapping[str, Any], key: str) -> dict[str, Any]:
    """**缺省允许 `{}`**；给了就必须是对象（**`null` 不当缺省**）。"""
    if key not in payload:
        return {}
    value = payload[key]
    if not isinstance(value, Mapping):
        raise _ShapeError(f"{key} must be an object when given")
    return dict(value)


def _optional_string_list(payload: Mapping[str, Any], key: str) -> list[str]:
    """**缺省允许 `[]`**；给了就必须是字符串数组（**`null`/`false`/空串都不当缺省**）。"""
    if key not in payload:
        return []
    return _string_list(payload[key], key)


def _string_list(value: Any, what: str) -> list[str]:
    """必须是字符串列表；**保持原字符串、次序与重复**。"""
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{what} must be a list")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{what} must contain only strings")
        out.append(item)
    return out


@dataclass
class _Session:
    """一个**本地实验会话**：真实 runtime + 70 端口 + 累计 trace。"""
    session_id: str
    match_id: str
    author_digest: str
    runtime: MatchRuntime
    port: RegionEventDebugPort
    status: str = "idle"
    #: 这份计划的两段来自哪：`experiment`（本次调试输入）或 `author`（保存的规则）
    plan_source: str = "experiment"
    #: 每会话只缓存**上一条**命令：`(commandId, 规范请求体) -> 响应`
    last_command: tuple[str, str] | None = None
    last_reply: dict[str, Any] | None = None
    closed: bool = False
    deferred_entries: list[dict[str, Any]] = field(default_factory=list)
    # ---- R206 / PLAN 85：检查点冻结（**独立命令命名空间**）----
    #: 检查点递增序号（只有**成功**的 freeze 才推进）
    checkpoint_seq: int = 0
    #: 已冻结检查点：`checkpoint_id -> **完整内部值**`（`RegionCheckpoint`）。
    #:
    #: **R208-INSTALL01**：原来是 `checkpoint_to_json` 之后的字典，于是 86
    #: **拿不到冻结计划**（候选的 `plan`、精确实例、两段调用 ID 全丢了）。
    #: 现在存完整不可变值，**详情与列表都从这同一份值生成**。
    checkpoints: dict[str, object] = field(default_factory=dict)
    #: 已登记的 `MatchKey` 集合（去重，不重复登记）
    registered_keys: set[tuple[str, str, str]] = field(default_factory=set)
    # ---- 298 结算 ----
    #: 已结算的事件：`matchId|flowId|stateId|eventId -> 回执`（幂等复用）
    settled: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 已提交的段：`(eventId, "payment"|"result")`。
    #:
    #: **QA-SETTLE-ELIG01**：会话路径**不写** `runtime.region_records`
    #: （实测 0 条；只有调试端口带 `record_context` 时才写），所以"订阅某段已提交"
    #: 必须另有一份真实记录，否则该判定**永远为假**（安全但功能不全）。
    committed_segments: set[tuple[str, str]] = field(default_factory=set)
    #: **本接口专用**命令回执：`commandId -> (规范请求体, 深复制响应)`
    #: 与 `last_command` 分开 —— 旧显式命令缓存语义不变
    command_receipts: dict[str, tuple[str, dict[str, Any]]] = field(
        default_factory=dict)
    # ---- 86：额度与裁决 ----
    #: 本会话的**额度账**：`(eventId, periodKind, periodInstance, ownerId) -> 已用`
    quota_used: dict[tuple[str, str, str, str], int] = field(
        default_factory=dict)
    #: 已裁决的冻结点：`checkpointId -> **完整响应**`（重复裁决沿这份记录）
    arbitrations: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 裁决递增序号（只有成功的裁决才推进）
    arbitration_seq: int = 0
    #: **87**：自动链调度状态（`RegionSchedulerState`）；首次推进时才创建。
    #: `None` = 还没推进过（`view_region_schedule` 只读，不会建它）。
    schedule: Any = None
    #: **309 / EC-NEXT-R309-LOCALPLAY**：同设备双人试玩的宿主侧状态
    #: （`local_player.LocalPlay`）。`None` = 这局没开同设备试玩。
    local_play: Any = None
    #: **309**：`open` 时的**工程原文**。
    #:
    #: 编译产物里拿不到 `resultViews`（`runtime.package` 也不存在），
    #: 而“按人显示结果”必须读作者的配置。存一份原文是最直接的来源。
    document: Any = None
    journal: Any = None


@dataclass
class RegionEventSessionManager:
    """会话管理器：`open` / `command` / 内部注册表。

    **不写作者包、不写全局配置**；实验 `entries` 只是本次调试输入。
    """
    sessions: dict[str, _Session] = field(default_factory=dict)

    # ---- open -------------------------------------------------------

    def save_match(self, session_id, path):
        session = self.sessions.get(session_id)
        if not session or session.closed:
            raise ValueError("请先按当前工程开局")
        region_commit.begin(session, path)

    @region_commit.journalled
    def hand_score_command(self, session_id, command_id, op, args):
        """The debug caller selects ids only. The match supplies values, scope and identity."""
        from dataclasses import replace
        from rules_v1.runtime import hand_score
        session = self.sessions.get(session_id)
        if (not session or session.closed or not isinstance(command_id, str) or not command_id
                or not isinstance(args, dict)):
            return _fail("request", "请先打开调试局")
        canonical = json.dumps(["hand-score", op, args], sort_keys=True, ensure_ascii=False)
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一请求的内容已改变"))
        rt = session.runtime
        history = rt.state.hand_history
        try:
            if op == "options" and not args:
                options = hand_score.options(rt)
                options["records"] = [dict(id=row["record"]["id"], ruleId=row["record"]["rule"]["id"],
                                           status=row["status"]) for row in history]
                return {"ok": True, "view": copy.deepcopy(options)}
            if op == "history" and set(args) == {"recordId"}:
                data = hand_score.history(rt, rt.state.match_id, args["recordId"])
            elif (op == "evaluate" and set(args) - {"budget"} ==
                  {"ruleId", "memberIds", "winningCardId", "sourceRecordId"}):
                data = hand_score.evaluate(rt, args["ruleId"], member_ids=args["memberIds"],
                    winning_card_id=args["winningCardId"], source_record_id=args["sourceRecordId"],
                    budget=args.get("budget"))
                if data["status"] != "error":
                    rt.state = replace(rt.state, hand_history=(*history, copy.deepcopy(data)))
            else:
                return _fail("request", "请选择和牌规则、手牌、和牌与来源记录")
            reply = {"ok": True, "view": copy.deepcopy(data)}
        except (BusinessFailure, ValueError) as error:
            reply = _fail(op, str(error))
        if op == "evaluate":
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    @region_commit.journalled
    def end_command(self, session_id, command_id, op, args):
        from rules_v1.runtime import match_end
        session = self.sessions.get(session_id)
        if not session or session.closed or not command_id or not isinstance(args, dict):
            return _fail("request", "请先打开调试局")
        canonical = json.dumps(["match-end", op, args], sort_keys=True, ensure_ascii=False)
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一请求的内容已改变"))
        try:
            reply = {"ok": True, "view": match_end.command(session, op, args)}
        except BusinessFailure as error:
            reply = _fail(op, str(error))
        if op != "view":
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    @region_commit.journalled
    def response_command(self, session_id, command_id, op, args):
        from rules_v1.runtime import response_windows
        session = self.sessions.get(session_id)
        if not session or session.closed or not command_id or not isinstance(args, dict):
            return _fail("request", "请先打开调试局")
        canonical = json.dumps(["response", op, args], sort_keys=True, ensure_ascii=False)
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一请求的内容已改变"))
        try:
            if (session.runtime.state.ending or session.runtime.paid_cursor) and op != "view":
                return _fail("ended", "本局已结束")
            reply = {"ok": True, "view": response_windows.command(session, op, args)}
        except BusinessFailure as error:
            reply = _fail(op, str(error))
        if op != "view":
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    @region_commit.journalled
    def input_command(self, session_id, command_id, op, args):
        from rules_v1.runtime import input_collection, host_lifecycle
        session = self.sessions.get(session_id)
        if not session or session.closed or not command_id or not isinstance(args, dict):
            return _fail("request", "请打开调试局并指定命令与参数")
        canonical = json.dumps(["input", op, args], sort_keys=True, ensure_ascii=False)
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一命令编号的参数已改变"))
        runtime = session.runtime
        try:
            if op not in ("view", "explain"):
                if runtime.state.ending or runtime.host.lifecycle.lifecycle == "ended":
                    return _fail("ended", "本局已结束")
                if runtime.paid_cursor:
                    return _fail("paused", "请先完成已支付的事件")
            result = input_collection.command(runtime, command_id, op, args)
            if op == "lock":
                self._queue_role_result(session)
            if op not in ("view", "explain"):
                host_lifecycle.synchronize(runtime)
            reply = {"ok": True, "stage": op, "view": result}
        except BusinessFailure as error:
            reply = _fail(op, str(error))
        if op not in ("view", "explain"):
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    @region_commit.journalled
    def advance_movement(self, session_id, command_id, piece):
        from rules_v1.runtime.board_movement import advance_piece
        session = self.sessions.get(session_id)
        if not session or session.closed or not command_id or not isinstance(piece, str):
            return _fail("request", "请在调试局中选择棋子")
        canonical = json.dumps(["advance_movement", piece])
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一命令编号的参数已改变"))
        rt = session.runtime
        try:
            if rt.state.ending or rt.paid_cursor:
                return _fail("ended", "本局已结束")
            rt.state = advance_piece(rt, piece)
            rt.revision += 1
            reply = {"ok": True, "stage": "movement", "revision": rt.revision,
                     "result": copy.deepcopy(rt.state.movement_data["active"][piece])}
        except BusinessFailure as failure:
            reply = _fail("movement", str(failure))
        session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    def _advance_lifecycle(self, session):
        from dataclasses import replace
        from rules_v1.runtime import host_lifecycle as lifecycle
        rt = session.runtime
        slots = getattr(rt.state, "host_slots", {})
        if not slots:
            return False
        if slots.get("awarded"):
            live = set(session.port.queue.pending) | {session.port.queue.active}
            if not live.intersection(slots["awarded"]):
                slots = {**slots, "awarded": []}
                rt.state = replace(rt.state, host_slots=slots)
        if not lifecycle.checkpoint_pending(rt, session.port.queue.pending):
            return False
        if not slots["pending"]:
            from rules_v1.runtime.instance_markers import expire_markers
            board, due = lifecycle.advance(rt.state, slots["until"])
            rt.state = expire_markers(rt, board, due["items"])
            from rules_v1.runtime.input_collection import after_clock
            after_clock(rt)
            from rules_v1.runtime import response_windows
            response_windows.after_clock(session, due["items"])
            lifecycle.synchronize(rt)
            rt.revision += 1
            return True
        slots = copy.deepcopy(slots)
        frozen = lifecycle.candidates(rt, slots)
        if frozen:
            seq = session.checkpoint_seq + 1
            cid = f"clock-{session.session_id}-{seq}"
            checkpoint = RegionCheckpoint(
                CHECKPOINT_PROTOCOL_VERSION, cid, seq, session.session_id, session.match_id,
                session.author_digest, rt.revision, tuple(rt.flow_states.items()),
                tuple(rt.flow_instance_ids.items()), tuple(c.key[0] for c in frozen), (), frozen,
                players=tuple(rt.state.players), round_instances=tuple(_round_instances(rt).items()),
                flow_lifetimes=tuple((flow.definition, flow.instance) for flow in rt._flow_controls.active) or None)
            session.checkpoints[cid] = checkpoint
            session.checkpoint_seq = seq
            try:
                reply = self.arbitrate_region_checkpoint(session.session_id, "schedule-" + cid, cid)
            finally:
                del session.checkpoints[cid]
            if reply.get("ok"):
                slots.setdefault("awarded", []).extend(reply["queued"])
                lifecycle._record(slots, "delivery", queued=reply["queued"], arbitration=reply["arbitration"])
            else:
                lifecycle._record(slots, "delivery_failed", reason=str(reply.get("error")))
        rt.state = replace(rt.state, host_slots=slots)
        rt.revision += 1
        return True

    @region_commit.journalled
    def advance_clock(self, session_id, command_id, now, notices=None):
        return self._host_change(session_id, command_id, "advance_clock", now, notices)

    @region_commit.journalled
    def operate_host(self, session_id, command_id, target, method, params):
        return self._host_change(session_id, command_id, "operate_host", target, method, params)

    def _host_change(self, session_id, command_id, operation, *args):
        from rules_v1.runtime import host_lifecycle as lifecycle
        session = self.sessions.get(session_id)
        if not session or session.closed:
            return _fail("session", "对局已关闭")
        if not command_id or not isinstance(command_id, str):
            return _fail("request", "请指定命令编号")
        canonical = json.dumps([operation, args], sort_keys=True, ensure_ascii=False)
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一命令编号的参数已改变"))
        runtime = session.runtime
        board = runtime.state
        slots = board.host_slots
        if runtime.paid_cursor:
            return _fail("paid", "请先继续已支付的事件")
        if board.ending:
            return _fail("ended", "本局已结束，请转到终局处理")
        try:
            due = lifecycle.next_due(slots)
            if operation == "advance_clock":
                if (slots.get("pending") or
                        (slots.get("rounds") and slots["rounds"][-1]["at"] == slots["now"]
                         and (session.port.queue.pending or session.port.queue.active))):
                    return _fail("deadline", "请先推进上一轮到期事件")
                from rules_v1.runtime.instance_markers import expire_markers
                candidate, result = lifecycle.advance(board, *args)
                candidate = expire_markers(runtime, candidate, result["items"])
            elif due is not None:
                return _fail("deadline", "请先推进到期轮")
            else:
                candidate, result = lifecycle.operate(board, *args, actor="$author")
            if board != candidate:
                runtime.state = candidate
                if operation == "advance_clock":
                    from rules_v1.runtime.input_collection import after_clock
                    after_clock(runtime)
                    from rules_v1.runtime import response_windows
                    response_windows.after_clock(session, result["items"])
                lifecycle.synchronize(runtime)
                runtime.revision += 1
            reply = {"ok": True, "stage": operation, "result": result, "revision": runtime.revision}
        except BusinessFailure as error:
            reply = _fail(operation, str(error))
        session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    @region_commit.journalled
    def advance_checkpoint(self, session_id, command_id, expected_revision):
        session = self.sessions.get(session_id)
        if not session or session.closed:
            return _fail("session", "对局已关闭")
        if type(expected_revision) is not int or not isinstance(command_id, str) or not command_id:
            return _fail("request", "需要命令编号和局面版本")
        canonical = json.dumps(["advance_checkpoint", expected_revision])
        old = session.command_receipts.get(command_id)
        if old:
            return (copy.deepcopy(old[1]) if old[0] == canonical else
                    _fail("command_conflict", "同一命令编号的参数已改变"))
        if expected_revision != session.runtime.revision:
            return _fail("revision", "局面已更新，请重新查看")
        if session.plan_source != "author":
            return _fail("command", "请按工程保存的事件段推进")
        reply = self._run_schedule(session, self._schedule_state(session), "advance", command_id)
        session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    def save_opening(self, session_id, path):
        from rules_v1.runtime.opening_checkpoint import save_opening
        session = self.sessions.get(session_id)
        if not session or session.closed or session.plan_source != "author":
            raise ValueError("请先按当前工程开局")
        save_opening(path, session.runtime, session.deferred_entries, session.port.breakpoints)

    def open(self, payload: Mapping[str, Any], *, resume_path=None) -> dict[str, Any]:
        """按实验请求 v1 建立会话；**open 本身不执行任何事件**。

        请求 v1（**形如**，`entries` 至少一项）：
            {"package": {...}, "setup": {...},
             "entries": [{"eventId": "ev1",
                          "paymentInvocationIds": ["pay1"],
                          "resultInvocationIds": ["move1"]}],
             "breakpoints": ["ev1"]}
        """
        if not isinstance(payload, Mapping):
            return _fail("request", "payload must be an object")
        # **v1 精确形状**：先全部核完再编译/创建（R175-SHAPE01）
        try:
            package_payload = _required_object(payload, "package")
            raw_entries = payload.get("entries") if "entries" in payload else None
            # **89**：这里只要求"是列表"。**空列表是否合法**要等状态建好之后
            # 按"当前状态有没有输入轮"判 —— 选牌轮没有事项可排，是合法的空；
            # 其他情况仍然按原话拒绝（既有契约与既有测试都不变）。
            if not isinstance(raw_entries, (list, tuple)):
                raise _ShapeError("entries must be a non-empty list")
            setup_payload = _optional_object(payload, "setup")
            breakpoints_payload = _optional_string_list(payload, "breakpoints")
            # **planSource**：缺省 `experiment`（保 72），显式 `author` 或未知拒绝
            if "planSource" in payload:
                plan_source = payload["planSource"]
                if plan_source not in ("experiment", "author"):
                    raise _ShapeError(
                        f"unknown planSource {plan_source!r}; "
                        "expected 'experiment' or 'author'")
            else:
                plan_source = "experiment"
            # 逐条核 entries 的形状（两段必须是字符串数组；空数组合法）
            checked_entries: list[dict[str, Any]] = []
            for index, raw in enumerate(raw_entries, start=1):
                if not isinstance(raw, Mapping):
                    raise _ShapeError(f"entries[{index}] must be an object")
                event_id = raw.get("eventId")
                if not isinstance(event_id, str) or event_id == "":
                    raise _ShapeError(f"entries[{index}].eventId must be a non-empty string")
                if plan_source == "author":
                    # author 模式**只接 eventId**：夹带两段就是客户端想覆盖规则
                    for forbidden in ("paymentInvocationIds", "resultInvocationIds"):
                        if forbidden in raw:
                            raise _ShapeError(
                                f"entries[{index}].{forbidden} is not allowed when "
                                "planSource is 'author' (the saved segments rule)")
                    checked_entries.append({"eventId": event_id})
                    continue
                payment_ids = (raw["paymentInvocationIds"]
                               if "paymentInvocationIds" in raw else None)
                if payment_ids is None:
                    raise _ShapeError(
                        f"entries[{index}].paymentInvocationIds is required")
                result_ids = (raw["resultInvocationIds"]
                              if "resultInvocationIds" in raw else None)
                if result_ids is None:
                    raise _ShapeError(
                        f"entries[{index}].resultInvocationIds is required")
                checked_entries.append({
                    "eventId": event_id,
                    "paymentInvocationIds": _string_list(
                        payment_ids, f"entries[{index}].paymentInvocationIds"),
                    "resultInvocationIds": _string_list(
                        result_ids, f"entries[{index}].resultInvocationIds"),
                })
        except (_ShapeError, ValueError) as error:
            # **形状错误一律在 open 内变成具名拒绝**：不发布会话、不隐式跳过支付。
            return _fail("request", str(error))

        # **author 模式要求能承载事件段的版本（0.2.2 / 0.2.3）**
        #
        # R196-83：这里原来直接比较 `SEGMENTS_SCHEMA_VERSION` 单常量，
        # 于是 0.2.3 包**编译能过、会话却被拒**（C 实测的缺口）。
        # 现在与 `require_segments_version` **共用同一个集合**，不再两套标准。
        if plan_source == "author":
            declared = package_payload.get("schemaVersion")
            if declared not in SUPPORTED_SEGMENTS_SCHEMA_VERSIONS:
                return _fail(
                    "request",
                    f"planSource 'author' needs schemaVersion "
                    f"{'/'.join(SUPPORTED_SEGMENTS_SCHEMA_VERSIONS)}; "
                    f"package is {declared!r}")

        # ① 作者包（沿用 driver 的既有构造，只读复用）
        try:
            package = build_package(dict(package_payload))
        except TypeError as error:
            return _fail("package", str(error))

        # ② 真实编译（服务侧自取方法目录 —— 不接受客户端传入）
        try:
            compiled, diagnostics = compile_package(
                package,
                _method_catalog(package.schemaVersion), {})
        except Exception as error:                       # noqa: BLE001
            return _fail("compile", f"{type(error).__name__}: {error}")
        if diagnostics or compiled is None:
            # **编译诊断返回原 source/code/message，不创建会话**
            return {"protocolVersion": PROTOCOL_VERSION, "ok": False,
                    "stage": "compile",
                    "diagnostics": [serialize_diagnostic(d) for d in diagnostics]}

        if resume_path is not None:
            # Local Qt argument only. Browser requests cannot select filesystem paths.
            import sqlite3
            from rules_v1.runtime.opening_checkpoint import recover_opening
            try:
                if isinstance(resume_path, region_commit.ResumeMatch):
                    session = region_commit.restore(resume_path.path, compiled, dict(package_payload), _Session)
                    reply = self._snapshot(session, request_id="open", executed=[], include_trace=True)
                    self.sessions[session.session_id] = session
                    return reply
                runtime, deferred, pauses = recover_opening(
                    resume_path, compiled, (package.initialSetup or {}).get("flowStart"))
                port = RegionEventDebugPort.attach(runtime, [])
                port.pause_at(*pauses)
                sid = f"rs-{uuid.uuid4().hex}"
                session = _Session(sid, runtime.state.match_id, compiled.authorDigest,
                                   runtime, port, plan_source="author", deferred_entries=deferred,
                                   document=copy.deepcopy(dict(package_payload)))
                reply = self._snapshot(session, request_id="open", executed=[], include_trace=False)
            except (BusinessFailure, OSError, ValueError, TypeError, AttributeError, KeyError,
                    IndexError, OverflowError, sqlite3.Error) as error:
                return _fail("setup", f"无法恢复开局进度。{error}")
            self.sessions[sid] = session
            return reply

        # ③ 建真实 MatchState
        #
        # **R229/89**：C 229 报「**作者文件中的桌面和摆放还没有带入**」——
        # 根因是这条路径**先造一个空 `MatchState`，再 `apply_setup` 往上贴**，
        # 而 `apply_setup` 只认请求里显式给的对象，**不会**从
        # `initialSetup.definitions/placements` 建桌面。
        #
        # 所以作者模式（`plan_source == "author"`）改为**先用 `initialize_match` 建底**：
        # 它从 definitions + initialSetup 建出区域、摆放，并把牌值独立拷贝进本局。
        # `apply_setup` 随后只负责**请求里额外**的设置（保持旧请求语义不变）。
        # 旧包/实验模式仍走原来的空状态 + `apply_setup`。
        from rules_v1.runtime.init import (
            initialize_card_values, initialize_match)
        start_config = (package.initialSetup or {}).get("flowStart")
        if plan_source != "author" and any(name in (package.initialSetup or {})
                                           for name in ("flowStart", "matchOptions")):
            return _fail("setup", "本局有开局规则，请按已保存的规则开局")
        state = None
        if plan_source == "author":
            try:
                initialized = initialize_match(
                    package,
                    match_id="probe", match_parameters=setup_payload.get("matchParameters"),
                    card_index=_card_index_of(compiled),
                    material_index=_material_index_of(compiled))
            except BusinessFailure as failure:
                # 建局失败就**丢弃尚未发布的局**（C 229 的要求）
                return _fail("setup", str(failure))
            # **R230**：C 报「**旧作者请求的玩家……在 533 中丢失**」——
            # 我 533 写的是 `replace(initialized.state, lifecycle="running")`，
            # 把请求里的 `players` 覆盖掉了（旧代码那条空状态路径是显式设的）。
            # **R234 / CARDREAD01**：优先级改为 **请求 > 文件 > 旧默认**，
            # 与 `compile_run_driver.apply_setup` 一侧**同一条规则** ——
            # 于是"文件声明 red/blue、请求不给玩家"时两个入口都建 red/blue。
            _requested_players = tuple(payload.get("players") or ())
            _from_file = tuple(initialized.state.players or ())
            if initialized.state.player_count is not None:
                roster = _requested_players if "players" in payload else _from_file
            else:
                roster = _requested_players or _from_file or ("p1", "p2")
            state = replace(initialized.state,
                            lifecycle="active" if start_config else "running", players=roster)
        if state is None:
            state = MatchState(
                match_id="probe", package_ref=package.packageId,
                semantic_version=package.semanticVersion, lifecycle="running",
                players=tuple(payload.get("players") or ("p1", "p2")))
        state, setup_problems = apply_setup(
            state, setup_payload, package, card_index=_card_index_of(compiled))
        if setup_problems:
            return _fail("setup", "; ".join(setup_problems))

        # **R226/89**：这条建局路径原来**不填卡牌值** —— 于是这个会话里读卡牌实例的
        # 事件条件都取不到值。这里从**已编译产物**取 `cardIndex.initialValues`
        # （定义初值叠加本牌覆盖）**逐张深拷贝**进本局 `cardValues`。
        # 没有卡牌声明时是空 dict，旧包行为不变。
        # **R229**：作者模式已由 `initialize_match` 填过；这里只补没填的情形。
        if not dict(getattr(state, "cardValues", None) or {}):
            _card_values = initialize_card_values(compiled)
            if _card_values:
                state = replace(state, cardValues=_card_values)

        # ④ 新 UUID 身份：sessionId 与 matchId 都不复用旧值
        session_id = f"rs-{uuid.uuid4().hex}"
        match_id = f"rm-{uuid.uuid4().hex}"
        from rules_v1.domain import match as match_domain
        state = match_domain.rebind_match_id(state, match_id)
        # **R277-2（C277）**：会话必须带**可捕获的随机源**。
        # 按 sessionId 派生种子：同一会话可复现，不同会话互不影响。
        # 原来 `MatchRuntime.rng` 恒为 None，裁决只能靠"恒回 0 的后备"冒充抽签。
        import random as _random
        try:
            runtime = MatchRuntime(
                state=state, compiled=compiled, flow_start=start_config,
                rng=_random.Random(int(session_id[3:19], 16)))
        except BusinessFailure as error:
            return _fail("setup", str(error))
        # **298**：本局的宿主（`M.END` 结束的对象）。
        #
        # 一份、全局共用：结束控制会把生命周期从 active 改成终态，
        # 每次事件新建一份就等于"每次都还能再结束一次"。
        from rules_v1.runtime.host_runtime import HostLifecycle, HostState
        runtime.host = HostState(lifecycle=HostLifecycle(match_id))
        deferred = []
        if start_config:
            try:
                progress = runtime.start_flow(session_id)
            except BusinessFailure as error:
                return _fail("setup", str(error))
            checked_entries = [item for item in checked_entries
                               if not runtime.is_flow_start_event(item["eventId"])]
            if progress.phase != "ready":
                if progress.phase != "ended":
                    deferred = checked_entries
                checked_entries = []
        if plan_source == "author":
            from rules_v1.runtime.card_cycle import start_cycle
            try:
                start_cycle(runtime, payload.get("flowId") or next(iter(runtime.flow_states), None))
            except BusinessFailure as failure:
                return _fail("setup", str(failure))

        # ④b **89**：空列表只在"命中输入轮"时合法。
        #
        # 判据用运行期的 `input_pending`（与等待门同一个判断，不另立一套）：
        # 当前状态挂着输入轮、且本轮还没齐 → 这就是选牌轮，零事项是对的。
        # 否则按**原话原样**拒绝，既有契约不变。
        waiting_at_open = False
        if len(checked_entries) == 0 and not start_config:
            # **PLAN**：只对 `author` + 选定流程当前态**确有 `cardChoice`** 时
            # 接收空事项；其余（`experiment`、普通输入轮）沿原入口拒绝。
            #
            # 我先前只看 `input_pending` —— 它对**任何**输入轮都成立，
            # 于是 experiment 与普通输入轮也被误放行（C294 报的）。
            # **为什么被拒要说清**：空事项只有在"选牌轮"时合法。
            # 命令行脚本看到原话是对的（它确实没给事项）；但页面上点
            # 「开一局」的人看到原话**不会想到是"这一轮没配取牌区"**。
            # 所以按两种来源分开说。
            def _empty_rejected(reason: str) -> dict[str, Any]:
                return _fail("request", reason)

            if plan_source != "author":
                return _empty_rejected(
                    "entries must be a non-empty list"
                    "（空事项只对 planSource=author 的选牌轮开放；"
                    "本次 planSource=" + str(plan_source) + "）")
            probe_flow = payload.get("flowId")
            if probe_flow is None:
                probe_flow = next(iter(runtime.flow_states), None)
            if probe_flow is None:
                return _empty_rejected(
                    "entries must be a non-empty list（这个包没有流程）")
            # 先建轮再判：`input_pending` 看的是"当前绑定轮"，不建轮它恒为
            # False（那会让选牌轮也被拒）。`bind_input_round` 幂等。
            runtime.bind_input_round(str(probe_flow))
            declaration = getattr(runtime, "_card_choice_declaration", None)
            choice = declaration() if callable(declaration) else None
            if not runtime.input_pending(str(probe_flow)):
                return _empty_rejected(
                    "entries must be a non-empty list"
                    "（流程 " + str(probe_flow) + " 当前状态没有输入轮；"
                    "空事项只在选牌轮合法）")
            if not choice:
                return _empty_rejected(
                    "entries must be a non-empty list"
                    "（流程 " + str(probe_flow) + " 的这一轮没有取牌区配置；"
                    "空事项只在配了 cardChoice 的选牌轮合法 —— "
                    "请先在「输入收集」区给每位参与者选取牌区）")
            waiting_at_open = True

        # ⑤ 逐条建 plan；**全部建好再发布会话**
        flow_id = payload.get("flowId")
        try:
            items = self._opening_items(runtime, session_id, plan_source, flow_id, checked_entries)
        except (BusinessFailure, ValueError, TypeError) as error:
            return _fail("plan", str(error))

        # ⑥ 建端口（attach 会再核唯一 id/同 match/digest）
        try:
            port = RegionEventDebugPort.attach(runtime, items)
        except BusinessFailure as error:
            return _fail("plan", str(error))

        port.pause_at(*breakpoints_payload)
        if items and plan_source == "author":
            from rules_v1.runtime.response_windows import rule as response_rule
            first = items[0].plan
            spec = response_rule(runtime, first.event_id)
            if spec and spec.get("timing","before") == "before":
                source = runtime._input_declaration(first.flow_id, first.source_state) or {}
                if source.get("cardChoice"):
                    runtime.bind_input_round(first.flow_id)
                    runtime.input_binding["beforeResponse"] = first.event_id

        session = _Session(
            session_id=session_id, match_id=match_id,
            author_digest=str(getattr(compiled, "authorDigest", "")),
            runtime=runtime, port=port, plan_source=plan_source, deferred_entries=deferred,
            # **309**：存工程原文 —— `resultViews` 在编译产物里拿不到，
            # 而"按人显示结果"必须读作者的配置（见 `_local_result_fields`）。
            document=copy.deepcopy(dict(package_payload)))
        self.sessions[session_id] = session
        reply = self._snapshot(session, request_id="open", executed=[],
                              include_trace=False)
        # **88 / QA-EC88-WAIT01**：选牌轮启动时，**开包就带 `waiting`** ——
        # 页面据此立刻显示"轮到谁、还差谁"，不必先发一次 cardChoices。
        # 普通 input 轮或没配 `cardChoice` 时不加这个键（既有形状不变）。
        if waiting_at_open:
            reply["waiting"] = self._waiting_block(session)
            reply["cardChoices"] = {
                player: list(session.runtime.card_choices_for(player))
                for player in (reply["waiting"].get("players") or ())
            }
        return reply

    # ---- condition preview ------------------------------------------

    def preview_condition(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """**只读预览**一条事件的条件判定（后置76）。

        请求：`{"package": {...}, "eventId": "ev1", "values": {"obj": {"field": v}}}`

        - **先按 `open` 同一 `build_package` / 真实 `compile_package` / 目录取值**；
        - 编译失败返回**原诊断**（与 `open` 同形，`stage="compile"`）；
        - 成功返回 `stage="condition_preview"` 与 `outcome`；
        - **求值 `error` 也是一次完成的预览** —— 不伪装成编译失败，也不伪装成成功；
        - **不建会话、不动 `self.sessions`、不产生对局**。
        """
        if not isinstance(payload, Mapping):
            return _fail("request", "payload must be an object")
        try:
            package_payload = _required_object(payload, "package")
            event_id = payload.get("eventId")
            if not isinstance(event_id, str) or event_id == "":
                raise _ShapeError("eventId must be a non-empty string")
            raw_values = payload.get("values") if "values" in payload else None
            if raw_values is None:
                raise _ShapeError("values is required (explicit test values)")
            if not isinstance(raw_values, Mapping):
                raise _ShapeError("values must be an object")
            values: dict[str, dict[str, Any]] = {}
            for obj, fields in raw_values.items():
                if not isinstance(obj, str) or obj == "":
                    raise _ShapeError("values keys must be non-empty strings")
                if not isinstance(fields, Mapping):
                    raise _ShapeError(f"values[{obj}] must be an object")
                values[obj] = dict(fields)
        except (_ShapeError, ValueError) as error:
            return _fail("request", str(error))

        # ① 作者包（与 open 同一条构造）
        try:
            package = build_package(dict(package_payload))
        except TypeError as error:
            return _fail("package", str(error))

        # ② 真实编译（服务侧自取目录，不接受客户端传入）
        try:
            compiled, diagnostics = compile_package(
                package,
                _method_catalog(package.schemaVersion), {})
        except Exception as error:                       # noqa: BLE001
            return _fail("compile", f"{type(error).__name__}: {error}")
        if diagnostics or compiled is None:
            # **原诊断**，与 open 同形 —— 不是"预览成功"
            return {"protocolVersion": PROTOCOL_VERSION, "ok": False,
                    "stage": "compile",
                    "diagnostics": [serialize_diagnostic(d) for d in diagnostics]}

        # ③ 纯预览（不建 MatchRuntime、不提交、无 revision/支付/结果事实）
        outcome = preview_event_condition(compiled, event_id, values)
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "ok": True,
            "stage": "condition_preview",
            "authorDigest": compiled.authorDigest,
            "eventId": event_id,
            "outcome": outcome,
            # **求值 error 也在这里如实给出**，不藏
            "diagnostics": [],
        }

    def preview_session_condition(self, session_id: str,
                                  event_id: str) -> dict[str, Any]:
        """按**该会话当前的对局状态**只读预览一条事件的条件（后置81）。

        R190-81②：与 `preview_condition` 的区别只有**值的来源** ——
        这里直接读该会话的 `runtime`，不需要客户端给 `package`/`values`。

        **直接读 `runtime`，不经 `command`**：不覆盖该会话最后一条 step 的幂等记录
        （`last_command`/`last_reply`）、不动队列/active/断点/trace/revision/支付/结果，
        **也不解除 error**。
        """
        # ---- **形状先核完**（与会话查找分开，便于给出不同 stage）----
        if not isinstance(session_id, str) or session_id == "":
            return _preview_fail("request", "sessionId must be a non-empty string")
        if not isinstance(event_id, str) or event_id == "":
            return _preview_fail("request", "eventId must be a non-empty string")

        session = self.sessions.get(session_id)
        if session is None:
            return _preview_fail("session", f"unknown session {session_id!r}")
        if session.closed:
            return _preview_fail("session", f"session {session_id!r} is closed")

        # ---- **只读**：直接读该会话的 runtime ----
        preview = preview_runtime_event_condition(session.runtime, event_id)
        outcome = preview.get("outcome")
        if not isinstance(outcome, dict):
            # `_blank()` 的扁平错误（如空 eventId）—— 已是具名错误
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "ok": False,
                "stage": "session_condition_preview",
                "sessionId": session.session_id,
                "matchId": session.match_id,
                "authorDigest": session.author_digest,
                "eventId": event_id,
                "revision": preview.get("revision"),
                "flowStates": dict(preview.get("flowStates") or {}),
                "flowInstances": dict(preview.get("flowInstances") or {}),
                "source": "runtime_committed",
                "outcome": dict(preview),
                "diagnostics": [],
            }

        return {
            "protocolVersion": PROTOCOL_VERSION,
            # **ok 表示请求已完成**（不是"条件成立"）
            "ok": True,
            "stage": "session_condition_preview",
            "sessionId": session.session_id,
            "matchId": session.match_id,
            "authorDigest": session.author_digest,
            "eventId": event_id,
            "revision": preview.get("revision"),
            "flowStates": dict(preview.get("flowStates") or {}),
            "flowInstances": dict(preview.get("flowInstances") or {}),
            "source": "runtime_committed",
            "outcome": outcome,
            "diagnostics": [],
        }

    def preview_record_matches(self, session_id: str) -> dict[str, Any]:
        """按**该会话已有的真实记录**只读匹配一次发生订阅（R196-83 第 4 步）。

        三条纪律与 `preview_session_condition` 一致：

        - **只读**：直接读该会话的 `runtime`，**不经 `command`** ——
          不覆盖 `last_command`/`last_reply`、不动队列/active/断点/trace/revision/
          支付/结果，**也不解除 error**；更不占用单步命令缓存。
        - **不冷启、不重开**：未知局与已关闭局都**拒绝**，不偷偷建新会话。
        - **不接受客户端给记录**：记录只能来自该会话自己的 runtime
          （所以本入口**只收 `sessionId`**，不用 `records`/`values`/`package`）。
        """
        if not isinstance(session_id, str) or session_id == "":
            return _preview_fail("request", "sessionId must be a non-empty string",
                          outer_stage="session_record_matches")

        session = self.sessions.get(session_id)
        if session is None:
            return _preview_fail("session", f"unknown session {session_id!r}",
                          outer_stage="session_record_matches")
        if session.closed:
            return _preview_fail("session", f"session {session_id!r} is closed",
                          outer_stage="session_record_matches")

        runtime = session.runtime
        report = match_region_records(
            runtime.compiled,
            tuple(runtime.region_records),
            dict(runtime.flow_states),
            dict(runtime.flow_instance_ids),
            runtime.state.match_id,
        )
        payload = report_to_json(report)
        return {
            "protocolVersion": PROTOCOL_VERSION,
            # **ok 表示请求完成**（不是"匹配成立"）
            "ok": True,
            "stage": "session_record_matches",
            "sessionId": session.session_id,
            "matchId": session.match_id,
            "authorDigest": session.author_digest,
            # 归属坐标：**页面依据它判旧报告是否过期**
            "revision": runtime.revision,
            "flowStates": dict(runtime.flow_states),
            "flowInstances": dict(runtime.flow_instance_ids),
            "recordCount": runtime.region_record_seq,
            "source": "runtime_committed",
            "report": payload,
            "diagnostics": list(payload.get("diagnostics") or []),
        }

    def preview_condition_batch(self, session_id: str) -> dict[str, Any]:
        """**同一检查点**上的批次条件结果（R202 / PLAN 84 第 2 步）。

        与 `preview_record_matches` 同一套纪律（只读/不冷启/不收客户端数据），
        另外三点是本步特有的：

        - **快照只取一次**：`compiled` / `records`（含顺序）/ `flow_states` /
          `flow_instance_ids` / `revision` / `condition_values` 全部在**这一次**
          同步调用里捕获，**不在循环内重读 runtime**；
        - **记录序来自 `region_records` 的原顺序**（不是按事件分组合并），
          交给 `evaluate_region_match_batch` 按「记录序 → 定义序」展开；
        - **不替换 `last_command`/`last_reply`**，不增加记录、不推进 revision。

        本入口**只收 `sessionId`**：`values`/`records`/`definition` 一概不接受
        —— 条件值必须来自该会话自己的已提交状态。
        """
        if not isinstance(session_id, str) or session_id == "":
            return _preview_fail("request", "sessionId must be a non-empty string",
                          outer_stage="session_condition_batch")

        session = self.sessions.get(session_id)
        if session is None:
            return _preview_fail("session", f"unknown session {session_id!r}",
                          outer_stage="session_condition_batch")
        if session.closed:
            return _preview_fail("session", f"session {session_id!r} is closed",
                          outer_stage="session_condition_batch")

        runtime = session.runtime
        try:
            # ---- **同一次同步调用里捕获全部快照** ----
            compiled = runtime.compiled
            records = tuple(runtime.region_records)
            record_order = [str(getattr(one, "id", "")) for one in records]
            flow_states = dict(runtime.flow_states)
            flow_instances = dict(runtime.flow_instance_ids)
            revision = runtime.revision
            # **只调用一次**（PLAN 明写），不在循环里重取
            # **R229/89**：C 要求这里用 `runtime_condition_values`（区域值 + **本局卡牌值**），
            # 否则批量预览读卡牌实例时一律"缺读取值"。
            # **C286 / QA-EC89-CARDREAD01**：第二参是**本局编译产物的卡牌声明**；
            # 漏了它，派生字段（如 `left.high`）就不在快照里，于是批预览报
            # 「字段不可读」、资格冻结以 `batch_errors` 拒绝。
            values = runtime_condition_values(
                runtime.state, runtime.compiled.cardIndex)
            match_report = match_region_records(
                compiled,
                records,
                flow_states,
                flow_instances,
                runtime.state.match_id,
            )
            view = evaluate_region_match_batch(
                compiled,
                match_report,
                values,
                flow_states,
                flow_instances,
                revision,
                record_order,
                session_id=session.session_id,
            )
            payload = batch_to_json(view)
        except Exception as failure:      # noqa: BLE001 - 程序错误必须具名返回
            return _preview_fail("internal",
                          f"condition batch failed: {failure}",
                          outer_stage="session_condition_batch")

        return {
            "protocolVersion": PROTOCOL_VERSION,
            # **ok 表示请求完成**（不是"条件都成立"）
            "ok": True,
            "stage": "session_condition_batch",
            "sessionId": session.session_id,
            "matchId": session.match_id,
            "authorDigest": session.author_digest,
            "revision": revision,
            "flowStates": flow_states,
            "flowInstances": flow_instances,
            "recordCount": len(records),
            "source": "runtime_committed",
            "batch": payload,
            # **整批是否含 error**：后续消费者必须显式判断，不能默认可用
            "hasErrors": bool(payload.get("hasErrors", False)),
            "diagnostics": list(payload.get("diagnostics") or []),
        }

    # ---- 检查点冻结与查看（R206 / PLAN 85）-------------------------

    def _checkpoint_scope(self, session: _Session) -> tuple[str, str]:
        """回执用的规范请求体（**operation + args**，不含 sessionId）。"""
        del session
        return ("checkpoint", "")

    @region_commit.journalled
    def freeze_region_checkpoint(self, session_id: str,
                                 command_id: str) -> dict[str, Any]:
        """在**显式队列已结清**的边界冻结一次资格（幂等）。

        纪律（PLAN 第 2 步）：

        - **先校验请求**（形状 → 会话 → 关闭门），再做业务校验；
        - 幂等按 **`commandId` + 规范 operation/args** 查**完整会话期缓存**
          （`command_receipts`，不是只用 `last_command`）；
          同 id 同内容 → 返回**原深复制结果**；同 id 别内容 → `command_conflict`；
        - **全部准备成功才安装**：一次性写入 `registered_keys` / `checkpoints` /
          `command_receipts`，并推进 `checkpoint_seq`；
          **失败不增加 seq / keys / checkpoint**；
        - `no_new_matches` **可以缓存回执**，但**不造检查点**、不推进 seq。
        """
        # ---- ① 形状 ----
        if not isinstance(session_id, str) or session_id == "":
            return _checkpoint_fail("request", "sessionId must be a non-empty string")
        if not isinstance(command_id, str) or command_id == "":
            return _checkpoint_fail("request", "commandId must be a non-empty string")
        # 本接口**无业务参数**：规范体恒为固定串
        canonical = json.dumps({"operation": "freezeRegionCheckpoint", "args": {}},
                               ensure_ascii=False, sort_keys=True)

        session = self.sessions.get(session_id)
        if session is None:
            return _checkpoint_fail("session", f"unknown session {session_id!r}")
        # ---- ② 幂等：先查完整会话期回执 ----
        cached = session.command_receipts.get(command_id)
        if cached is not None:
            body, reply = cached
            if body == canonical:
                return copy.deepcopy(reply)
            return _checkpoint_fail(
                "command_conflict",
                f"commandId {command_id!r} was reused with different content")
        if session.closed:
            return _checkpoint_fail("session", f"session {session_id!r} is closed")

        # ---- ③ 准备（**无写入**）----
        prepared = prepare_region_checkpoint(
            session.runtime,
            session.port,
            tuple(session.registered_keys),
            session_id=session.session_id,
            plan_source=session.plan_source,
            session_closed=session.closed,
        )
        if prepared.status == REJECTED:
            first = prepared.diagnostics[0] if prepared.diagnostics else {}
            return _checkpoint_fail(
                str(first.get("code", "rejected")),
                str(first.get("message", "无法建立检查点")),
                diagnostics=[dict(one) for one in prepared.diagnostics])

        if prepared.status == NO_NEW_MATCHES:
            # **可缓存回执，但不造检查点、不推进 seq**
            # **R208-SOURCE01**：`no_new_matches` 也要带**完整来源**
            # （原来只给 sessionId/revision/flows，丢了 matchId 与 authorDigest，
            #  页面没法比较来源）。
            reply = {
                "protocolVersion": PROTOCOL_VERSION,
                "ok": True,
                "stage": "session_region_checkpoint",
                "status": "no_new_matches",
                "sessionId": session.session_id,
                "matchId": prepared.match_id or session.match_id,
                "authorDigest": prepared.author_digest or session.author_digest,
                "checkpoint": None,
                # 这条命令的**冻结序号**：不造检查点所以不改 seq
                "seq": session.checkpoint_seq,
                "revision": prepared.revision,
                "flowStates": dict(prepared.flow_states),
                "flowInstances": dict(prepared.flow_instances),
                "diagnostics": [],
            }
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
            return reply

        # ---- ④ 构造新的检查点与登记，**一次性安装** ----
        next_seq = session.checkpoint_seq + 1
        checkpoint_id = f"ck-{session.session_id}-{next_seq}"
        checkpoint = RegionCheckpoint(
            protocol_version=CHECKPOINT_PROTOCOL_VERSION,
            checkpoint_id=checkpoint_id,
            seq=next_seq,
            session_id=session.session_id,
            match_id=prepared.match_id or session.match_id,
            author_digest=prepared.author_digest or session.author_digest,
            revision=prepared.revision,
            flow_states=prepared.flow_states,
            flow_instances=prepared.flow_instances,
            record_order=prepared.record_order,
            entries=prepared.entries,
            candidates=prepared.candidates,
            players=tuple(session.runtime.state.players),
            round_instances=tuple(_round_instances(session.runtime).items()),
            flow_lifetimes=tuple((flow.definition, flow.instance)
                                 for flow in session.runtime._flow_controls.active) or None,
        )
        payload = checkpoint_to_json(checkpoint)
        reply = {
            "protocolVersion": PROTOCOL_VERSION,
            "ok": True,
            "stage": "session_region_checkpoint",
            "status": "frozen",
            "sessionId": session.session_id,
            "matchId": checkpoint.match_id,
            "authorDigest": checkpoint.author_digest,
            "checkpoint": payload,
            # 这次冻结分配的序号
            "seq": next_seq,
            "revision": checkpoint.revision,
            "flowStates": dict(prepared.flow_states),
            "flowInstances": dict(prepared.flow_instances),
            "diagnostics": [],
        }

        # 安装：seq / keys / checkpoints / 回执 —— 全在这一次写入
        # **R208-INSTALL01**：这里存的是**完整内部值**（含候选的 `plan`、
        # 精确实例与两段调用 ID），86 才能拿到冻结计划。
        session.checkpoint_seq = next_seq
        for one in prepared.entries:
            session.registered_keys.add(one.key)
        session.checkpoints[checkpoint_id] = checkpoint
        session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        # **不改 runtime.revision**（PLAN：状态机安装只改会话登记）
        return reply

    # ---- 86 第 3 步：裁决一次（幂等）---------------------------------

    @region_commit.journalled
    def arbitrate_region_checkpoint(self, session_id: str, command_id: str,
                                    checkpoint_id: str = "") -> dict[str, Any]:
        """对一个**已冻结**的检查点做一次裁决，并把获选事项**装入**端口（幂等）。

        纪律（PLAN 第 3 步）：

        - **先校验请求**（形状 → 会话 → 关闭门），再做业务校验；
        - 幂等按 **`commandId` + 规范 operation/args** 查**完整会话期缓存**：
          同 id 同内容 → 返回**原深复制结果**（**不重复入队、不重复扣额**）；
          同 id 别内容 → `command_conflict`；
        - **同一冻结点重复裁决**（换 commandId）沿**已有记录**返回，不新增事项、
          不再扣额 —— 冻结点的裁决结果是**一次**；
        - 过期实例 / 另一会话的检查点 → 拒绝，**无新增事项、无扣额**；
        - 全部成功才安装：事项、额度账、随机结果、回执**一次写入**。
        """
        # ---- ① 形状 ----
        if not isinstance(session_id, str) or session_id == "":
            return _arbitration_fail("request",
                                    "sessionId must be a non-empty string")
        if not isinstance(command_id, str) or command_id == "":
            return _arbitration_fail("request",
                                    "commandId must be a non-empty string")
        if not isinstance(checkpoint_id, str):
            return _arbitration_fail("request", "checkpointId must be a string")
        canonical = json.dumps(
            {"operation": "arbitrateRegionCheckpoint",
             "args": {"checkpointId": checkpoint_id}},
            ensure_ascii=False, sort_keys=True)

        session = self.sessions.get(session_id)
        if session is None:
            return _arbitration_fail("session", f"unknown session {session_id!r}")
        # ---- ② 幂等 ----
        cached = session.command_receipts.get(command_id)
        if cached is not None:
            body, reply = cached
            if body == canonical:
                return copy.deepcopy(reply)
            return _arbitration_fail(
                "command_conflict",
                f"commandId {command_id!r} was reused with different content")
        if session.closed:
            return _arbitration_fail("session", f"session {session_id!r} is closed")

        # ---- ③ 定位检查点（**必须属于本会话**）----
        if checkpoint_id == "":
            # 缺省取**最新**一个
            if not session.checkpoints:
                return _arbitration_fail(
                    "no_checkpoint", "还没有冻结任何检查点")
            checkpoint = session.checkpoints[max(session.checkpoints)]
        else:
            checkpoint = session.checkpoints.get(checkpoint_id)
            if checkpoint is None:
                return _arbitration_fail(
                    "unknown_checkpoint",
                    f"没有检查点 {checkpoint_id!r}（本会话已冻结 "
                    f"{sorted(session.checkpoints)}）")
        if getattr(checkpoint, "session_id", "") != session.session_id:
            return _arbitration_fail(
                "foreign_checkpoint",
                f"检查点属于会话 {getattr(checkpoint, 'session_id', '')!r}，"
                f"不是 {session.session_id!r}")

        # ---- ④ 同一冻结点**已经裁决过** → 沿已有记录 ----
        already = session.arbitrations.get(checkpoint.checkpoint_id)
        if already is not None:
            reply = copy.deepcopy(already)
            reply["requestId"] = command_id
            reply["replayed"] = True
            session.command_receipts[command_id] = (canonical,
                                                   copy.deepcopy(reply))
            return reply

        # ---- ⑤ 解析真实额度键（**缺来源在这就报**）----
        event_index = getattr(session.runtime.compiled, "eventIndex", None) or {}
        def owners(candidate):
            event = event_index.get(candidate.key[1], {})
            kind, _ = quota_resolution.owner_kinds(event.get("quota"))
            if kind == "actor" and candidate.actor_id:
                return (candidate.actor_id,)
            return ()

        resolutions, problems = quota_resolution.resolve_quotas(
            checkpoint=checkpoint, event_index=event_index, match_id=checkpoint.match_id,
            owner_of=owners, valid_players=checkpoint.players,
            flow_lifetimes=dict(checkpoint.flow_lifetimes) if checkpoint.flow_lifetimes else None,
            round_instances=dict(checkpoint.round_instances))
        if problems:
            return _arbitration_fail(
                "quota_source_missing", problems[0],
                diagnostics=[{"code": "quota_source_missing",
                              "message": one} for one in problems])

        # ---- ⑥ 纯裁决（**不写状态**）----
        draw_source = _draw_source(session)
        try:
            plan = quota_resolution.arbitrate(
                checkpoint=checkpoint, resolutions=resolutions,
                used=session.quota_used, draw_source=draw_source)
        except Exception as error:          # noqa: BLE001 - 交回定位原因
            return _arbitration_fail("arbitration_failed", str(error))

        # ---- ⑦ 构造要装入的事项（只取获选）----
        picked = [one for one in plan.items if one.status == "picked"]
        by_candidate = {one.candidate_id: one
                        for one in session.checkpoints[checkpoint.checkpoint_id]
                        .candidates}
        items = []
        for item in picked:
            candidate = by_candidate.get(item.candidate_id)
            if candidate is None:
                continue
            items.append(RegionEventItem(
                instance_id=_arbitrated_item_id(checkpoint, candidate),
                match_id=checkpoint.match_id,
                source_instance=candidate.source_instance,
                plan=candidate.plan, awarded=True))
        # ---- ⑧ **先建完整回执并确认可编码**（C277：不可编码就不能动账/队列）----
        #
        # 锁定版在**扣额并安装之后**才调 `plan_to_json`，缺函数就地抛错，
        # 队列与额度已经改了、却没有回执。这里把它提到**安装之前**。
        delta = quota_resolution.consumed_by(plan, resolutions)
        next_seq = session.arbitration_seq + 1
        expected_ids = [one.instance_id for one in items]
        reply = {
            "protocolVersion": PROTOCOL_VERSION,
            "ok": True,
            "stage": "session_region_arbitration",
            "status": "arbitrated",
            "sessionId": session.session_id,
            "matchId": checkpoint.match_id,
            "authorDigest": checkpoint.author_digest,
            "checkpointId": checkpoint.checkpoint_id,
            "arbitrationId": f"ab-{session.session_id}-{next_seq}",
            "seq": next_seq,
            "revision": session.runtime.revision,
            "arbitration": quota_resolution.plan_to_json(plan),
            # 真正入队的事项（**稳定 ID**，重试不增）
            "queued": expected_ids,
            "queue": region_event_install.queue_state(session.port),
            "consumed": [{"key": list(slot), "amount": amount}
                         for slot, amount in sorted(delta.items())],
            "diagnostics": [],
        }
        try:
            encoded = json.dumps(reply, ensure_ascii=False)
        except (TypeError, ValueError) as error:
            # **可编码性前置**：这一步失败时账与队列都还没动
            return _arbitration_fail(
                "receipt_not_encodable", f"回执无法编码：{error}")

        # ---- ⑨ 首次安装**前**核过期：端口 / 会话 / 比赛 / 摘要 / revision ----
        # C277：过期不扣额、不消耗随机、不追加。
        expired = _arbitration_expired(session, checkpoint)
        if expired is not None:
            stage, message = expired
            return _arbitration_fail(stage, message)

        # ---- ⑩ 一次性安装：事项 → 端口 → 额度 → 回执 ----
        added = region_event_install.append_items(session.port, items)
        if getattr(session.runtime.state, "movement_data", None):
            from rules_v1.runtime.board_movement import register_children
            register_children(session.runtime, [(by_candidate[p.candidate_id].key[0], event.instance_id)
                                                 for p, event in zip(picked, items)])
        for slot, amount in delta.items():
            session.quota_used[slot] = session.quota_used.get(slot, 0) + amount
        session.arbitration_seq = next_seq
        # 追加后让端口状态与 pending **一致**（C277：不能 pending 有项却 completed）
        region_event_install.sync_status(session.port)
        # **C280-3**：抽签与结果共同提交 —— 安装成功了才把副本的
        # 最终随机状态写回本局随机源；重放走原回执，不会到这。
        _commit_draw_state(session, draw_source)
        # 回执里的队列以**安装后**的真实值收尾
        reply["queued"] = list(added)
        reply["queue"] = region_event_install.queue_state(session.port)
        reply["revision"] = session.runtime.revision
        reply = json.loads(json.dumps(reply, ensure_ascii=False))
        session.arbitrations[checkpoint.checkpoint_id] = copy.deepcopy(reply)
        session.command_receipts[command_id] = (
            canonical, copy.deepcopy(reply))
        del encoded
        return reply

    # ---- 87：自动链调度 ------------------------------------------------

    SCHEDULE_WRITES = ("advance", "run", "resume", "step_event", "resume_advance", "step_payment")

    def _schedule_state(self, session: _Session) -> Any:
        """取（必要时建）本会话的调度状态。上限从**本局编译产物**读。"""
        state = getattr(session, "schedule", None)
        if state is None:
            state = region_scheduler.RegionSchedulerState(
                chain_id=f"chain-{session.session_id}",
                limit=region_scheduler.limit_of(session.runtime.compiled))
            session.schedule = state
        return state

    def view_region_schedule(self, session_id: str) -> dict[str, Any]:
        """**只读**看当前调度状态（不建链、不推进、不改任何东西）。"""
        session = self.sessions.get(session_id)
        if session is None:
            return _fail("session", f"unknown session id {session_id}")
        if session.closed:
            return _fail("session", "session is closed")
        state = getattr(session, "schedule", None)
        if state is None:
            # 还没推进过：只读地给一个"未开始"的视图，**不写回**会话
            probe = region_scheduler.RegionSchedulerState(
                chain_id=f"chain-{session_id}",
                limit=region_scheduler.limit_of(session.runtime.compiled))
            return {"ok": True, "protocolVersion": PROTOCOL_VERSION,
                    "schedule": region_scheduler.view_of(probe)}
        return {"ok": True, "protocolVersion": PROTOCOL_VERSION,
                "schedule": region_scheduler.view_of(state)}

    @region_commit.journalled
    def schedule_command(self, session_id: str, command_id: str,
                         operation: str) -> dict[str, Any]:
        """推进一个调度位置、运行、继续或单步一个完整事件。

        回执与普通命令**共用** `command_receipts`：同 id 同内容重放，
        同 id 异内容拒绝。内部冻结/裁决用**独立**的 `sched-…` commandId。
        """
        if not isinstance(session_id, str) or session_id == "":
            return _fail("request", "sessionId must be a non-empty string")
        if not isinstance(command_id, str) or command_id == "":
            return _fail("request", "commandId must be a non-empty string")
        if operation not in self.SCHEDULE_WRITES:
            return _fail("command",
                         f"unsupported schedule operation {operation!r}",
                         requestId=command_id)

        session = self.sessions.get(session_id)
        if session is None:
            return _fail("session", f"unknown session id {session_id}",
                         requestId=command_id)
        if session.closed:
            return _fail("session", "session is closed", requestId=command_id)
        if session.plan_source != "author":
            return _fail("command", "自动链只接来源为 author 的会话",
                         requestId=command_id)

        canonical = json.dumps({"operation": operation},
                               ensure_ascii=False, sort_keys=True)
        cached = session.command_receipts.get(command_id)
        if cached is not None:
            last_body, last_reply = cached
            if last_body != canonical:
                return _fail("command", "同一 commandId 的内容与之前不同",
                             requestId=command_id)
            replayed = copy.deepcopy(last_reply)
            replayed["requestId"] = command_id
            replayed["replayed"] = True
            return replayed

        state = self._schedule_state(session)
        self._queue_role_result(session)
        reply = self._run_schedule(session, state, operation, command_id)
        session.command_receipts[command_id] = (canonical,
                                                copy.deepcopy(reply))
        return reply

    def _queue_role_result(self, session):
        """A sealed private round schedules exactly one ordinary event for its live state."""
        runtime = session.runtime
        binding = runtime.input_binding or {}
        data = runtime.state.role_data
        if (not data or data.get("winner") or not runtime.input_sealed or not binding.get("collection")
                or data.get("nextState") != binding["stateId"]
                or binding["instanceId"] != runtime.flow_instance(binding["flowId"])
                or binding["roundId"] in data.get("settled", ())):
            return
        from rules_v1.runtime.role_rules import phase_for_input
        rule = phase_for_input(runtime, binding["flowId"], binding["collection"])
        if not rule or rule["stateId"] != binding["stateId"]:
            return
        if any(item.source_instance == binding["instanceId"] and item.plan.event_id == rule["eventId"]
               for item in session.port.items):
            return
        plan = build_saved_region_event_plan(runtime.compiled, rule["eventId"], allow_no_transition=True)
        item = RegionEventItem("role-" + binding["roundId"], runtime.state.match_id,
                               binding["instanceId"], plan)
        region_event_install.append_items(session.port, (item,))
        region_event_install.sync_status(session.port)
        schedule = self._schedule_state(session)
        if schedule.phase == region_scheduler.PHASE_QUIESCENT:
            schedule.begin_segment()

    def _run_schedule(self, session: _Session, state: Any,
                      operation: str, command_id: str) -> dict[str, Any]:
        """`run` 推到暂停/静止/错误；`advance` 只走一步。"""
        if operation in ("resume", "resume_advance"):
            if state.phase in (region_scheduler.PHASE_BUDGET_PAUSE,
                               region_scheduler.PHASE_BREAKPOINT):
                # **C285 / QA-EC87-BREAK01**：断点暂停后继续，**只放行当前
                # 那个事项一次** —— 必须把位置里的 id 传下去。
                # 原来这里无参调用，于是"继续"仍停在同一事项（revision 不动）。
                # 预算暂停不传（那是步数用尽，不是断点，没有要放行的事项）。
                release = None
                if (state.phase == region_scheduler.PHASE_BREAKPOINT
                        and isinstance(state.next_position, dict)
                        and state.next_position.get("kind") == "execute"):
                    candidate_id = state.next_position.get("id")
                    if candidate_id:
                        release = str(candidate_id)
                state.begin_segment(release_item_id=release)
            elif state.phase == region_scheduler.PHASE_QUIESCENT:
                return {"ok": True, "protocolVersion": PROTOCOL_VERSION,
                        "requestId": command_id,
                        "schedule": region_scheduler.view_of(state),
                        "message": "没有待处理事项"}
            elif state.phase == region_scheduler.PHASE_ERROR:
                return _fail("runtime", str(state.stop_reason),
                             requestId=command_id)

        single = operation in ("step_event", "step_payment")
        if single and state.phase == region_scheduler.PHASE_ERROR:
            return _fail("runtime", str(state.stop_reason), requestId=command_id)
        if single and state.phase == region_scheduler.PHASE_BUDGET_PAUSE:
            state.begin_segment()
        attempted = state.attempted
        rounds = 1 if operation in ("advance", "resume_advance") else 10_000
        view = region_scheduler.view_of(state)
        for _ in range(rounds):
            view = region_scheduler.advance_region_schedule(self, session, state,
                pause_after_payment=operation == "step_payment")
            if view.get("stopReason") == "payment-committed":
                break
            if operation == "advance" or (single and state.attempted > attempted):
                break
            if single and state.phase == region_scheduler.PHASE_BREAKPOINT:
                position = state.next_position or {}
                if position.get("kind") == "execute":
                    state.released.add(position["id"])
                    state.phase, state.stop_reason = region_scheduler.PHASE_READY, None
                    continue
            if view["phase"] != region_scheduler.PHASE_READY:
                break
        # **87**：调度回执必须带**局面快照** —— 作者点「走一步」要能直接看到
        # 「这一步让局面变了什么」。不带的后果实测过：状态区显示
        # 「本次运行前后没有变化」，等于把"单步后的游戏变化"这件事弄丢了。
        # 复用既有 `_snapshot`，与单步/连续走**同一条**构造，不另造一份。
        reply = self._snapshot(session, command_id, [], include_trace=True)
        reply["schedule"] = view
        # 调度相关的**真实**计数（`_snapshot` 已有 pending/active，这里不重复造）
        if view["phase"] == region_scheduler.PHASE_ERROR:
            reply["ok"] = False
            reply["stage"] = "runtime"
            reply["error"] = view["stopReason"]
        return reply

    def view_region_checkpoint(self, session_id: str,
                               checkpoint_id: str = "") -> dict[str, Any]:
        """查看本会话**已冻结**的检查点（只读）。

        - `checkpoint_id == ""` → **列表**（这是 Manager 的内部列表入口）；
        - 只取**本会话**的检查点：拿旧 id 到新会话查不到（身份隔离）；
        - 已关闭会话沿现有关闭门拒绝。

        **R210-REQUEST01**：显式 `null`/空串/非字符串的**拒绝在 worker 分派前**做 ——
        本方法保留空串=列表这一内部约定，请求侧由 worker 按字段是否存在区分。
        """
        if not isinstance(session_id, str) or session_id == "":
            return _checkpoint_fail("request", "sessionId must be a non-empty string")
        session = self.sessions.get(session_id)
        if session is None:
            return _checkpoint_fail("session", f"unknown session {session_id!r}")
        if session.closed:
            return _checkpoint_fail("session", f"session {session_id!r} is closed")

        if checkpoint_id == "":
            # **R208-INSTALL01**：列表也从**完整内部值**生成，不依赖另一份字典
            listing = []
            for stored in session.checkpoints.values():
                view = checkpoint_to_json(stored)          # 每次新对象
                listing.append({
                    "checkpointId": view["checkpointId"],
                    "seq": view["seq"],
                    "revision": view["revision"],
                    "candidateCount": len(view.get("candidates") or ()),
                    "entryCount": len(view.get("entries") or ()),
                })
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "ok": True,
                "stage": "session_region_checkpoint_view",
                "sessionId": session.session_id,
                "checkpoints": listing,
                "diagnostics": [],
            }
        if not isinstance(checkpoint_id, str):
            return _checkpoint_fail("request", "checkpointId must be a string")
        stored = session.checkpoints.get(checkpoint_id)
        if stored is None:
            return _checkpoint_fail(
                "unknown_checkpoint",
                f"session {session_id!r} has no checkpoint {checkpoint_id!r}")
        # **每次从内部值重新生成公开 JSON** —— 消费者改返回值不会反写，
        # 而且**内部计划始终完好**（R208-INSTALL01）。
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "ok": True,
            "stage": "session_region_checkpoint_view",
            "sessionId": session.session_id,
            "matchId": stored.match_id,
            "authorDigest": stored.author_digest,
            "seq": stored.seq,
            "checkpoint": checkpoint_to_json(stored),
            "diagnostics": [],
        }

    # ---- command ----------------------------------------------------

    @region_commit.journalled
    def command(self, session_id: str, command_id: str,
                operation: str, args: Mapping[str, Any] | None = None
                ) -> dict[str, Any]:
        """执行一条会话命令；**每会话只缓存上一条命令**。

        R175-SHAPE01：**直接调用入口也要核形状** —— `sessionId` 字符串、
        `commandId` 非空字符串、`args` 是对象（缺省允许 `{}`），
        **然后才**规范化与查缓存。**拒绝时不改断点/状态/缓存**。
        """
        # 形状先行（这些不依赖会话是否存在）
        if not isinstance(session_id, str) or session_id == "":
            return _fail("request", "sessionId must be a non-empty string")
        if not isinstance(command_id, str) or command_id == "":
            return _fail("request", "commandId must be a non-empty string")
        if args is None:
            args = {}
        if not isinstance(args, Mapping):
            return _fail("request", "args must be an object")
        if operation not in OPERATIONS:
            return _fail("command", f"unsupported operation {operation!r}",
                         requestId=command_id)

        session = self.sessions.get(session_id)
        if session is None:
            return _fail("session", f"unknown session id {session_id}",
                         requestId=command_id)

        # 幂等：同 id 同内容 → 返回缓存；同 id 不同内容 → 拒绝
        canonical = json.dumps({"operation": operation,
                                "args": dict(args or {})},
                               ensure_ascii=False, sort_keys=True)
        durable = session.journal and operation in ("step", "run", "breakpoints")
        if durable and command_id in session.command_receipts:
            previous, saved = session.command_receipts[command_id]
            if previous != canonical:
                return _fail("command_conflict", "同一命令编号的内容已改变")
            return copy.deepcopy(saved)
        if session.last_command is not None:
            last_id, last_body = session.last_command
            if last_id == command_id:
                if last_body == canonical and session.last_reply is not None:
                    return copy.deepcopy(session.last_reply)
                return _fail("command",
                             f"commandId {command_id} was reused with different content",
                             requestId=command_id)

        if session.closed:
            return _fail("session", "session is closed", requestId=command_id)

        reply = self._run_operation(session, command_id, operation,
                                    dict(args or {}))
        session.last_command = (command_id, canonical)
        session.last_reply = copy.deepcopy(reply)
        if durable:
            session.command_receipts[command_id] = (canonical, copy.deepcopy(reply))
        return reply

    # ================= 309 · 同设备双人试玩 =================

    def start_local_play(self, session_id: str,
                         first_seat: str = "") -> dict[str, Any]:
        """作者开局：登记席位、轮身份、阶段、**第一个不透明句柄**。

        `first_seat` 空 = 从**本局待提交玩家**里取第一位（支持乙先手）。
        """
        session = self.sessions.get(session_id)
        if session is None:
            return {"ok": False, "error": "没有这个会话"}
        if session.closed:
            return {"ok": False, "error": "会话已关闭"}
        for region in session.runtime.state.regions.values():
            if any(audience != "public" for audience in region.policy.visibility.values()):
                return {"ok": False, "stage": "round",
                        "error": "本局设有受限可见区域，当前同设备试玩尚未支持按人隐藏。"}
        self._ensure_round_bound(session)
        waiting = self._waiting_block(session)
        players = [str(one) for one in (waiting.get("players") or ())]
        if not players:
            return {"ok": False,
                    "error": "当前不是选牌阶段，没法开同设备试玩"}
        round_id = str(waiting.get("roundId") or "")
        if round_id == "":
            return {"ok": False, "error": "拿不到当前轮身份"}
        seat = str(first_seat or "")
        if seat != "" and seat not in players:
            return {"ok": False, "error": f"座位 {seat} 不在本局待提交玩家内"}
        if seat == "":
            submitted = set(waiting.get("submitted") or ())
            pending = [one for one in players if one not in submitted]
            seat = (pending[0] if pending else players[0])
        play = _local_play.new_play(
            players, seat, round_id,
            int(waiting.get("roundGeneration") or 1))
        session.local_play = play
        return {
            "ok": True,
            "playHandle": play.handle,
            "seat": play.seat,
            "phase": play.public_phase,
            "progress": play.progress(),
            "players": players,
        }

    def local_player_command(self, play_handle: str, request_id: str,
                             operation: str,
                             args: Mapping[str, Any] | None = None
                             ) -> dict[str, Any]:
        """玩家路由：`view | take | submit`。

        **只**返回契约 `replyFields` 里的东西（`local_player._reply` 负责裁剪）——
        玩家页面拿到的不是 `_snapshot`，也不含 `sessionId`。
        """
        args = dict(args or {})
        found = None
        for session in self.sessions.values():
            play = getattr(session, "local_play", None)
            if play is not None and play.handle and play.handle == play_handle:
                found = session
                break
        if found is None:
            return {"ok": False, "error": "这个交接已失效（设备已交给下一位）",
                    "errorCode": "staleHandle"}
        session = found
        play = session.local_play

        if operation == "view":
            return self._local_view(session, play, play_handle)
        if operation == "take":
            try:
                reply = _local_play.take_reply(play, play_handle)
            except _local_play.LocalPlayError as error:
                return {"ok": False, "error": error.reason,
                        "errorCode": error.code}
            reply["ok"] = True
            return reply
        if operation == "passResult":
            # **契约 v1.1**：看完自己的结论后移交设备（服务端换句柄）
            try:
                reply = _local_play.pass_result_reply(play, play_handle)
            except _local_play.LocalPlayError as error:
                return {"ok": False, "error": error.reason,
                        "errorCode": error.code}
            # 两人都看完：**有新一轮就取实际 waiting 的新轮**，否则 closed
            self._local_after_all_passed(session, play)
            reply["ok"] = True
            reply["phase"] = play.public_phase
            reply["seat"] = play.seat
            reply["nextHandle"] = play.handle
            # **C310 / QA-LOCALPLAY-END01②**：`progress` 也要按**推进后**重算。
            #
            # 原来只更新了 `phase`/`seat`/`nextHandle`，`progress` 还是
            # `pass_result_reply` 里**推进前**算的那份 —— 于是回环新轮的
            # 最后那次 `passResult` 会带**旧进度 2/2**，要等下一次 `view` 才变 0/2。
            # 同一个回复里"已经是新一轮、进度却还是上一轮"，作者会以为没换轮。
            reply["progress"] = play.progress()
            if play.phase == "choose":
                reply["roundId"] = play.round_id
                reply["roundGeneration"] = play.round_generation
            return reply
        if operation == "submit":
            return self._local_submit(session, play, play_handle,
                                      str(request_id or ""), args)
        return {"ok": False, "error": f"不认识的玩家操作 {operation}",
                "errorCode": "unknownOperation"}

    def _local_view(self, session: _Session, play: Any,
                    play_handle: str) -> dict[str, Any]:
        """按阶段取**本席位**要看的东西；交给 `local_player` 裁剪。"""
        choices: list[str] = []
        if play.phase == "choose" and play.taken:
            try:
                choices = [str(one) for one in
                           session.runtime.card_choices_for(play.seat)]
            except Exception:                     # noqa: BLE001 - 拿不到给空
                choices = []
        rows: list[dict[str, Any]] = []
        if play.phase == "result":
            rows = self._local_result_rows(session, play.seat)
        try:
            reply = _local_play.view_reply(play, play_handle,
                                           choices=choices, result_rows=rows)
        except _local_play.LocalPlayError as error:
            return {"ok": False, "error": error.reason, "errorCode": error.code}
        reply["ok"] = True
        return reply

    def _local_result_rows(self, session: _Session,
                           seat: str) -> list[dict[str, Any]]:
        """从**已提交的 result** 取行（**不读实时余额**，与作者预览同一条判据）。"""
        result = None
        for record in reversed(list(session.settled.values())):
            if record.get("resultCommitted"):
                result = record
                break
        if result is None:
            return []
        rows, _mode = _local_play.build_result_rows(
            self._local_result_fields(session), result, seat)
        return rows

    @staticmethod
    def _local_result_fields(session: _Session) -> list[dict[str, Any]]:
        """工程里的 `resultViews`（原样交给 `build_result_rows` 判 kind/字段）。

        来源是 `open` 时存下的**工程原文** —— 编译产物里没有 `resultViews`。
        """
        document = getattr(session, "document", None)
        views = document.get("resultViews") if isinstance(document, Mapping) else None
        if isinstance(views, list):
            return [dict(one) for one in views if isinstance(one, Mapping)]
        return []

    def _local_after_all_passed(self, session: _Session, play: Any) -> None:
        """两人都看完结果之后：**有新一轮就换到新轮**，终局就 `closed`。

        PLAN：「两人看完，若宿主已开下一轮，从**实际 waiting** 取新 roundId／generation
        并交给待提交者；若已终局返回 closed。」

        **不猜**：新轮身份一律从 `_waiting_block` 现读（那是唯一权威来源）。
        """
        if play.phase != "result":
            return
        if len(play.result_viewed) < len(play.seats):
            return
        # **必须有"真的还有一轮"才算下一轮** —— 不能只看 `roundId` 非空：
        # 终局工程里 `input_binding`/`input_round` 仍是**旧的已封存轮**
        # （实测 `complete: True, sealed: True`），而 `_has_open_round` 已经是 `False`。
        # 只看 `roundId` 会把"结束了的局"误判成"还有下一轮"（实测 phases 成了
        # ['handoff','handoff'] 而不是 closed）。
        host_lifecycle = str(getattr(
            getattr(getattr(session.runtime, "host", None), "lifecycle", None),
            "lifecycle", "") or "")
        self._ensure_round_bound(session)
        waiting = self._waiting_block(session)
        round_id = str(waiting.get("roundId") or "")
        players = [str(one) for one in (waiting.get("players") or ())]
        has_next = (host_lifecycle in ("", "active")
                    and self._has_open_round(session)
                    and not bool(waiting.get("sealed"))
                    and round_id != "" and bool(players))
        if has_next:
            submitted = set(waiting.get("submitted") or ())
            pending = [one for one in players if one not in submitted]
            play.seats = players
            play.submitted = [one for one in players if one in submitted]
            play.round_id = round_id
            play.round_generation = int(waiting.get("roundGeneration") or 1)
            play.compared = bool(submitted)
            play.result_viewed = []
            play.phase = "choose"
            _local_play._issue(play, (pending[0] if pending else players[0]))
            return
        # 终局
        play.phase = "closed"
        play.closed = True
        play.handle = ""
        play.handle_seat = ""

    def _local_submit(self, session: _Session, play: Any, play_handle: str,
                      request_id: str, args: Mapping[str, Any]
                      ) -> dict[str, Any]:
        """提交：**席位由宿主决定**；最后一人交完后**只比较一次**。"""
        card_id = str(args.get("cardId") or "")
        try:
            owner = _local_play.submit_reply(
                play, play_handle, card_id,
                str(args.get("roundId") or ""),
                args.get("roundGeneration"))
        except _local_play.LocalPlayError as error:
            return {"ok": False, "error": error.reason, "errorCode": error.code}

        session_id = session.session_id
        flow_id = str((getattr(session.runtime, "input_binding", None) or {})
                      .get("flowId") or "")
        # **命令 ID 必须唯一标识这一次提交** —— 只带客户端的 `request_id` 会撞：
        # `command()` 的幂等校验对"同 ID 不同内容"是**拒绝**，于是第二个人
        # 用同一个号提交就被判成 "reused with different content"（实测）。
        # 把座位、轮身份都编进去，才是这一次提交的真正身份。
        command_id = (f"local-{owner}-{play.round_id}-{play.round_generation}"
                      f"-{request_id}")
        outcome = self.command(session_id, command_id,
                               "submitCardChoice", {
                                   "flowId": flow_id,
                                   "player": owner,
                                   "cardId": card_id,
                                   "roundId": play.round_id,
                                   "roundGeneration": play.round_generation,
                               })
        receipt = outcome.get("inputReceipt") or {}
        if (not outcome.get("ok")
                or str(receipt.get("status") or "") != "accepted"):
            reason = str(receipt.get("reason") or outcome.get("error")
                         or "未受理")
            return {"ok": False, "error": reason, "errorCode": "notAccepted",
                    "phase": play.public_phase, "seat": play.seat,
                    "progress": play.progress()}
        _local_play.record_submit(play, owner)

        compared_now = False
        if not play.pending() and not play.compared:
            play.compared = True
            compared_now = True
            self.command(
                session_id,
                f"local-cmp-{play.round_id}-{play.round_generation}-{request_id}",
                "chooseAndCompare", {
                             "flowId": flow_id,
                             "roundId": play.round_id,
                             "roundGeneration": play.round_generation,
                         })
        _local_play.rotate_after_submit(play)

        reply: dict[str, Any] = {
            "ok": True,
            "phase": play.public_phase,
            "seat": play.seat,
            "progress": play.progress(),
            "nextHandle": play.handle,
            "compared": compared_now,
        }
        if play.phase == "choose":
            reply["roundId"] = play.round_id
            reply["roundGeneration"] = play.round_generation
        return reply

    def _ensure_round_bound(self, session: _Session) -> None:
        """按**当前状态**重新绑定输入轮（幂等）。

        **C302 / QA-SETTLE-ELIG01**：`bind_input_round` 的唯一调用点是
        `advance_by_config`，而跳转走 `enter_state` —— 于是回到声明态之后
        `input_round` 还停在**旧实例**那一轮（且已封存）。第二轮因此：
        提交被当重复、比较直接回旧结论，实得 1 而非 2。

        这里在取轮之前补一次绑定。它本身幂等：同一 (实例, 状态) 返回同一轮，
        换了实例才建新轮 —— 所以不会把"同一轮"打散。
        """
        runtime = session.runtime
        compiled = runtime.compiled
        flow_index = getattr(compiled, "flowIndex", None) or {}
        for flow_id, state_id in (runtime.flow_states or {}).items():
            if not state_id:
                continue
            # **只绑声明了输入轮的那个 flow**。
            #
            # `bind_input_round` 在"当前状态没有声明"时会**清掉** `input_round`
            # （既有语义）。多流程工程里遍历到没有声明的流程，就会把别的流程
            # 刚绑好的轮清掉 —— 实测 `waiting` 变成 `{}`。
            flow = flow_index.get(flow_id)
            if not isinstance(flow, Mapping):
                continue
            declared = any(
                isinstance(round_decl, Mapping)
                and str(round_decl.get("stateId") or "") == str(state_id)
                for round_decl in (flow.get("inputRounds") or []))
            if not declared:
                continue
            try:
                runtime.bind_input_round(flow_id)
            except BusinessFailure:
                # 声明形状问题由后续路径报具名错，不在这里吞成"无轮"
                continue

    def _waiting_block(self, session: _Session) -> dict[str, Any]:
        """当前轮的身份与已交情况。

        **C302**：先按**当前状态**补一次 `bind_input_round`（幂等）——
        跳转走 `enter_state`，不会自动重绑，于是回到声明态之后 `input_round`
        还停在**旧实例**那一轮（且已封存），第二轮就打不了。

        放在这里而不是各个调用点：`_waiting_block` 是所有"返回轮身份"的
        **唯一构造者**（5 处调用），一处覆盖全部 —— 这正是 R367 我只改
        `status` 一处留下的漏洞。
        """
        self._ensure_round_bound(session)
        """当前处在哪个选牌轮、轮到谁、谁交了 —— 页面就用这一块。"""
        runtime = session.runtime
        round_object = getattr(runtime, "input_round", None)
        if round_object is None:
            return {}
        binding = getattr(runtime, "input_binding", None) or {}
        players = [str(one) for one in (binding.get("participantRefs") or ())]
        # **不能**用 result()["responses"]：它给**未提交**的参与者填 default，
        # 于是"谁交了"会被读成"全都交了"。要读**原始** responses。
        responses = dict(getattr(round_object, "responses", None) or {})
        submitted = [one for one in players if one in responses]
        from rules_v1.runtime.penalty_rules import active_rule

        penalty = active_rule(runtime, binding.get("flowId"))
        penalty_state = {}
        if penalty is not None:
            item_id = "penalty-" + round_object.round_id
            penalty_state = {
                "penalty": True,
                "penaltyRetry": any(row.instance_id == item_id and row.segment_status == "result_error"
                                    for row in session.port.trace),
            }
        return {
            **penalty_state,
            "flowId": str(binding.get("flowId") or ""),
            "stateId": str(binding.get("stateId") or ""),
            "roundId": str(getattr(round_object, "round_id", "") or ""),
            # **88 / PLAN**：页面要用**当前代次**构造 InputRequest，缺了就只能瞎猜
            "roundGeneration": getattr(round_object, "view_generation", None),
            "players": players,
            "submitted": submitted,
            "waitingFor": [one for one in players if one not in responses],
            "complete": bool(round_object.is_complete()),
            "sealed": bool(getattr(runtime, "input_sealed", False)),
        }

    @staticmethod
    def _score_regions(compiled: Any) -> set[str]:
        """作者配置的**计分区域**：`Z.ADJUST` 且参数键是 `score` 的接收区域。

        只从方法绑定读（配置的真相），不猜"余额里有什么"。
        """
        out: set[str] = set()
        for binding in (getattr(compiled, "methodBindings", None) or ()):
            if not isinstance(binding, Mapping):
                continue
            method = binding.get("methodBinding")
            if not isinstance(method, Mapping):
                continue
            if str(method.get("methodId") or "") != "Z.ADJUST":
                continue
            params = binding.get("parameters")
            keys = []
            if isinstance(params, list):
                for entry in params:
                    if isinstance(entry, Mapping) and "key" in entry:
                        keys.append(str(entry.get("key")))
            elif isinstance(params, Mapping):
                if "key" in params:
                    keys.append(str(params.get("key")))
            if "score" not in keys:
                continue
            receiver = binding.get("receiverBinding")
            if isinstance(receiver, Mapping):
                instance = str(receiver.get("instanceId") or "")
                if instance:
                    out.add(instance)
        return out

    @staticmethod
    def _has_open_round(session: _Session) -> bool:
        """当前活跃状态是否声明了输入轮（决定 `status` 要不要给轮身份）。"""
        runtime = session.runtime
        compiled = runtime.compiled
        flow_index = getattr(compiled, "flowIndex", None) or {}
        for flow_id, state_id in (runtime.flow_states or {}).items():
            flow = flow_index.get(flow_id)
            if not isinstance(flow, Mapping):
                continue
            for round_decl in (flow.get("inputRounds") or []):
                if not isinstance(round_decl, Mapping):
                    continue
                if str(round_decl.get("stateId") or "") == str(state_id):
                    return True
        return False

    def _segment_committed(self, session: _Session, event_id: str,
                           segment: str) -> bool:
        """某事件的某段**是否已提交**（订阅触发只看这个）。

        来源是 `runtime.region_records` —— 真实提交记录，不是"配置里写了"。
        """
        # ① 调试端口写的真实记录（带 record_context 时才有）
        for record in getattr(session.runtime, "region_records", ()) or ():
            payload = record_to_json(record)
            if str(payload.get("eventId") or "") != event_id:
                continue
            if str(payload.get("segment") or "") != segment:
                continue
            if payload.get("committed") is False:
                continue
            return True
        # ② 会话自己记的段提交（结算段成功后写入）
        #
        # 会话路径不写 `region_records`（实测 0 条），所以只看 ① 会让
        # "订阅已提交的段"**永远为假** —— 安全但功能不全。
        return (event_id, segment) in session.committed_segments

    def _settle_eligible_events(self, session: _Session, flow_id: str,
                                state_id: str,
                                exclude: str) -> tuple[list[str], list[str]]:
        """按**真实**流程/实例状态/触发/条件取合格的结算事件。

        返回 `(获选事件 id, 落选原因)` —— 落选原因要能说清"为什么没跑"，
        否则作者只会看到"没结算"而不知道为什么。
        """
        runtime = session.runtime
        compiled = runtime.compiled
        index = getattr(compiled, "eventIndex", None) or {}
        instance = runtime.flow_instance(flow_id) if hasattr(
            runtime, "flow_instance") else ""
        if not instance:
            return [], [f"{flow_id} 没有活动实例"]

        eligible: list[tuple[int, str]] = []
        skipped: list[str] = []
        for event_id, event in index.items():
            if not isinstance(event, Mapping):
                continue
            event_id = str(event_id)
            if event_id == exclude:
                continue
            # ① **流程**：必须是拿到出口的那个流程
            if str(event.get("flowId") or "") != flow_id:
                continue
            binding = event.get("binding")
            if not isinstance(binding, Mapping):
                continue
            if str(binding.get("state") or "") != state_id:
                continue
            segments = event.get("segments")
            if not isinstance(segments, Mapping):
                continue
            payment = list(segments.get("paymentInvocationIds") or [])
            result = list(segments.get("resultInvocationIds") or [])
            if not payment and not result:
                continue

            # ② **触发**：订阅某事件某段已提交 → 必须有真实提交记录
            trigger = event.get("trigger")
            if isinstance(trigger, Mapping):
                kind = str(trigger.get("kind") or "")
                source_id = str(trigger.get("eventId") or "")
                segment = str(trigger.get("segment") or "")
                if kind != "region_segment_committed":
                    skipped.append(
                        f"{event_id}：trigger.kind={kind!r} 不是"
                        " region_segment_committed")
                    continue
                if not self._segment_committed(session, source_id, segment):
                    # **C300 的那一条**：没有提交记录就不许执行
                    skipped.append(
                        f"{event_id}：在等待 {source_id} 的 {segment} 段提交，"
                        "该段从未提交")
                    continue

            # ③ **条件**：声明了才求值（样例的结算事件**没有** condition）
            #
            # 求值走 `run_event_batch` 同一条路：`evaluate_exits(graph, Snapshot)`。
            # 我先前写成 `runtime.evaluate_event_condition(...)` —— **那个方法不存在**，
            # 又一次凭印象造名字。这里改用真实入口。
            condition = event.get("condition")
            if isinstance(condition, Mapping):
                graph_payload = condition.get("graph")
                if not isinstance(graph_payload, Mapping):
                    skipped.append(f"{event_id}：condition 不是图")
                    continue
                try:
                    graph = expression_model.from_dict(dict(graph_payload))
                except Exception as error:                    # noqa: BLE001
                    skipped.append(f"{event_id}：condition 形状不合法（{error}）")
                    continue
                snapshot = Snapshot(
                    values=runtime.materialize_selected_cards(
                        runtime.condition_values()))
                try:
                    outcome = evaluate_exits(graph, snapshot)
                except BusinessFailure as failure:
                    skipped.append(f"{event_id}：条件求值失败（{failure}）")
                    continue
                if getattr(outcome, "kind", "") != "candidate":
                    skipped.append(
                        f"{event_id}：条件未形成候选（{getattr(outcome, 'kind', '')}）")
                    continue

            # ④ **竞争**：priority 大的先；同优先级按事件 id 稳定排序。
            #
            # **QA-SETTLE-ELIG01**：**订阅事件排在最后** —— 它等的是别的事件提交，
            # 靠 priority 抢在前面就把"等"变成了"抢"（实测：订阅者 priority 9
            # 抢在 settle-win 之前，于是源事件根本没跑、分数为 0）。
            priority = event.get("priority")
            weight = -int(priority) if isinstance(priority, int) else -5
            waits = 1 if isinstance(event.get("trigger"), Mapping) else 0
            eligible.append((waits, weight, event_id))

        eligible.sort()
        winners = [one for _waits, _weight, one in eligible]
        return winners, skipped

    def _settle_after_compare(self, session: _Session, flow_id: str,
                              state_id: str,
                              exclude: str) -> dict[str, Any]:
        """比较出结果后，只对**获选**的作者事件结算一次（执行单第 2 步）。

        **QA-SETTLE-ELIG01**：这里原来只判「状态名相同」，于是
        "订阅 settle-loss 支付提交"的事件在**没有该提交记录**时也被执行。
        现在沿四个维度判：流程 / 触发（已提交记录）/ 条件 / 竞争。
        """
        runtime = session.runtime
        if flow_id == "" or state_id == "":
            return {"skipped": "本局没有活动状态"}

        done = getattr(session, "settled", None)
        if done is None:
            done = {}
            session.settled = done
        committed = session.committed_segments

        settled_rounds: list[dict[str, Any]] = []
        reasons: list[str] = []
        last_best = ""
        # **分轮**：订阅是"等别的事件提交之后"，同批竞争会形成循环依赖。
        # 每轮跑一个（同轮内按 priority 竞争），跑完重新判资格；上限防死循环。
        #
        # **QA-SETTLE-ELIG01**：每轮都要**重算当前状态** —— 上一轮可能跳转了
        # （例如作者配 `win→choose`）。沿旧状态挑，就会把只绑 `win` 的订阅
        # 在已经 `choose` 之后又选中一次，**多加分**。
        for _round in range(8):
            flow_id = next(iter(runtime.flow_states), flow_id)
            state_id = str(runtime.flow_states.get(flow_id) or "")
            # **C302**：实例身份随状态一起重算 —— 幂等键要用它
            instance = str(runtime.flow_instance(flow_id) or "")
            if flow_id == "" or state_id == "":
                break
            eligible, skipped = self._settle_eligible_events(
                session, flow_id, state_id, exclude)
            reasons = skipped
            # 已结算过的不再重复跑
            fresh: list[str] = []
            for candidate_id in eligible:
                # **C302 / QA-SETTLE-ELIG01**：幂等键含**实例身份**。
                # 原来只有 match|flow|state|event —— 同局再次进入同一状态
                # （新实例 main#4）会被当成"已结算"而跳过，实得 1 而非 2。
                key = (f"{runtime.state.match_id}|{flow_id}"
                       f"|{instance}|{state_id}|{candidate_id}")
                if key not in done:
                    fresh.append(candidate_id)
            if not fresh:
                break
            best = fresh[0]
            # **C302**：**同一个事件连续两轮被选中 = 成环**，停。
            #
            # 幂等键含实例后暴露：配置"跳回自己所在状态"的事件每轮实例都变，
            # 每轮都被当成"新的一次"→ 实测跑了 7 次（`tableB: 7`）。
            # 合法的"换状态再换回来"（win→choose→win）中间夹了别的选择，
            # 不会连续两轮都选中同一个事件，所以不受影响。
            if best == last_best:
                break
            last_best = best
            key = (f"{runtime.state.match_id}|{flow_id}"
                   f"|{instance}|{state_id}|{best}")
            event = (getattr(runtime.compiled, "eventIndex", None)
                     or {}).get(best) or {}
            segments = event.get("segments") or {}
            plan = build_region_event_plan(
                runtime.compiled, best,
                list(segments.get("paymentInvocationIds") or []),
                list(segments.get("resultInvocationIds") or []))
            # **QA-SETTLE-ELIG01**：跳转要**带** `target_state`。
            # 原来为了"结算事件没有 target_state"一律不传，于是作者配了
            # `win→choose` 也**不会跳**，分数加了、状态停在 win，
            # 后续每轮又沿 win 挑事件 → 重复加分。
            # 只有"结束本局且没有目标状态"时才不传控制。
            end_call = getattr(plan, "match_end_call", None)
            control = None
            if str(getattr(plan, "target_state", "") or "") != "":
                control = RegionFlowControl(
                    flow_id=plan.flow_id,
                    source_instance=runtime.flow_instance(plan.flow_id) or "",
                    target_state=str(plan.target_state))
            outcome = execute_region_segments(
                runtime, plan.payment_calls, plan.result_calls,
                result_control=control,
                match_end_call=end_call)
            record = {
                "eventId": best,
                "status": outcome.status,
                "paymentCommitted": outcome.paymentCommitted,
                "resultCommitted": outcome.resultCommitted,
                "afterRevision": outcome.afterRevision,
            }
            if getattr(runtime, "card_cycle", None) and outcome.diagnostic:
                record["diagnostic"] = dict(outcome.diagnostic)
            # **C303 / QA-SETTLE-RESULT01**：**冻结这一刻**的出口与分数。
            #
            # 原来 `_snapshot` 从**实时状态**拼 `result` —— 于是第二轮成功或失败
            # 之后，第一轮那份旧结果被"跟着改"：分数变成现在的余额、出口变成
            # 现在的状态，而 `sourceEventId` 还写着第一轮的事件。三者互相矛盾。
            if record["resultCommitted"]:
                # **出口 = 进入结算时的状态**（事件绑在 `win` 就说明比较走到了 win）。
                #
                # 不能用 `runtime.flow_states` —— 那是**结算之后**的值：
                # `settle-win` 常配 `win→choose`，读到的会是 `choose`，
                # 于是"来源 settle-win + 出口 choose"又不一致了（实测踩过）。
                record["exit"] = str(state_id)
                frozen: dict[str, int] = {}
                regions_now = runtime.state.regions or {}
                for region_id in sorted(self._score_regions(
                        runtime.compiled) or set(regions_now)):
                    balances = getattr(regions_now.get(region_id),
                                       "balances", None)
                    frozen[str(region_id)] = (
                        int(balances.get("score") or 0)
                        if isinstance(balances, Mapping) else 0)
                record["scores"] = frozen
            done[key] = record
            # **记下已提交的段** —— 供"订阅某段已提交"的事件判定使用
            if record.get("resultCommitted"):
                committed.add((best, "result"))
            if record.get("paymentCommitted"):
                committed.add((best, "payment"))
            settled_rounds.append(record)
            if len(fresh) > 1:
                record["notSelected"] = fresh[1:]
            # 宿主已结束 → 后面不该再跑
            if str(getattr(getattr(runtime.host, "lifecycle", None),
                           "lifecycle", "")) not in ("", "active"):
                break

        if not settled_rounds:
            return {"skipped": f"状态 {flow_id}/{state_id} 没有合格的事件",
                    "reasons": reasons[:6]}
        reply: dict[str, Any] = {"settled": {
            one["eventId"]: one for one in settled_rounds}}
        if reasons:
            reply["reasons"] = reasons[:6]
        return reply

    def _settle_penalty_choice(self, session, request_id, rule, args):
        runtime = session.runtime
        waiting = self._waiting_block(session)
        identity = (waiting.get("roundId"), waiting.get("roundGeneration"))
        if not identity[0] or identity != (args.get("roundId"), args.get("roundGeneration")):
            return _fail("command", "选牌轮已经更新，请刷新", requestId=request_id)
        if not waiting["complete"] or waiting["sealed"]:
            return _fail("command", "请选择尚未结清的当前一轮", requestId=request_id)
        if session.port.queue.pending or session.port.queue.active:
            return _fail("command", "请先处理当前待办，再结清这次出牌", requestId=request_id)
        if not runtime.seal_input_round():
            return _fail("command", "有选牌已经失效，请重新选择", requestId=request_id)
        plan = build_saved_region_event_plan(runtime.compiled, rule["eventId"], allow_no_transition=True)
        item_id = "penalty-" + identity[0]
        item = RegionEventItem(instance_id=item_id, match_id=runtime.state.match_id,
                               source_instance=runtime.flow_instance(rule["flowId"]), plan=plan,
                               actor_id=rule["actor"])
        region_event_install.append_items(session.port, (item,))
        region_event_install.sync_status(session.port)
        schedule = self._schedule_state(session)
        if schedule.phase == region_scheduler.PHASE_QUIESCENT:
            schedule.begin_segment()
        reply = self._run_schedule(session, schedule, "step_event", request_id)
        reply["waiting"] = self._waiting_block(session)
        settled = next((row for row in reversed(runtime.state.penalty_history) if row["itemId"] == item_id), None)
        notice = next((row for row in reversed(session.port.trace) if row.instance_id == item_id), None)
        if settled is not None:
            reply["penaltyResult"] = {name: settled[name] for name in
                                      ("nextPlayer", "cardId", "color", "count", "victim")}
            if "skipped" in settled:
                reply["penaltyResult"]["skipped"] = settled["skipped"]
        elif notice is not None and notice.diagnostic:
            reply.update(ok=False, error=notice.diagnostic.get("reason"))
        return reply

    def _retry_penalty_choice(self, session, request_id, rule, args):
        waiting = self._waiting_block(session)
        if (not waiting.get("penaltyRetry") or waiting["roundId"] != args.get("roundId")
                or waiting["roundGeneration"] != args.get("roundGeneration")):
            return _fail("command", "只有当前出牌结果失败后才可重新选牌", requestId=request_id)
        runtime = session.runtime
        controls = runtime._flow_controls
        sequence = controls.batch_sequence + 1
        if runtime.bind_input_round(rule["flowId"], sequence=sequence) is None:
            return _fail("command", "当前状态已关闭输入", requestId=request_id)
        runtime._flow_controls = replace(controls, batch_sequence=sequence)
        runtime.revision += 1
        reply = self._snapshot(session, request_id, [], include_trace=True)
        reply["waiting"] = self._waiting_block(session)
        return reply

    def _card_choice_operation(self, session: _Session, request_id: str,
                               operation: str, args: dict[str, Any]
                               ) -> dict[str, Any]:
        """选牌轮的三个操作（88/89）。"""
        runtime = session.runtime
        flow_id = str(args.get("flowId") or "")
        if flow_id == "":
            flow_id = str((getattr(runtime, "input_binding", None) or {})
                          .get("flowId") or "")
        if flow_id == "":
            return _fail("command", "cardChoices 需要 flowId（当前没有绑定轮）",
                         requestId=request_id)

        from rules_v1.runtime.penalty_rules import active_rule, choice_problem, color_options

        penalty = active_rule(runtime, flow_id)
        if operation == "retryPenaltyInput":
            if penalty is None:
                return _fail("command", "当前状态没有出牌规则", requestId=request_id)
            return self._retry_penalty_choice(session, request_id, penalty, args)
        if operation == "cardChoices":
            # 只读：不动轮、不提交、不 seal
            runtime.bind_input_round(flow_id)
            waiting = self._waiting_block(session)
            choices = {
                player: list(runtime.card_choices_for(player))
                for player in (waiting.get("players") or [])
            }
            reply = self._snapshot(session, request_id=request_id,
                                   executed=[], include_trace=True)
            reply["waiting"] = waiting
            if penalty is not None:
                palette = {}
                valid = []
                player = penalty["actor"]
                for card in choices.get(player, []):
                    colors = color_options(runtime, penalty, card)
                    payload = {penalty["inputField"]: card}
                    if colors:
                        payload[penalty["colorInput"]] = colors[0]
                    if choice_problem(runtime, player, payload) is None:
                        valid.append(card)
                        if colors:
                            palette[card] = colors
                choices = {player: valid}
                reply["penaltyColors"] = palette
            reply["cardChoices"] = choices
            return reply

        if operation == "submitCardChoice":
            player = str(args.get("player") or "")
            card_id = str(args.get("cardId") or "")
            if player == "" or card_id == "":
                return _fail("command",
                             "submitCardChoice 需要 player 与 cardId",
                             requestId=request_id)
            runtime.bind_input_round(flow_id)
            binding = getattr(runtime, "input_binding", None) or {}
            round_object = getattr(runtime, "input_round", None)
            if round_object is None:
                return _fail("command", "当前没有选牌轮", requestId=request_id)
            # **不要用服务器当前值替换调用方持有的轮身份**（PLAN / C294 / C295）。
            #
            # 两条都要：
            # 1. 给了就**原样透传**，由 `submit_input` 判旧；
            # 2. **没给就拒绝** —— 代填成当前轮会让"页面在旧轮上点提交"被当成
            #    "当前轮"，于是页面显示的成功与它实际点的东西不是一回事
            #    （C295 报的「缺少轮 ID 与代次的提交仍被代填并接受」）。
            #    宁可具名拒绝，让调用方补身份。
            held_round_id = args.get("roundId")
            held_generation = args.get("roundGeneration")
            if not isinstance(held_round_id, str) or held_round_id == "":
                return _fail(
                    "command",
                    "submitCardChoice 需要轮身份：args.roundId"
                    "（取发起时的轮，不要用服务器当前轮）",
                    requestId=request_id)
            if not isinstance(held_generation, int) or isinstance(
                    held_generation, bool):
                return _fail(
                    "command",
                    "submitCardChoice 需要轮代次：args.roundGeneration"
                    "（取发起时的代次，整数）",
                    requestId=request_id)
            payload = {"cardId": card_id}
            if penalty is not None:
                payload = {penalty["inputField"]: card_id}
                if penalty["colorInput"] and "penaltyColor" in args:
                    payload[penalty["colorInput"]] = args["penaltyColor"]
            input_request = InputRequest(
                requestId=str(args.get("inputRequestId") or request_id),
                matchId=runtime.state.match_id,
                flowId=str(binding.get("flowId") or ""),
                stateId=str(binding.get("stateId") or ""),
                roundId=held_round_id,
                roundGeneration=held_generation,
                op="submit", player=player, payload=payload)
            outcome = runtime.submit_input(input_request)
            reply = self._snapshot(session, request_id=request_id,
                                   executed=[], include_trace=True)
            reply["waiting"] = self._waiting_block(session)
            reply["inputReceipt"] = {
                "player": player, "cardId": card_id,
                "status": outcome.status,
                "reason": outcome.publicReason,
                "complete": bool(outcome.complete),
            }
            # 被拒不算致命：同一会话可以再交（候选校验在 MatchRuntime 里）
            reply["ok"] = outcome.status != "conflict"
            return reply

        if penalty is not None:
            return self._settle_penalty_choice(session, request_id, penalty, args)

        # chooseAndCompare：齐备后封印 + 按实际牌值走出口
        cycle = getattr(runtime, "card_cycle", None)
        if cycle is not None and runtime.host.lifecycle.lifecycle == "active":
            current = self._waiting_block(session)
            if (args.get("flowId") != cycle.flow or current.get("flowId") != cycle.flow
                    or args.get("roundId") != current.get("roundId")
                    or type(args.get("roundGeneration")) is not int
                    or args["roundGeneration"] != current.get("roundGeneration")):
                return _fail("command", "请按当前发牌轮次重新结算", requestId=request_id)
        runtime.bind_input_round(flow_id)
        waiting = self._waiting_block(session)
        if not waiting.get("complete"):
            reply = self._snapshot(session, request_id=request_id,
                                   executed=[], include_trace=True)
            reply["waiting"] = waiting
            reply["ok"] = True
            # **298**：这一局**可能已经结算过** —— 结果锁定后轮次不再"收齐"，
            # 于是第二次比较会走到这里。只报"还没收齐"是**误导**：
            # 作者会以为还没打完，而它已经结束了。
            # **C302 / QA-SETTLE-RESULT01②**：「已结束」要看**宿主**，不是看
            # "记过一笔"。中间计分已提交、宿主仍 `active` 时它**没结束** ——
            # 说"本局已结束"是错的（实测 C 报了这一条）。
            host_lifecycle = str(getattr(
                getattr(getattr(runtime, "host", None), "lifecycle", None),
                "lifecycle", "") or "")
            if host_lifecycle == "ended" and isinstance(reply.get("result"),
                                                        Mapping):
                reply["message"] = "本局已结束，这是既有结论（不会再结算）"
                reply["exit"] = str(reply["result"].get("exit") or "")
                reply["settled"] = True
            elif isinstance(reply.get("result"), Mapping):
                # 有已提交的结论但本局**还没结束**：如实说清，别说"已结束"
                reply["message"] = "本局已结算但尚未结束（宿主仍 active）"
                reply["exit"] = str(reply["result"].get("exit") or "")
                reply["settled"] = True
            else:
                reply["message"] = "还没收齐，继续等待"
            return reply
        sealed = runtime.seal_input_round()
        if not sealed:
            # 锁前复核退回了失效选择：仍然是等待态，不是错误
            reply = self._snapshot(session, request_id=request_id,
                                   executed=[], include_trace=True)
            reply["waiting"] = self._waiting_block(session)
            reply["ok"] = True
            reply["message"] = "有选择已失效，需要重选"
            return reply
        batch = runtime.run_event_batch(runtime.condition_values())
        session.status = session.port.status
        # **298**：先**结算**，再**快照**。
        #
        # 原来快照在结算之前 —— 响应里的 `result`（分数、终局、lifecycle）
        # 永远是结算前的旧值，等于"玩家看不到分数"。顺序反过来，
        # 同一次返回就带真实出口、两人公开分数与宿主结束状态。
        # **QA-SETTLE-ELIG01**：把**真实** flowId 与新活动状态交给结算 ——
        # 原来只传一个状态名，于是同名的别流程事件也被当成候选。
        settled_state = str(runtime.flow_states.get(flow_id) or "")
        settlement = self._settle_after_compare(
            session, str(flow_id), settled_state,
            exclude=(str(list(batch.get("selected") or [""])[0])
                     if batch.get("selected") else ""))
        reply = self._snapshot(session, request_id=request_id,
                               executed=[], include_trace=True)
        reply["waiting"] = self._waiting_block(session)
        reply["sealedChoices"] = sealed
        reply["eventBatch"] = {
            "selected": list(batch.get("selected") or ()),
            "executed": list(batch.get("executed") or ()),
            "failures": list(batch.get("failures") or ()),
            "diagnostics": list(batch.get("diagnostics") or ()),
        }
        # **298**：`exit` 与 `result` **同源**。
        #
        # 原来只读 `flow_states`，但结束本局后那个状态被清空 ——
        # 于是重复比较时 `exit` 变成空串，而 `result.exit` 还是 `win`，
        # **同一个响应里两个字段互相矛盾**。已提交的结论优先。
        settled_exit = ""
        if isinstance(reply.get("result"), Mapping):
            settled_exit = str(reply["result"].get("exit") or "")
        reply["exit"] = (settled_exit
                         or str(runtime.flow_states.get(flow_id) or ""))
        reply["settlement"] = settlement
        return reply

    @staticmethod
    def _opening_items(runtime, session_id, plan_source, flow_id, checked_entries):
        compiled, match_id = runtime.compiled, runtime.state.match_id
        items: list[RegionEventItem] = []
        for index, raw in enumerate(checked_entries, start=1):
            event_id = raw["eventId"]
            if plan_source == "author":
                # **用保存的字段**装配（委托既有 planner，不复制）
                event = compiled.eventIndex.get(event_id) or {}
                active_entry = (compiled.schemaVersion == "0.2.12" and runtime.flow_start
                                and not event.get("trigger") and not event.get("condition")
                                and not runtime.is_flow_start_event(event_id))
                plan = build_saved_region_event_plan(compiled, event_id,
                                                     allow_no_transition=bool(active_entry))
            else:
                plan = build_region_event_plan(
                    compiled, event_id, raw["paymentInvocationIds"],
                    raw["resultInvocationIds"])
            # 源定义必须是**当前**状态：不调 enter_state 去凑匹配
            if flow_id is not None and plan.flow_id != flow_id:
                raise ValueError(
                    f"entries[{index}] targets flow {plan.flow_id}, not {flow_id}")
            live = runtime.flow_instance_ids.get(plan.flow_id)
            if not live:
                raise ValueError(
                    f"flow {plan.flow_id} has no live instance")
            if runtime.flow_states.get(plan.flow_id) != plan.source_state:
                raise ValueError(
                    f"flow {plan.flow_id} is in state "
                    f"{runtime.flow_states.get(plan.flow_id)}, "
                    f"not the planned source {plan.source_state}")
            items.append(RegionEventItem(
                instance_id=f"{session_id}#{index}", match_id=match_id,
                source_instance=live, plan=plan))
        return items

    def _run_operation(self, session: _Session, command_id: str,
                       operation: str, args: dict[str, Any]) -> dict[str, Any]:
        runtime = session.runtime
        if operation == "retryStart":
            progress = runtime.flow_start_progress
            if not progress or args.get("requestId") != progress.requestId:
                return _fail("command", "当前开局与待继续的请求不一致", requestId=command_id)
            runtime.retry_flow_start(progress.requestId)
            if runtime.flow_start_progress.phase == "ready" and session.deferred_entries:
                try:
                    items = self._opening_items(runtime, session.session_id, session.plan_source,
                                                runtime.flow_start["flowId"], session.deferred_entries)
                    port = RegionEventDebugPort.attach(runtime, items)
                    port.pause_at(*session.port.breakpoints)
                except (BusinessFailure, ValueError, TypeError) as error:
                    return _fail("plan", str(error), requestId=command_id)
                session.port = port
                session.deferred_entries.clear()
            return self._snapshot(session, command_id, [], include_trace=False)
        if operation in ("step", "run") and runtime.awaits_input_lock():
            return _fail("command", "请先收齐并锁定本轮输入，再执行事件。", requestId=command_id)
        if (operation in ("step", "run") and args.get("playerId") is not None
                and args["playerId"] not in runtime.state.participating_players):
            return _fail("command", "当前玩家未参与对局", requestId=command_id)
        # 裁决已安装的系统事项无需再收一次玩家输入。手动队列仍按入口授权。
        queued = session.port.pending_events if operation in ("step", "run") else ()
        system_items = (operation in ("step", "run") and args.get("playerId") is None
                        and bool(queued) and all(
                            getattr(session.port.item(key), "awarded", False)
                            for key in (queued[:1] if operation == "step" else queued)))
        if (runtime.flow_start and not system_items and operation not in ("close", "status", "breakpoints")
                and not (operation in ("step", "run") and args.get("playerId") is None
                         and runtime.input_sealed and (runtime.input_binding or {}).get("invocationSpecId"))
                and not any(runtime.can_accept_flow_input(f, args.get("playerId"))
                            for f in runtime.flow_states)):
            return _fail("command", "当前流程未开放输入，请先检查开局进度", requestId=command_id)
        if operation == "status":
            reply = self._snapshot(session, request_id=command_id,
                                   executed=[], include_trace=True)
            # **C302 / QA-SETTLE-ELIG01**：流程回到一个有输入轮声明的状态时
            # （例如作者配了 `win→choose`），调用方需要**新轮身份**才能打第二轮。
            # 原来 `status` 不返回它 —— "同局再打一轮"在页面上走不下去。
            if self._has_open_round(session):
                reply["waiting"] = self._waiting_block(session)
            return reply
        if operation == "close":
            session.closed = True
            self.sessions.pop(session.session_id, None)
            return {"protocolVersion": PROTOCOL_VERSION, "ok": True,
                    "requestId": command_id, "sessionId": session.session_id,
                    "closed": True}
        if operation == "breakpoints":
            # **必须明确提供字符串数组**；只有合法 `[]` 才清空断点。
            # **先验证完整列表，再 clear/pause** —— 拒绝时原断点保持不变。
            if "breakpoints" not in args:
                return _fail("command",
                             "breakpoints operation needs a breakpoints list",
                             requestId=command_id)
            try:
                wanted = _string_list(args["breakpoints"], "breakpoints")
            except ValueError as error:
                return _fail("command", str(error), requestId=command_id)
            session.port.clear_breakpoints()
            session.port.pause_at(*wanted)
            # `include_trace=True` + `executed=[]`：**本次没执行任何事项**（`trace` 为空），
            # 但 `traceAll` 要如实带回 —— 否则应用断点会把页面上已有的执行记录看成被清空。
            return self._snapshot(session, request_id=command_id,
                                  executed=[], include_trace=True)

        # step / run 真的执行
        if session.status == "error":
            # 已处 error：**同样携当前快照**（R175-ERRORVIEW01），页面据此显示已付事实
            return self._failure_snapshot(
                session, request_id=command_id, stage="runtime",
                message=(f"session {session.session_id} is in error state; "
                         "only status/close are available"))
        # **89 / PLAN 第 3 条**：选牌轮的三个桥接操作。
        # 判定全在 MatchRuntime 上（候选查询、五层校验、封口、事件批），
        # 这里只把结果包成会话回执。
        if operation in ("cardChoices", "submitCardChoice", "chooseAndCompare", "retryPenaltyInput"):
            return self._card_choice_operation(
                session, request_id=command_id, operation=operation, args=args)

        try:
            from rules_v1.runtime import board_movement
            if self._advance_lifecycle(session) or board_movement.settle(session):
                return self._snapshot(session, request_id=command_id, executed=[], include_trace=True)
            if operation == "step":
                entry = session.port.step()
                executed = [entry]
            else:
                executed = session.port.run()
        except BusinessFailure as failure:
            # **结构/前置失败不改局**；也同样带快照，页面能显示当前真实状态
            return self._failure_snapshot(
                session, request_id=command_id, stage="runtime",
                message=str(failure))
        except Exception as error:                       # noqa: BLE001
            # **程序异常：active/支付保留，先标 error**，后续 step/run 明确拒绝。
            # 用 `Exception` 而非 `BaseException`：不吞 KeyboardInterrupt/SystemExit。
            session.status = "error"
            return self._failure_snapshot(
                session, request_id=command_id, stage="runtime",
                message=f"{type(error).__name__}: {error}", executed=[])

        session.status = session.port.status
        return self._snapshot(session, request_id=command_id,
                              executed=executed, include_trace=True)

    # ---- 快照 -------------------------------------------------------

    def _failure_snapshot(self, session: _Session, request_id: str, stage: str,
                          message: str, executed: list[Any] | None = None
                          ) -> dict[str, Any]:
        """**失败也返回同一会话的真实快照**（R175-ERRORVIEW01）。

        - 用既有 `_snapshot` 构建会话存在时的完整字段（`authorDigest`/`matchId`/
          `revision`/`flowStates`/`flowInstances`/`pending`/`active`/`regions`/
          `trace`/`traceAll`），**再覆盖** `ok=false`/`stage`/`error`；
        - `trace` **只取实际产生的记录**：异常未形成完整 trace 时为空；
          `traceAll` 仍是 port 的原累计 —— **不从回执或状态推造 `payment`/`result` 事实**；
        - 不存在的 session **不走这里**（保持具名失败，不假造快照）。
        """
        snapshot = self._snapshot(
            session, request_id=request_id,
            executed=list(executed or []), include_trace=True)
        snapshot["ok"] = False
        snapshot["stage"] = stage
        snapshot["error"] = message
        snapshot["status"] = session.status
        return snapshot

    def _snapshot(self, session: _Session, request_id: str,
                  executed: list[Any], include_trace: bool) -> dict[str, Any]:
        """构造响应；**深复制**，禁止响应对象反写会话。"""
        port = session.port
        runtime = session.runtime
        pending = [
            {"itemId": item_id,
             "eventId": (port.item(item_id).plan.event_id
                         if port.item(item_id) else None)}
            for item_id in port.pending_events
        ]
        snapshot: dict[str, Any] = {
            "protocolVersion": PROTOCOL_VERSION,
            "ok": True,
            "requestId": request_id,
            "sessionId": session.session_id,
            "authorDigest": session.author_digest,
            # 来源标签：页面据此写「本次调试输入」或「已保存的规则」
            "planSource": session.plan_source,
            "matchId": session.match_id,
            # **R232**：C 报「**玩家来源**待修」，但响应里**从来不返回 players** ——
            # 于是谁也没法验证"玩家到底取自请求还是取自包"。这里**如实返回本局玩家**，
            # 让作者页与验收都能直接看到来源结果。
            "players": list(runtime.state.players),
            "status": session.status,
            "revision": runtime.revision,
            "flowStates": dict(runtime.flow_states),
            "flowInstances": dict(runtime.flow_instance_ids),
            "pending": pending,
            "active": port.queue.active,
            "regions": region_summary(runtime.state),
            # **82**：区域保存段的真实提交记录（累计、有序、深复制副本）。
            #
            # 缺字段 = 本响应未提供；页面据此标本响应未提供，**不凭 trace 推导**。
            # 只读来源范围：`sourceInstance`（本次执行实际依赖的源态）与
            # `control.newInstance`（跳转产生的新实例）**分开记**。
            "regionCommitRecords": [
                record_to_json(one)
                for one in getattr(runtime, "region_records", ())
            ],
            "regionRecordSeq": getattr(runtime, "region_record_seq", 0),
            # **R273-4**：本局每张牌实例的**点数、面与形态**。作者页据此显示
            # "左牌 8 / 右牌原值"，条件比较也读同一份 `runtime.state`。
            "cards": _cards_summary(runtime.state),
        }
        state = runtime.state
        if state.match_parameters:
            snapshot["matchParameters"] = dict(state.match_parameters)
        if runtime.flow_start_progress:
            progress = runtime.flow_start_progress.as_dict()
            flow_id = next((f for f in runtime.flow_states if runtime.is_active_flow(f)),
                           runtime.flow_start["flowId"])
            progress["activeFlow"] = flow_id if runtime.is_active_flow(flow_id) else None
            progress["inputOpen"] = runtime.can_accept_flow_input(flow_id)
            progress["actors"] = [p for p in state.players if runtime.can_accept_flow_input(flow_id, p)]
            snapshot["flowStart"] = progress
        if state.next_instance_number > 1 or state.retired_region_ids:
            snapshot["registrations"] = {
                "regions": {key: value.definition_id for key, value in state.regions.items()},
                "materials": dict(state.material_instances), "removed": list(state.retired_region_ids)}
        if state.participation:
            snapshot["participation"] = {player: state.participation_of(player) for player in state.players}
        if state.seats or state.owners or state.controllers:
            # 作者调试读取本局实际状态。玩家界面仍使用各自的投影。
            snapshot["tableSetup"] = {
                "seats": dict(state.seats),
                "relations": [
                    {"kind": kind, "id": target, "owner": state.owners.get((kind, target)),
                     "controllers": list(state.controllers.get((kind, target), ()))}
                    for kind, target in sorted(state.owners.keys() | state.controllers.keys())
                ],
            }
        # **298**：本局**已提交**的结算结果。
        #
        # 四个字段来自契约 `match-end-binding-v1.json` 的 `lastResultFields`：
        # `exit` / `sourceEventId` / `scores` / `lifecycle`。
        # **没结算就不给这块** —— 缺字段表示"未提供"，不是"0 分"。
        # **QA-SETTLE-RESULT01**：只发布**真的提交了**的那一轮。
        #
        # 原来只判 `if settled:` —— 只要记过一笔就发布，**没看提交成功没有**。
        # 于是"结果段 result_error、resultCommitted=false"的失败尝试
        # 仍被公布成 `result.sourceEventId`，而余额和宿主其实已经回滚。
        settled = getattr(session, "settled", None) or {}
        # **C302 / QA-SETTLE-RESULT01①**：只认**结果段真的提交**的那一轮。
        #
        # 原来写的是 `resultCommitted or paymentCommitted` —— 而
        # 「支付提交 + 末尾结束失败」正好满足 `paymentCommitted=true`、
        # `resultCommitted=false`，于是**失败的结算被当成有结论**公布出去。
        # 契约的 `lastResultFields` 是**终局记录**，只有结果段提交才有意义。
        committed_rounds = [
            one for one in settled.values()
            if isinstance(one, Mapping) and one.get("resultCommitted")
        ]
        if committed_rounds:
            last = committed_rounds[-1]
            regions_now = runtime.state.regions or {}
            # **C303**：分数与出口**只读记录**（结算那一刻冻结的），
            # 不再从实时状态拼 —— 否则后续轮次会把旧结果改掉，出现
            # "来源是 settle-win、却是 loss、分数还是现在的余额" 这种自相矛盾。
            recorded_scores = last.get("scores")
            if isinstance(recorded_scores, Mapping):
                scores = {str(k): int(v or 0)
                          for k, v in recorded_scores.items()}
            else:
                # 旧记录没有冻结分数（兼容）：退回按作者计分区域读当前余额
                score_regions = self._score_regions(runtime.compiled)
                scores = {}
                for region_id in sorted(score_regions or set(regions_now)):
                    balances = getattr(regions_now.get(region_id),
                                       "balances", None)
                    scores[str(region_id)] = (
                        int(balances.get("score") or 0)
                        if isinstance(balances, Mapping) else 0)
            recorded_exit = last.get("exit")
            snapshot["result"] = {
                "exit": (str(recorded_exit) if isinstance(recorded_exit, str)
                         and recorded_exit != ""
                         else str(runtime.flow_states.get(
                             next(iter(runtime.flow_states), "")) or "")),
                "sourceEventId": str(last.get("eventId") or ""),
                "scores": scores,
                "lifecycle": str(getattr(
                    getattr(getattr(runtime, "host", None), "lifecycle", None),
                    "lifecycle", "") or ""),
            }
        if include_trace:
            snapshot["trace"] = [self._trace_to_dict(t) for t in executed]
            snapshot["traceAll"] = [self._trace_to_dict(t) for t in port.trace]
        return copy.deepcopy(snapshot)

    @staticmethod
    def _trace_to_dict(trace: Any) -> dict[str, Any]:
        """直接序列化 70 的 dataclass（不改语义）。"""
        return {
            "instanceId": trace.instance_id,
            "eventId": trace.event_id,
            "phase": trace.phase,
            "segmentStatus": trace.segment_status,
            "facts": [dict(f) for f in trace.facts],
            "diagnostic": dict(trace.diagnostic) if trace.diagnostic else None,
            "beforeRevision": trace.before_revision,
            "afterRevision": trace.after_revision,
            "pendingAfter": trace.pending_after,
        }
