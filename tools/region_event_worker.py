"""R173 后置 71：长驻 Python worker（JSON Lines 协议）。

PLAN 71⑤：
> worker **只读 UTF-8 逐行 JSON**，逐条调用 `Manager` 并**写一行 JSON 响应**，
> **stdout 仅协议、stderr 日志**；`requestId` 原样关联。
> **EOF 退出释放会话**，**进程退出不声称可恢复**。

协议（每行一条）：
    {"requestId": "r1", "operation": "open", "payload": {...}}
    {"requestId": "r2", "operation": "step", "sessionId": "rs-…", "args": {...}}
    {"requestId": "r3", "operation": "status", "sessionId": "rs-…"}

响应：一行 JSON，`requestId` 原样带回。非法 JSON 也要回一行，不能静默丢弃。
"""
from __future__ import annotations

import base64
import json
import sys
from dataclasses import fields, is_dataclass
from enum import Enum

from region_event_session import PROTOCOL_VERSION, RegionEventSessionManager

#: 需要 `sessionId` 且走 `command` 的操作（`open` 与 `previewCondition` 不需要；
#: `previewSessionCondition` 需要 sessionId 但**不走 command**，故单独路由）。
_NEEDS_SESSION = (
    "step", "run", "breakpoints", "status", "close",
    # **88**：选牌轮的三条同局命令（QA-EC88-WAIT01）。
    # 它们和 step/run 一样**需要 sessionId 并走 `command`**，
    # 所以属于这张表；原来只加在 Manager 的 `OPERATIONS` 里，
    # worker 这一层仍然拒绝。
    "cardChoices", "submitCardChoice", "chooseAndCompare",
)

# **R208-REQUEST01**：检查点两个入口的**信封白名单**。
#
# 用白名单而不是"逐个禁用"：逐个禁会漏项（原来漏了单数 `candidate`），
# 而且新字段默认放行。白名单让"任何未列出的顶层字段"一律拒绝。
_ENVELOPE_BASE = ("requestId", "protocolVersion", "operation", "sessionId", "args")
_FREEZE_ENVELOPE = _ENVELOPE_BASE + ("commandId",)
#: 86：裁决要 `commandId`（幂等）与 `checkpointId`（可空 → 取最新）。
_ARBITRATE_ENVELOPE = _ENVELOPE_BASE + ("commandId", "checkpointId")
_VIEW_ENVELOPE = _ENVELOPE_BASE
#: **87**：调度写命令要 `commandId`（幂等），视图只要 `sessionId`。
_SCHEDULE_ENVELOPE = _ENVELOPE_BASE + ("commandId",)


def _fail(request_id: object, stage: str, message: str) -> dict:
    return {"protocolVersion": PROTOCOL_VERSION, "ok": False,
            "requestId": request_id, "stage": stage, "error": message}


def handle(manager: RegionEventSessionManager, line: str) -> dict:
    """处理一行输入，**总是**返回一条响应。

    **两个身份必须分开**（R175-CORRELATION01）：
    - `requestId` 是**传输身份**：调用方靠它把应答配对给请求；
    - `commandId` 只用于**每会话最后命令的幂等**。

    因此本函数在**所有已解析请求的返回路径**（成功、缓存重放、拒绝、异常）
    都把回复的 `requestId` 覆写成**本次传输 id**，并且**不修改 manager 的缓存**。
    """
    try:
        message = json.loads(line)
    except json.JSONDecodeError as error:
        # **无法解析 JSON 才用 null**
        return _fail(None, "parse", str(error))
    if not isinstance(message, dict):
        return _fail(None, "parse", "message must be a JSON object")

    # 解析后**立刻**保存本次传输 id
    request_id = message.get("requestId")

    def stamped(reply: dict) -> dict:
        """复制一份再写 `requestId` —— **不碰 manager 缓存里的对象**。"""
        out = dict(reply)
        out["requestId"] = request_id
        return out

    try:
        return stamped(_dispatch(manager, message, request_id))
    except Exception as error:                            # noqa: BLE001
        # 已解析请求的边界：**带原 requestId** 返回 worker 错误。
        # 用 `Exception` 而不是 `BaseException`：不吞 KeyboardInterrupt/SystemExit。
        print(f"[worker] handler error: {type(error).__name__}: {error}",
              file=sys.stderr, flush=True)
        return stamped(_fail(request_id, "worker",
                             f"{type(error).__name__}: {error}"))


