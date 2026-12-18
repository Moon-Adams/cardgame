"""宿主能力与终结（P4，TASK-11 第一批）：计时代次、寄存释放、挂起/恢复、有限终结。

范围与边界：
- 仅实现本批的四组纯数据变换与一个原子提交助手；八个断点恢复矩阵、响应类型全表、
  附着闭包展开继续按 TASK-11 后续批次交付，不在本批宣称完成。
- 语义由 B 决定并记录于 docs/15：截止为整数刻度且**同刻即到期**；旧代次被取消后不再到期；
  寄存按类型记账、同一 escrowId 只能释放一次；挂起保持实例身份，恢复发出新实例身份并
  通知旧实例作废；终结按有限工作单逐项执行，`end` 恰好一次。
- 状态都是不可变值对象；失败抛 BusinessFailure，保留调用前状态。
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from typing import Mapping

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.marks import Marks


# ---------------------------------------------------------------- 计时代次

@dataclass(frozen=True)
class RoundTimer:
    """一轮的计时：代次 + 整轮截止（整数刻度，含同刻）。"""
    generation: int
    deadline: int


@dataclass(frozen=True)
class TimerState:
    """当前生效的整轮计时；被取消的代次记入 cancelled 且不再到期。

    R10-02：额外保留“最近使用代次”（`last_generation`）。到期只清活动计时、不清该字段，
    因此已用代次不会被复用；判断代次可用性不能只看 active 是否存在。
    """
    active: RoundTimer | None = None
    cancelled: tuple[int, ...] = ()
    last_generation: int = 0

    def _used_generation(self) -> int:
        used = [self.last_generation]
        if self.active is not None:
            used.append(self.active.generation)
        if self.cancelled:
            used.append(max(self.cancelled))
        return max(used)

    def start_round(self, generation: int, deadline: int) -> "TimerState":
        """启动新代次并取消旧代次；不大于已用代次的启动被拒绝。"""
        if generation < 1:
            raise BusinessFailure("RUNTIME-004", f"invalid timer generation {generation}")
        used = self._used_generation()
        if generation <= used:
            raise BusinessFailure(
                "RUNTIME-004", f"timer generation {generation} is not newer than used {used}")
        cancelled = self.cancelled
        if self.active is not None:
            cancelled = cancelled + (self.active.generation,)
        return replace(self, active=RoundTimer(generation, deadline), cancelled=cancelled,
                       last_generation=generation)

    def expire(self, now: int) -> tuple["TimerState", int | None]:
        """到点则清空活动计时并返回到期代次；代次保留在 last_generation。"""
        if self.active is None:
            return self, None
        if now >= self.active.deadline:
            generation = self.active.generation
            return replace(self, active=None,
                           last_generation=max(self.last_generation, generation)), generation
        return self, None


# ---------------------------------------------------------------- 寄存释放

@dataclass(frozen=True)
class EscrowEntry:
    """按类型记录的寄存项：类型、持有者、数量与原因。"""
    escrow_id: str
    kind: str
    holder: str
    amount: int
    reason: str = ""


@dataclass(frozen=True)
class EscrowLedger:
    """寄存账：同一 escrowId 只登记一次、只释放一次。"""
    entries: Mapping[str, EscrowEntry] = field(default_factory=dict)

    def hold(self, entry: EscrowEntry) -> "EscrowLedger":
        if not entry.escrow_id or not entry.kind or not entry.holder:
            raise BusinessFailure("BUSINESS-001", "escrow requires id, kind and holder")
        if entry.amount <= 0:
            raise BusinessFailure("BUSINESS-001", f"escrow amount must be positive: {entry.amount}")
        if entry.escrow_id in self.entries:
            raise BusinessFailure("BUSINESS-001", f"escrow {entry.escrow_id} already held")
        updated = dict(self.entries)
        updated[entry.escrow_id] = entry
        return replace(self, entries=updated)

    def release(self, escrow_id: str) -> tuple["EscrowLedger", EscrowEntry]:
        """释放单个寄存项；未知或已释放的 id 明确拒绝。"""
        if escrow_id not in self.entries:
            raise BusinessFailure("BUSINESS-001", f"escrow {escrow_id} is not held")
        updated = dict(self.entries)
        entry = updated.pop(escrow_id)
        return replace(self, entries=updated), entry

    def release_kind(self, kind: str) -> tuple["EscrowLedger", tuple[EscrowEntry, ...]]:
        """按类型释放全部寄存项；保持登记顺序。"""
        released = tuple(e for e in self.entries.values() if e.kind == kind)
        remaining = {k: v for k, v in self.entries.items() if v.kind != kind}
        return replace(self, entries=remaining), released


# ------------------------------------------------------------ 挂起/恢复

@dataclass(frozen=True)
class InstanceNotice:
    """发给旧实例的通知：挂起或作废。"""
    instance_id: str
    kind: str  # suspended / superseded
    reason: str = ""


@dataclass(frozen=True)
class HostLifecycle:
    """宿主生命周期：活动、挂起、结束；实例身份在挂起期间保持，恢复分配新身份。"""
    match_id: str
    lifecycle: str = "active"
    instance_id: str = "inst-1"
    instance_seq: int = 1
    notices: tuple[InstanceNotice, ...] = ()

    def suspend(self, reason: str = "") -> "HostLifecycle":
        if self.lifecycle != "active":
            raise BusinessFailure("RUNTIME-004", f"cannot suspend in lifecycle {self.lifecycle}")
        return replace(self, lifecycle="suspended",
                       notices=self.notices + (InstanceNotice(self.instance_id, "suspended", reason),))

    def resume(self) -> "HostLifecycle":
        """恢复：沿用原状态实例与已选/已付状态（R10-02）。

        恢复不是重入：程序计划要求恢复保留原实例身份，只有真正的退出／重入才新建实例。
        本切片没有重入入口，因此不在这里分配新 instance_id，也不发 superseded 通知。
        """
        if self.lifecycle != "suspended":
            raise BusinessFailure("RUNTIME-004", f"cannot resume in lifecycle {self.lifecycle}")
        return replace(self, lifecycle="active")

    def require_instance(self, instance_id: str) -> None:
        """旧实例（挂起前或被替换）发来的请求明确拒绝。"""
        if instance_id != self.instance_id:
            raise BusinessFailure("RUNTIME-003", f"stale instance {instance_id}")

    def end(self) -> "HostLifecycle":
        if self.lifecycle == "ended":
            raise BusinessFailure("RUNTIME-004", "host already ended")
        return replace(self, lifecycle="ended")


# ---------------------------------------------------------------- 终结

@dataclass(frozen=True)
class Termination:
    """有限终结工作单：逐项各执行一次，finish 只允许一次且要求工作单已清空。"""
    steps: tuple[str, ...] = ()
    completed: tuple[str, ...] = ()
    ended: bool = False

    def begin(self, steps: tuple[str, ...] | list[str]) -> "Termination":
        if self.ended:
            raise BusinessFailure("RUNTIME-004", "termination already ended")
        if self.steps:
            raise BusinessFailure("RUNTIME-004", "termination steps already planned")
        ordered = tuple(steps)
        if len(set(ordered)) != len(ordered):
            raise BusinessFailure("BUSINESS-001", "termination steps must be unique")
        return replace(self, steps=ordered)

    def run_next(self) -> tuple["Termination", str]:
        remaining = [s for s in self.steps if s not in self.completed]
        if not remaining:
            raise BusinessFailure("RUNTIME-004", "termination worklist is empty")
        step = remaining[0]
        return replace(self, completed=self.completed + (step,)), step

    def is_complete(self) -> bool:
        return bool(self.steps) and len(self.completed) == len(self.steps)

    def finish(self) -> "Termination":
        if self.ended:
            raise BusinessFailure("RUNTIME-004", "termination already ended")
        if not self.is_complete():
            raise BusinessFailure("RUNTIME-004", "termination worklist is not complete")
        return replace(self, ended=True)


# ------------------------------------------------------------ 故障继续

@dataclass(frozen=True)
class FailureLog:
    """段失败记录：失败不重试，后续段继续（故障继续）。"""
    failures: tuple[tuple[str, str], ...] = ()  # (segment, reason)

    def record(self, segment: str, reason: str) -> "FailureLog":
        return replace(self, failures=self.failures + ((segment, reason),))

    def segments(self) -> tuple[str, ...]:
        return tuple(segment for segment, _ in self.failures)

    def continues(self, remaining: tuple[str, ...] | list[str]) -> tuple[str, ...]:
        """返回仍需执行的后续段：不重试已失败段。"""
        failed = set(self.segments())
        return tuple(s for s in remaining if s not in failed)


# ------------------------------------------------------- 持久化（跨进程恢复）

@dataclass(frozen=True)
class HostState:
    """一次对局的宿主能力聚合，可序列化进同一段提交的附加状态。

    `to_payload`/`from_payload` 只做形状转换与基本类型核验，不重新解释业务规则；
    挂起期间跨进程恢复时按该载荷重建生命周期、计时、寄存、终结与故障记录。
    `rng` 为随机源状态（`capture_rng` 产物），与所属段共同提交，恢复后继续同一序列。
    """
    lifecycle: HostLifecycle
    timers: TimerState = field(default_factory=TimerState)
    escrow: EscrowLedger = field(default_factory=EscrowLedger)
    termination: Termination = field(default_factory=Termination)
    failures: FailureLog = field(default_factory=FailureLog)
    rng: Mapping[str, object] | None = None
    marks: Marks = field(default_factory=Marks)
    # TASK-11 后续：实例通知邮箱（跨进程投递通道的状态部分）
    mailbox: "NoticeMailbox" = field(default_factory=lambda: _default_mailbox())
    # 多阶段编排的可恢复状态（TASK-15 第五批）；阶段声明属配置，不作为状态保存
    phases: Mapping[str, object] | None = None

    def notify(self, notice: InstanceNotice) -> "HostState":
        """登记一条待投递通知（投递状态由通知邮箱维护）。"""
        return replace(self, mailbox=self.mailbox.post(notice))

    def pending_notices(self) -> tuple:
        return self.mailbox.pending()

    def deliver_notice(self, index: int) -> "HostState":
        return replace(self, mailbox=self.mailbox.deliver(index))

    def to_payload(self) -> dict:
        active = self.timers.active
        return {
            "lifecycle": {
                "matchId": self.lifecycle.match_id,
                "lifecycle": self.lifecycle.lifecycle,
                "instanceId": self.lifecycle.instance_id,
                "instanceSeq": self.lifecycle.instance_seq,
                "notices": [
                    {"instanceId": n.instance_id, "kind": n.kind, "reason": n.reason}
                    for n in self.lifecycle.notices
                ],
            },
            "timers": {
                "active": (None if active is None
                           else {"generation": active.generation, "deadline": active.deadline}),
                "cancelled": list(self.timers.cancelled),
                "lastGeneration": self.timers.last_generation,
            },
            "escrow": {
                "entries": [
                    {"escrowId": e.escrow_id, "kind": e.kind, "holder": e.holder,
                     "amount": e.amount, "reason": e.reason}
                    for e in self.escrow.entries.values()
                ],
            },
            "termination": {
                "steps": list(self.termination.steps),
                "completed": list(self.termination.completed),
                "ended": self.termination.ended,
            },
            "failures": [[segment, reason] for segment, reason in self.failures.failures],
            "rng": None if self.rng is None else dict(self.rng),
            "marks": self.marks.to_payload(),
            "mailbox": self.mailbox.to_payload(),
            "phases": None if self.phases is None else dict(self.phases),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> "HostState":
        """按载荷重建；形状不符抛 ValueError（持久化数据损坏，不是用户输入）。"""
        if not isinstance(payload, Mapping):
            raise ValueError("host payload must be an object")
        life = payload.get("lifecycle")
        if not isinstance(life, Mapping):
            raise ValueError("host payload requires lifecycle")
        notices = life.get("notices") or []
        if not isinstance(notices, (list, tuple)):
            raise ValueError("lifecycle.notices must be a list")
        lifecycle = HostLifecycle(
            match_id=str(life.get("matchId", "")),
            lifecycle=str(life.get("lifecycle", "active")),
            instance_id=str(life.get("instanceId", "inst-1")),
            instance_seq=int(life.get("instanceSeq", 1)),
            notices=tuple(
                InstanceNotice(str(n["instanceId"]), str(n["kind"]), str(n.get("reason", "")))
                for n in notices),
        )

        timers_raw = payload.get("timers") or {}
        if not isinstance(timers_raw, Mapping):
            raise ValueError("timers must be an object")
        active_raw = timers_raw.get("active")
        active = None
        if active_raw is not None:
            if not isinstance(active_raw, Mapping):
                raise ValueError("timers.active must be an object or null")
            active = RoundTimer(int(active_raw.get("generation", 0)),
                                int(active_raw.get("deadline", 0)))
        cancelled = tuple(int(g) for g in (timers_raw.get("cancelled") or ()))
        # R10-02：兼容旧载荷——缺 lastGeneration 时至少保留 active/已取消代次
        raw_last = timers_raw.get("lastGeneration")
        if raw_last is None:
            candidates = [0]
            if active is not None:
                candidates.append(active.generation)
            if cancelled:
                candidates.append(max(cancelled))
            last_generation = max(candidates)
        else:
            last_generation = int(raw_last)
        timers = TimerState(active=active, cancelled=cancelled,
                            last_generation=last_generation)

        escrow_raw = payload.get("escrow") or {}
        if not isinstance(escrow_raw, Mapping):
            raise ValueError("escrow must be an object")
        entries: dict[str, EscrowEntry] = {}
        for item in escrow_raw.get("entries") or ():
            if not isinstance(item, Mapping):
                raise ValueError("escrow entry must be an object")
            entry = EscrowEntry(str(item.get("escrowId", "")), str(item.get("kind", "")),
                                str(item.get("holder", "")), int(item.get("amount", 0)),
                                str(item.get("reason", "")))
            entries[entry.escrow_id] = entry
        escrow = EscrowLedger(entries=entries)

        term_raw = payload.get("termination") or {}
        if not isinstance(term_raw, Mapping):
            raise ValueError("termination must be an object")
        termination = Termination(
            steps=tuple(str(s) for s in (term_raw.get("steps") or ())),
            completed=tuple(str(s) for s in (term_raw.get("completed") or ())),
            ended=bool(term_raw.get("ended", False)),
        )

        failures = FailureLog(
            failures=tuple((str(pair[0]), str(pair[1]))
                           for pair in (payload.get("failures") or ())),
        )
        rng_raw = payload.get("rng")
        if rng_raw is not None and not isinstance(rng_raw, Mapping):
            raise ValueError("rng must be an object or null")
        return cls(lifecycle=lifecycle, timers=timers, escrow=escrow,
                   termination=termination, failures=failures,
                   rng=None if rng_raw is None else dict(rng_raw),
                   marks=Marks.from_payload(payload.get("marks")),
                   phases=(None if payload.get("phases") is None
                           else dict(payload["phases"])),
                   mailbox=_mailbox_from_payload(payload.get("mailbox")))


def _default_mailbox() -> "NoticeMailbox":
    from rules_v1.runtime.notices import NoticeMailbox
    return NoticeMailbox()


def _mailbox_from_payload(payload: object) -> "NoticeMailbox":
    from rules_v1.runtime.notices import NoticeMailbox
    return NoticeMailbox.from_payload(payload)  # type: ignore[arg-type]


# ------------------------------------------------------- 随机源随段提交

def _jsonable(value: object) -> object:
    """把元组递归转成列表，便于 JSON 化；其余原样返回。"""
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def _tupleize(value: object) -> object:
    """把列表递归转回元组，供 `setstate` 使用。"""
    if isinstance(value, (list, tuple)):
        return tuple(_tupleize(item) for item in value)
    return value


def capture_rng(rng: object) -> dict[str, object]:
    """把随机源状态转成可 JSON 化载荷（与所属段共同提交）。

    结构按 `getstate()` 原样保存，因此不依赖具体实现的内层布局
    （3.13 的内层是 625 个整数，早期版本是 (序列, gauss_next) 二元组）。
    """
    version, internal, gauss = rng.getstate()  # type: ignore[attr-defined]
    return {"version": int(version), "internal": _jsonable(internal), "gauss": gauss}


def restore_rng(payload: Mapping[str, object] | None) -> "random.Random":
    """按载荷重建随机源；形状不符抛 ValueError（持久化数据问题，不是业务拒绝）。"""
    if not isinstance(payload, Mapping):
        raise ValueError("rng payload must be an object")
    internal = payload.get("internal")
    if not isinstance(internal, (list, tuple)) or not internal:
        raise ValueError("rng payload requires a non-empty internal state")
    rng = random.Random()
    rng.setstate((int(payload.get("version", 3)), _tupleize(internal), payload.get("gauss")))
    return rng


__all__ = [
    "RoundTimer", "TimerState", "EscrowEntry", "EscrowLedger",
    "InstanceNotice", "HostLifecycle", "Termination", "FailureLog", "HostState",
    "capture_rng", "restore_rng",
]
