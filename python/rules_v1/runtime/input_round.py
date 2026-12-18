"""多人输入收集与私密投影（P6，TASK-14 内核侧第一批）。

语义（B 决定，记入 docs/15）：
- 收集模式：`all`（全部有资格者提交）、`first`（先到为准）、`fixed-count`（凑满 N，需显式 `required`）；
  另可设 `targets`：回应数达到目标即视为完成（目标归零语义），优先于模式判定。
- 撤改：`withdraw` 撤销自己已提交的回应；`lock` 之后提交与撤销都拒绝（投票锁定时点）。
- 缺省/空结果：`result()` 对未提交者填 `default`；无任何回应时返回空回应集合而非报错。
- 匿名句柄：公共投影只暴露 `handle`，绝不出现其他玩家的 `player` 标识或私有载荷；错误也按
  `public` 开关投影为“句柄 + 消息”或“玩家 + 句柄 + 消息”。
- 视图代次：`advance_view()` 递增代次；`is_current(view)` 判定视图是否仍有效，旧视图统一失效。
- 交接：`handoff(next_player)` 只返回上一席句柄与下一席句柄，**不携带上一席私有载荷**。

范围边界：不做 DOM 遮屏、座位 UI 与浏览器验证（E）；不改冻结契约。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure

MODES = ("all", "first", "fixed-count")


def validate_round_config(mode: str, required: int | None = None,
                          targets: int | None = None) -> None:
    """校验收集模式配置（供 InputRound 与 PhaseRunner 共用，避免两套规则）。"""
    if mode not in MODES:
        raise BusinessFailure("BUSINESS-001", f"unknown collection mode {mode}")
    if mode == "fixed-count" and (required is None or required < 1):
        raise BusinessFailure("BUSINESS-001", "fixed-count requires required >= 1")
    if targets is not None and targets < 1:
        raise BusinessFailure("BUSINESS-001", "targets must be positive")


@dataclass(frozen=True)
class Participant:
    """有资格参与本轮的玩家：匿名句柄与私有信息（私有信息不进入公共投影）。"""
    player: str
    handle: str
    eligible: bool = True
    private: Mapping[str, object] = field(default_factory=dict)


class InputRound:
    """一轮多人输入收集。"""

    def __init__(self, round_id: str, participants: Sequence[Participant],
                 mode: str = "all", required: int | None = None,
                 targets: int | None = None, default: object = None) -> None:
        validate_round_config(mode, required, targets)
        seen_players: set[str] = set()
        seen_handles: set[str] = set()
        for participant in participants:
            if participant.player in seen_players:
                raise BusinessFailure("BUSINESS-001", f"duplicate participant {participant.player}")
            if participant.handle in seen_handles:
                raise BusinessFailure("BUSINESS-001", f"duplicate handle {participant.handle}")
            seen_players.add(participant.player)
            seen_handles.add(participant.handle)
        self.round_id = round_id
        self.mode = mode
        self.required = required
        self.targets = targets
        self.default = default
        self.participants = {p.player: p for p in participants}
        self.responses: dict[str, Mapping[str, object]] = {}
        self.locked = False
        self.view_generation = 1

    # ---- 内部判定 ---------------------------------------------------

    def _participant(self, player: str) -> Participant:
        participant = self.participants.get(player)
        if participant is None:
            raise BusinessFailure("BUSINESS-001", f"unknown participant {player}")
        if not participant.eligible:
            raise BusinessFailure("BUSINESS-001", f"{participant.handle} is not eligible")
        return participant

    def eligible_players(self) -> tuple[str, ...]:
        return tuple(p.player for p in self.participants.values() if p.eligible)

    def is_complete(self) -> bool:
        count = len(self.responses)
        if self.targets is not None:
            return count >= self.targets
        if self.mode == "first":
            return count >= 1
        if self.mode == "fixed-count":
            return count >= int(self.required or 0)
        return count >= len(self.eligible_players())

    # ---- 收集 -------------------------------------------------------

    def submit(self, player: str, payload: Mapping[str, object]) -> None:
        participant = self._participant(player)
        if self.locked:
            raise BusinessFailure("BUSINESS-001", f"round locked ({participant.handle})")
        if self.is_complete():
            raise BusinessFailure("BUSINESS-001", "round already complete")
        self.responses[player] = dict(payload)

    def withdraw(self, player: str) -> None:
        participant = self._participant(player)
        if self.locked:
            raise BusinessFailure("BUSINESS-001", f"round locked ({participant.handle})")
        self.responses.pop(player, None)

    def lock(self) -> None:
        """锁定投票：此后提交与撤销都拒绝。"""
        self.locked = True
        self.view_generation += 1

    # ---- 投影 -------------------------------------------------------

    def result(self) -> dict[str, object]:
        """收集结果：未提交者有资格者填缺省值；无回应时返回空集合与缺省值。"""
        responses = {player: dict(payload) for player, payload in self.responses.items()}
        missing = [p for p in self.eligible_players() if p not in self.responses]
        for player in missing:
            responses[player] = self.default
        return {
            "roundId": self.round_id,
            "mode": self.mode,
            "complete": self.is_complete(),
            "locked": self.locked,
            "responses": responses,
            "empty": not responses and not missing,
        }

    def public_view(self, observer: str) -> dict[str, object]:
        """公共投影：只出现匿名句柄；他人载荷与玩家标识都不出现。"""
        self._participant(observer)
        submitted = [self.participants[player].handle for player in self.responses]
        return {
            "roundId": self.round_id,
            "mode": self.mode,
            "viewGeneration": self.view_generation,
            "locked": self.locked,
            "complete": self.is_complete(),
            "submitted": sorted(submitted),
            "self": {
                "handle": self.participants[observer].handle,
                "submitted": observer in self.responses,
            },
        }

    def project_error(self, player: str, message: str, public: bool = False) -> dict[str, object]:
        """错误投影：公共错误只带句柄，私有错误才带玩家标识。"""
        participant = self._participant(player)
        if public:
            return {"handle": participant.handle, "message": message}
        return {"player": participant.player, "handle": participant.handle, "message": message}

    # ---- 视图代次与交接 ---------------------------------------------

    def advance_view(self) -> int:
        self.view_generation += 1
        return self.view_generation

    def is_current(self, view: Mapping[str, object]) -> bool:
        """R10-05：视图必须同时属于本输入轮且代次一致。"""
        return (view.get("roundId") == self.round_id
                and view.get("viewGeneration") == self.view_generation)

    def handoff(self, next_player: str) -> dict[str, object]:
        """交接：只给出上一席与下一席的句柄，不携带上一席私有载荷。"""
        target = self._participant(next_player)
        previous = [
            p.handle for p in self.participants.values()
            if p.eligible and p.player != next_player
        ]
        self.view_generation += 1
        return {
            "roundId": self.round_id,
            "handoffFrom": sorted(previous),
            "to": target.handle,
            "viewGeneration": self.view_generation,
            "private": dict(target.private),
        }

    # ---- 持久化（跨重启续跑） ---------------------------------------

    def to_payload(self) -> dict[str, object]:
        """把收集状态序列化；参与者以 player/handle/eligible 表示，不含私有载荷。"""
        return {
            "roundId": self.round_id,
            "mode": self.mode,
            "required": self.required,
            "targets": self.targets,
            "default": self.default,
            "locked": self.locked,
            "viewGeneration": self.view_generation,
            "participants": [
                {"player": p.player, "handle": p.handle, "eligible": p.eligible}
                for p in self.participants.values()
            ],
            # 用有序对保存，避免 JSON 排序键把“提交顺序”打乱（tie-break 依赖它）
            "responses": [[player, dict(payload) if isinstance(payload, Mapping) else payload]
                          for player, payload in self.responses.items()],
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> "InputRound":
        """按载荷还原收集状态；形状不符抛 ValueError（持久化数据问题）。"""
        if not isinstance(payload, Mapping):
            raise ValueError("round payload must be an object")
        participants_raw = payload.get("participants")
        if not isinstance(participants_raw, (list, tuple)) or not participants_raw:
            raise ValueError("round payload requires participants")
        participants = tuple(
            Participant(str(item["player"]), str(item["handle"]),
                        bool(item.get("eligible", True)))
            for item in participants_raw)
        try:
            rnd = cls(str(payload["roundId"]), participants,
                      mode=str(payload.get("mode", "all")),
                      required=payload.get("required"),
                      targets=payload.get("targets"),
                      default=payload.get("default"))
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid round payload: {exc}") from exc
        raw_responses = payload.get("responses") or []
        if isinstance(raw_responses, Mapping):
            rnd.responses = {str(k): v for k, v in raw_responses.items()}
        else:
            rnd.responses = {str(pair[0]): pair[1] for pair in raw_responses}
        rnd.locked = bool(payload.get("locked", False))
        rnd.view_generation = int(payload.get("viewGeneration", 1))
        return rnd


__all__ = ["MODES", "Participant", "InputRound"]