def _dispatch(manager: RegionEventSessionManager, message: dict,
              request_id: object) -> dict:
    """已解析请求的实际分派；`handle` 负责统一盖传输 `requestId`。"""
    operation = message.get("operation")
    if not isinstance(operation, str) or operation == "":
        return _fail(request_id, "request", "operation is required")

    if operation == "open":
        # **显式非对象拒绝**，不隐式转成 {}
        if "payload" not in message:
            return _fail(request_id, "request", "open needs a payload object")
        payload = message["payload"]
        if not isinstance(payload, dict):
            return _fail(request_id, "request", "open payload must be an object")
        return manager.open(payload)

    # R181-76④：**条件预览在"需要 session"分支之前路由** ——
    # 它不需要 sessionId、不建会话、不动会话表；`requestId` 由 `handle` 统一盖。
    if operation == "previewCondition":
        if "payload" not in message:
            return _fail(request_id, "request",
                         "previewCondition needs a payload object")
        payload = message["payload"]
        if not isinstance(payload, dict):
            return _fail(request_id, "request",
                         "previewCondition payload must be an object")
        return manager.preview_condition(payload)

    # R190-81③：**局内条件预览** —— 需要 sessionId，但**同样在"需要 session"分支之前**
    # 显式路由（与 `previewCondition` 分开，两者不能混路由）：
    # - `previewCondition` 不需要会话、用**显式测试值**、允许冷启动；
    # - `previewSessionCondition` **必须**有会话，值取自该会话 runtime。
    if operation == "previewSessionCondition":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "previewSessionCondition needs a sessionId")
        # **args 必须存在且是对象**（与环境里其它操作"缺省 {}"不同 —— 这里没有默认值）
        if "args" not in message:
            return _fail(request_id, "request",
                         "previewSessionCondition needs args")
        args = message["args"]
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "previewSessionCondition args must be an object")
        # **不接受任何覆盖项**：package/values 由服务端会话决定
        for forbidden in ("package", "values", "setup", "entries"):
            if forbidden in message or forbidden in args:
                return _fail(
                    request_id, "request",
                    f"previewSessionCondition does not accept {forbidden!r} "
                    "(the session decides the package and the values)")
        event_id = args.get("eventId")
        if not isinstance(event_id, str) or event_id == "":
            return _fail(request_id, "request",
                         "previewSessionCondition needs a non-empty args.eventId")
        return manager.preview_session_condition(session_id, event_id)

    # **R196-83**：`previewRecordMatches` 只收 `sessionId` + 空 `args`。
    #
    # 记录只能来自该会话自己的 runtime —— 所以**任何** `records`/`values`/`package`
    # 都必须拒掉，不能让客户端自报"我有哪些记录"。
    if operation == "previewRecordMatches":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "previewRecordMatches needs a sessionId")
        if "args" not in message:
            return _fail(request_id, "request",
                         "previewRecordMatches needs args")
        args = message["args"]
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "previewRecordMatches args must be an object")
        if len(args) > 0:
            return _fail(request_id, "request",
                         "previewRecordMatches takes an empty args object "
                         "(the session decides the records)")
        for forbidden in ("records", "values", "package", "setup", "entries"):
            if forbidden in message:
                return _fail(
                    request_id, "request",
                    f"previewRecordMatches does not accept {forbidden!r} "
                    "(the session decides the records)")
        return manager.preview_record_matches(session_id)

    # **R202 / PLAN 84 第 3 步**：`previewConditionBatch` 只收 `sessionId` + 空 `args`。
    #
    # 条件值必须来自该会话自己的**已提交状态**，所以 `values`/`records`/`definition`
    # 一律拒掉 —— 不能让客户端自报"用什么值去判条件"。
    if operation == "previewConditionBatch":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "previewConditionBatch needs a sessionId")
        if "args" not in message:
            return _fail(request_id, "request",
                         "previewConditionBatch needs args")
        args = message["args"]
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "previewConditionBatch args must be an object")
        if len(args) > 0:
            return _fail(request_id, "request",
                         "previewConditionBatch takes an empty args object "
                         "(the session decides the snapshot)")
        for forbidden in ("values", "records", "definition", "package",
                          "setup", "entries", "eventId"):
            if forbidden in message:
                return _fail(
                    request_id, "request",
                    f"previewConditionBatch does not accept {forbidden!r} "
                    "(the session decides the snapshot)")
        return manager.preview_condition_batch(session_id)

    # **R206 / PLAN 85 第 3 步**：检查点冻结与查看。
    #
    # `freezeRegionCheckpoint`：sessionId + commandId + **空 args**；
    # `viewRegionCheckpoint`：sessionId + `args.checkpointId`（可空 → 列表）。
    # 两者都**严格拒**额外业务覆盖参数 —— 资格只能来自该会话自己的已提交状态。
    #
    # **R208-REQUEST01**：改成**信封字段白名单**，不再逐个禁 —— 逐个禁会漏
    # （原来漏了单数 `candidate`；显式 `null` 也被当成缺省）。
    for operation_name, allowed in (
        ("freezeRegionCheckpoint", _FREEZE_ENVELOPE),
        ("viewRegionCheckpoint", _VIEW_ENVELOPE),
        ("arbitrateRegionCheckpoint", _ARBITRATE_ENVELOPE),
    ):
        if operation != operation_name:
            continue
        if "args" not in message and operation_name == "freezeRegionCheckpoint":
            return _fail(request_id, "request",
                         "freezeRegionCheckpoint needs args")
        extra = sorted(set(message) - set(allowed))
        if extra:
            return _fail(
                request_id, "request",
                f"{operation_name} does not accept {', '.join(repr(x) for x in extra)} "
                "(only the envelope fields; the session decides the snapshot)")

    if operation == "freezeRegionCheckpoint":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "freezeRegionCheckpoint needs a sessionId")
        command_id = message.get("commandId")
        if not isinstance(command_id, str) or command_id == "":
            return _fail(request_id, "request",
                         "freezeRegionCheckpoint needs a commandId")
        args = message["args"]
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "freezeRegionCheckpoint args must be an object")
        if len(args) > 0:
            return _fail(request_id, "request",
                         "freezeRegionCheckpoint takes an empty args object "
                         "(the session decides the snapshot)")
        return manager.freeze_region_checkpoint(session_id, command_id)

    if operation == "arbitrateRegionCheckpoint":
        # **R209 纪律**：只收信封字段；额度、冻结值、随机源全由会话决定。
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "arbitrateRegionCheckpoint needs a sessionId")
        command_id = message.get("commandId")
        if not isinstance(command_id, str) or command_id == "":
            return _fail(request_id, "request",
                         "arbitrateRegionCheckpoint needs a commandId")
        args = message.get("args") or {}
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "arbitrateRegionCheckpoint args must be an object")
        checkpoint_id = message.get("checkpointId",
                                   args.get("checkpointId", ""))
        if checkpoint_id is None:
            checkpoint_id = ""
        if not isinstance(checkpoint_id, str):
            return _fail(request_id, "request",
                         "checkpointId must be a string")
        return manager.arbitrate_region_checkpoint(
            session_id, command_id, checkpoint_id)


        # ---- 87：自动链调度 ----------------------------------------------
    if operation in ("advanceRegionSchedule", "runRegionSchedule",
                     "resumeRegionSchedule"):
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         f"{operation} needs a sessionId")
        command_id = message.get("commandId")
        if not isinstance(command_id, str) or command_id == "":
            return _fail(request_id, "request",
                         f"{operation} needs a commandId")
        args = message.get("args", {})
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         f"{operation} args must be an object")
        if len(args) > 0:
            # 前端**不提交**额度、候选、随机状态或执行位置（PLAN v2 第 3 条）
            return _fail(request_id, "request",
                         f"{operation} takes an empty args object "
                         "(the session decides the position)")
        table = {"advanceRegionSchedule": "advance",
                 "runRegionSchedule": "run",
                 "resumeRegionSchedule": "resume"}
        return manager.schedule_command(session_id, command_id,
                                        table[operation])

    if operation == "viewRegionSchedule":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "viewRegionSchedule needs a sessionId")
        return manager.view_region_schedule(session_id)

    # ---- 309 · 同设备双人试玩 ----

    if operation == "startLocalPlay":
        # 作者侧：登记席位、轮身份、阶段、第一个不透明句柄
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "startLocalPlay needs a sessionId")
        args = message.get("args")
        if args is not None and not isinstance(args, dict):
            return _fail(request_id, "request",
                         "startLocalPlay args must be an object")
        args = args or {}
        first_seat = args.get("firstSeat")
        if first_seat is not None and not isinstance(first_seat, str):
            return _fail(request_id, "request",
                         "startLocalPlay args.firstSeat must be a string")
        for extra_key in args:
            if extra_key != "firstSeat":
                return _fail(
                    request_id, "request",
                    f"startLocalPlay does not accept args.{extra_key!r} "
                    "(only firstSeat)")
        return manager.start_local_play(session_id, str(first_seat or ""))

    if operation == "localPlayer":
        # 玩家侧：**只认不透明句柄**，不要 sessionId、不返回调试数据
        play_handle = message.get("playHandle")
        if not isinstance(play_handle, str) or play_handle == "":
            return _fail(request_id, "request",
                         "localPlayer needs a playHandle")
        operation_name = message.get("playerOperation")
        if not isinstance(operation_name, str) or operation_name == "":
            return _fail(request_id, "request",
                         "localPlayer needs a playerOperation")
        args = message.get("args")
        if args is None and "args" in message:
            return _fail(request_id, "request",
                         "localPlayer args must be an object; "
                         "null is not the same as omitting it")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "localPlayer args must be an object")
        if operation_name not in ("view", "take", "submit", "passResult"):
            return _fail(request_id, "request",
                         f"unknown player operation {operation_name!r}")
        allowed = ({"cardId", "roundId", "roundGeneration"}
                   if operation_name == "submit" else set())
        for extra_key in args:
            if extra_key not in allowed:
                return _fail(
                    request_id, "request",
                    f"localPlayer does not accept args.{extra_key!r} "
                    "(only cardId/roundId/roundGeneration)")
        for required in ("sessionId", "player"):
            if required in args:
                return _fail(
                    request_id, "request",
                    f"localPlayer must not accept args.{required!r}: "
                    "the player seat is derived from the host")
        return manager.local_player_command(
            play_handle, str(request_id or ""), operation_name, args)

    if operation == "viewRegionCheckpoint":
        session_id = message.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            return _fail(request_id, "request",
                         "viewRegionCheckpoint needs a sessionId")
        args = message.get("args")
        if args is None and "args" in message:
            # **显式 null 不是缺省**（R208-REQUEST01）
            return _fail(request_id, "request",
                         "viewRegionCheckpoint args must be an object; "
                         "null is not the same as omitting it")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return _fail(request_id, "request",
                         "viewRegionCheckpoint args must be an object")
        for extra_key in args:
            if extra_key != "checkpointId":
                return _fail(
                    request_id, "request",
                    f"viewRegionCheckpoint does not accept args.{extra_key!r} "
                    "(only checkpointId)")
        # **R210-REQUEST01**：**按字段是否存在**区分"查列表"与"查一项"。
        #
        # 只有**没有** `checkpointId` 这个键时才是列表；一旦写了这个键，
        # 就**必须**是非空字符串 —— `null`、**空串**、非字符串都在这里拒。
        # （484 把显式空串传给了 Manager 的列表哨兵，于是 `""` 被当成"查列表"了。）
        if "checkpointId" not in args:
            return manager.view_region_checkpoint(session_id, "")
        raw = args["checkpointId"]
        if raw is None:
            return _fail(request_id, "request",
                         "viewRegionCheckpoint args.checkpointId must be a non-empty "
                         "string; null is not the same as omitting it")
        if not isinstance(raw, str):
            return _fail(request_id, "request",
                         "viewRegionCheckpoint args.checkpointId must be a non-empty "
                         f"string (got {type(raw).__name__})")
        if raw == "":
            return _fail(request_id, "request",
                         "viewRegionCheckpoint args.checkpointId must be a non-empty "
                         "string; an empty string is not the same as omitting it "
                         "(omit checkpointId to list all checkpoints)")
        return manager.view_region_checkpoint(session_id, raw)

    if operation not in _NEEDS_SESSION:
        return _fail(request_id, "request",
                     f"unsupported operation {operation!r}")

    session_id = message.get("sessionId")
    if not isinstance(session_id, str) or session_id == "":
        return _fail(request_id, "request",
                     f"{operation} needs a sessionId")

    # **args：缺省允许 {}，显式非对象拒绝**（不能把 [] 变成 {}）
    if "args" in message:
        args = message["args"]
        if not isinstance(args, dict):
            return _fail(request_id, "request", "args must be an object")
    else:
        args = {}

    # **commandId：缺省兼容沿 requestId；显式非法值拒绝，不用 `or` 回退**
    if "commandId" in message:
        command_id = message["commandId"]
        if not isinstance(command_id, str) or command_id == "":
            return _fail(request_id, "request",
                         "commandId must be a non-empty string")
    else:
        if not isinstance(request_id, str) or request_id == "":
            return _fail(request_id, "request",
                         "commandId is required when requestId is missing")
        command_id = request_id

    return manager.command(session_id, command_id, operation, args)


