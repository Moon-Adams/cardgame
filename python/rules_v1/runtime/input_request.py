"""输入收集的薄请求边界（TASK-14 S3，P6）。

**与 `InvocationRequest` 分开**：对象方法调用与输入提交是两件事，
字段与校验都不同，共用一个类型只会让两边都带着用不上的字段
（`InvocationRequest` 有 `invocationSpecId`/`params`，输入没有）。

本模块**只承载形状**，不含判定：完成/参与者规则由 `InputRound` 负责，
绑定与轮身份核对由 `MatchRuntime` 负责。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


@dataclass(frozen=True)
class InputRequest:
    """一次输入提交（薄边界）。

    字段是「作者提交一条输入」所需的最小上下文：
    `requestId` 用于幂等与重放，`flowId`/`stateId`/`player`/`payload` 说明谁交了什么，
    **`roundId`/`roundGeneration` 说明这条操作针对哪一轮**——由运行端读取，
    页面/桥/HTTP 不自行生成（PLAN：公开步骤不需要浏览器自行生成运行轮 id）。
    """
    requestId: str
    matchId: str
    flowId: str
    stateId: str
    player: str
    payload: Mapping[str, object]
    # 操作类型；本片只接受 `submit`（`withdraw` 未接，见设计收窄登记）
    op: str = "submit"
    # R62-01：**目标轮身份与代次**。由运行端构造请求时读取真实上下文填入；
    # 缺失一律拒绝，**不允许自动填当前轮**——那会把过期请求静默投到新轮。
    roundId: str = ""
    roundGeneration: int | None = None


@dataclass(frozen=True)
class InputReply:
    """一次输入提交的对外回执。

    `complete` 是**该轮是否已收齐**；`waitingAt` 用不上（单条请求没有序列下标），
    由调用方按 `complete` 判断要不要继续。
    """
    requestId: str
    status: str          # accepted / rejected / conflict
    revision: int
    publicReason: str
    complete: bool
    sealed: bool