def _json_default(value: Any) -> Any:
    """把 open 回包里**非 JSON 原生**的位置引用投影成可序列化结构。

    C468 `QA-M033-WIRE01-v1`：C343 全字段 open 时 `LocationRef` 直接进
    `json.dumps` 会抛 `TypeError: Object of type LocationRef is not JSON
    serializable`，整个 worker 异常退出、会话丢失。

    这里**保留位置结构与标识**，不做字符串化：
    - dataclass（`LocationRef{mapRef, locationId}` / `ObjectRef` / `HostRef` 等）
      → 按字段递归投影成对象；
    - 集合（`set`/`frozenset`）→ 按稳定顺序变成数组，保证同一状态输出一致；
    - 枚举 → 取 `value`（没有就取 `name`）；
    - 其余未知类型回退到 `str()`，至少不让进程死掉。
    """
    if is_dataclass(value) and not isinstance(value, type):
        # `LocationRef{mapRef, locationId}` → 桥接协议用的是**扁平**位置引用
        # `{mapId, locationId}`（探针与网页读法都是 `object.mapId`），
        # 所以这里把 `mapRef` 的 `instanceId` 提到 `mapId`，保留标识不丢结构。
        if type(value).__name__ == "LocationRef":
            map_ref = getattr(value, "mapRef", None)
            map_id = getattr(map_ref, "instanceId", None)
            if isinstance(map_id, str) and map_id:
                return {"mapId": map_id,
                        "locationId": getattr(value, "locationId", None)}
        projected = {}
        for field_info in fields(value):
            projected[field_info.name] = getattr(value, field_info.name)
        return projected
    if isinstance(value, (set, frozenset)):
        items = list(value)
        try:
            items.sort()
        except TypeError:
            items.sort(key=lambda one: repr(one))
        return items
    if isinstance(value, Enum):
        return value.value if value.value is not None else value.name
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode("ascii")
    return str(value)


def main() -> int:
    manager = RegionEventSessionManager()
    # stdout 只走协议；任何诊断写 stderr
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            reply = handle(manager, text)
        except Exception as error:                       # noqa: BLE001
            # **只兜普通异常**：`KeyboardInterrupt`/`SystemExit` 要按**进程退出**处理，
            # 不能被这里吞成一条 worker 错误响应（PLAN 局部维护①）。
            print(f"[worker] unexpected: {type(error).__name__}: {error}",
                  file=sys.stderr, flush=True)
            reply = _fail(None, "worker", f"{type(error).__name__}: {error}")
        sys.stdout.write(
            json.dumps(reply, ensure_ascii=False, default=_json_default) + "\n")
        sys.stdout.flush()

    # **EOF 退出：会话随进程结束释放，不声称可恢复**
    count = len(manager.sessions)
    print(f"[worker] EOF, releasing {count} session(s)", file=sys.stderr,
          flush=True)
    manager.sessions.clear()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
