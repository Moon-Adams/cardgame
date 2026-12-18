"""同设备双人试玩：**席位、阶段、不透明句柄、按人裁剪的回复**。

契约：`packages/contracts/schema/rules-v1/local-player-handoff-v1.json`

逐条对应（这是本模块的验收清单）：

| 契约原文 | 本模块 |
| --- | --- |
| `route: POST /api/local-player` | 由 `tools/serve_editor.mjs` 提供，见 `local_player_command` |
| `operation: view / take / submit` | `view_reply` / `take_reply` / `submit_*` |
| `phases: handoff, choose, result, closed` | `LocalPlay.phase`（**未接手时对外一律报 handoff**） |
| `replyFields` | `_reply` 只挑契约列出的字段 |
| `visibility`: choices 只给当前选牌席位、resultRows 只给当前查看席位；**中立交接只给席位与公开进度** | `view_reply` 按 `taken` 裁剪 |
| `advance`: submit 由**宿主**席位推玩家；最后一人提交后用**一次**比较；换人换句柄；**不传调试 sessionId** | `submit` + `_rotate` |
| `result`: 用 `result-view-binding-v1` 的 **player viewer** | `build_result_rows` |

两个刻意的约束：

- **句柄不透明**：`play_handle` 是随机串，**不含** `sessionId`/`matchId`/玩家名
  （契约 `No debug session identifier in player reply`）。
- **旧句柄立即失效**：换人时只保留**当前**一个句柄；旧的一律拒绝，
  且**不消耗**轮次与计数（拒绝后保留原状态）。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from typing import Any, Mapping

PHASES = ("handoff", "choose", "result", "closed")

#: 契约 `replyFields` —— 回复**只**能带这些键（外加 `ok`/`error`/`message` 这类
#: 通用状态键，它们不含任何私有数据）。
REPLY_FIELDS = (
    "phase", "seat", "progress", "roundId", "roundGeneration",
    "choices", "resultRows", "nextHandle",
)


class LocalPlayError(Exception):
    """玩家请求被拒：`reason` 是**给玩家看的**原因（不含内部细节）。"""

    def __init__(self, reason: str, code: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code or reason


def _new_handle() -> str:
    """不透明句柄：32 字节 url-safe 随机串。

    **不用** sessionId / matchId / 玩家名 —— 契约要求玩家页面只拿到不透明值。
    """
    return secrets.token_urlsafe(32)


@dataclass
class LocalPlay:
    """一局"同设备试玩"的宿主侧状态。

    `phase` 是**底层**阶段（choose/result/closed）；
    对外报的阶段由 `public_phase` 决定 —— 当前持有人**没接手**时一律报 `handoff`。
    """

    #: 本局的座位顺序（来自工程声明的玩家，保持声明顺序）
    seats: list[str]
    #: 当前轮到谁
    seat: str
    #: 底层阶段：`choose` | `result` | `closed`
    phase: str = "choose"
    #: 当前**唯一有效**的句柄 → 它属于哪个座位
    handle: str = ""
    handle_seat: str = ""
    #: 当前持有人是否已"接手"（确认后才给候选/结果）
    taken: bool = False
    #: 本轮已提交的座位（按提交顺序）
    submitted: list[str] = field(default_factory=list)
    #: 本轮轮身份（来自宿主）
    round_id: str = ""
    round_generation: int = 1
    #: 比较是否已执行（**只执行一次**）
    compared: bool = False
    #: 结果阶段：已经看过自己结论的座位
    result_viewed: list[str] = field(default_factory=list)
    #: 是否已关闭
    closed: bool = False

    # ---- 对外阶段 ----
    @property
    def public_phase(self) -> str:
        """玩家看到的阶段。**没接手就只报 `handoff`**（契约：接手才显示候选或结果）。"""
        if self.closed:
            return "closed"
        if not self.taken:
            return "handoff"
        return self.phase

    def progress(self) -> dict[str, int]:
        """公开进度：只有"交了几个/共几个"，不含任何人的牌。"""
        return {"submitted": len(self.submitted), "total": len(self.seats)}

    def pending(self) -> list[str]:
        return [one for one in self.seats if one not in self.submitted]


def new_play(seats: list[str], first_seat: str,
             round_id: str, round_generation: int) -> LocalPlay:
    """开局：从**本局待提交玩家**里选首位（支持乙先手）。"""
    play = LocalPlay(seats=list(seats), seat=first_seat,
                     round_id=str(round_id),
                     round_generation=int(round_generation))
    _issue(play, first_seat)
    return play


def _issue(play: LocalPlay, seat: str) -> None:
    """发一个**新**句柄给 `seat`，旧句柄随之失效（契约：换人换句柄）。"""
    play.handle = _new_handle()
    play.handle_seat = seat
    play.seat = seat
    play.taken = False


def _owner(play: LocalPlay, handle: str) -> str:
    """校验句柄；不匹配就拒绝，且**不改动任何状态**。"""
    if not handle or handle != play.handle:
        raise LocalPlayError("这个交接已失效（设备已交给下一位）",
                             "staleHandle")
    return play.handle_seat


def _reply(play: LocalPlay, **extra: Any) -> dict[str, Any]:
    """只挑契约列出的字段，避免把内部数据漏给玩家页面。"""
    out: dict[str, Any] = {
        "phase": play.public_phase,
        "seat": play.seat,
        "progress": play.progress(),
    }
    for key, value in extra.items():
        if key in REPLY_FIELDS or key in ("ok", "error", "message"):
            out[key] = value
    return out


def view_reply(play: LocalPlay, handle: str,
               choices: list[str] | None = None,
               result_rows: list[dict[str, Any]] | None = None
               ) -> dict[str, Any]:
    """`view`：按**当前阶段与是否接手**裁剪要返回的东西。

    - 没接手 → 只有 `phase=handoff`、`seat`、`progress`（**交接屏看不到上一个人的牌**）；
    - 已接手且 `choose` → 加 `roundId`/`roundGeneration`/`choices`（**只本人的**）；
    - 已接手且 `result` → 加 `resultRows`（**只本人的**）。
    """
    _owner(play, handle)
    common: dict[str, Any] = {"nextHandle": play.handle}
    if play.public_phase == "handoff":
        return _reply(play, **common)
    if play.phase == "closed":
        return _reply(play, **common)
    if play.phase == "choose":
        return _reply(play, roundId=play.round_id,
                      roundGeneration=play.round_generation,
                      choices=list(choices or ()), **common)
    # result
    return _reply(play, resultRows=list(result_rows or ()), **common)


def take_reply(play: LocalPlay, handle: str) -> dict[str, Any]:
    """`take`：确认接手。**只改变"是否接手"**，不推进轮次、不触发比较。"""
    _owner(play, handle)
    if play.phase != "closed":
        play.taken = True
    return _reply(play, nextHandle=play.handle)


def submit_reply(play: LocalPlay, handle: str, card_id: str,
                 round_id: str, round_generation: Any) -> str:
    """`submit` 的前置校验（**不改状态**，由调用方在真正提交成功后调 `record_submit`）。

    返回：提交者（**由宿主席位决定**，不听玩家自报）。

    拒绝的情形（契约：沿原输入约束，拒绝后保留轮次和计数）：
    - 句柄失效；
    - 还没接手；
    - 不是选牌阶段；
    - 轮身份不符（旧轮）。
    """
    owner = _owner(play, handle)
    if play.phase != "choose":
        raise LocalPlayError("现在不是选牌阶段", "notChoosing")
    if not play.taken:
        raise LocalPlayError("请先确认接手设备", "notTaken")
    if str(round_id) != play.round_id:
        raise LocalPlayError("这一轮已经换过了，请重新看候选", "staleRound")
    try:
        generation = int(round_generation)
    except (TypeError, ValueError):
        raise LocalPlayError("轮次代次不合法", "badGeneration") from None
    if generation != play.round_generation:
        raise LocalPlayError("轮次代次已变，请重新看候选", "staleGeneration")
    if owner not in play.seats:
        raise LocalPlayError("这个座位不在本局里", "badSeat")
    if owner in play.submitted:
        raise LocalPlayError("这一轮你已经交过了", "alreadySubmitted")
    if not str(card_id or "") == "" and card_id not in ():
        pass  # 候选校验交给 runtime（它给具名拒绝）
    return owner


def record_submit(play: LocalPlay, seat: str) -> None:
    """提交**成功后**登记。只记一次。"""
    if seat not in play.submitted:
        play.submitted.append(seat)


def rotate_after_submit(play: LocalPlay) -> None:
    """交完：还有没交的就换给下一位；都交完了就进入结果阶段。

    **换人就换句柄**（契约 `rotate opaque handle when changing seat`）。
    """
    pending = play.pending()
    if pending:
        _issue(play, pending[0])
        play.phase = "choose"
        return
    play.phase = "result"
    play.result_viewed = []
    # 结果先给"第一位"，再由 `rotate_after_result_view` 换人
    _issue(play, play.seats[0] if play.seats else "")


def rotate_after_result_view(play: LocalPlay) -> None:
    """看完自己的结论后换下一位**还没看过**的人；都看过了就停在原座位（可重读）。"""
    if play.seat not in play.result_viewed:
        play.result_viewed.append(play.seat)
    unseen = [one for one in play.seats if one not in play.result_viewed]
    if unseen:
        _issue(play, unseen[0])
        play.phase = "result"


def pass_result_reply(play: LocalPlay, handle: str) -> dict[str, Any]:
    """`passResult`：**看完自己的结论后把设备交给下一位**（契约 v1.1 `resultHandoff`）。

    规定（逐条照契约）：
    - 只在 `result` 且**本席位已接手**时有效；
    - 换句柄、回到**中立遮挡页**（下一位点 `take` 才看到自己的行）；
    - 错相位或过期句柄：**保持当前相位、进度与分数** —— 拒绝不改状态；
    - `view` 与重复 `view` 保持同一座位与同一结果（本函数不参与）。

    为什么必须由服务端换：页面手上那条 `nextHandle` 属于**当前**持有人，
    沿用它等于把设备又交回给自己（实测第二位看到的是第一位的结论）。
    """
    _owner(play, handle)
    if play.phase != "result" or not play.taken:
        # 契约 `reject`：错相位保持原样
        raise LocalPlayError("现在不是看结果的阶段，换不了人", "wrongPhase")
    rotate_after_result_view(play)
    return _reply(play, nextHandle=play.handle)


def close(play: LocalPlay) -> None:
    play.closed = True
    play.phase = "closed"
    play.handle = ""
    play.handle_seat = ""


# ---------------------------------------------------------------- 结果行

def build_result_rows(fields: list[Mapping[str, Any]],
                      result: Mapping[str, Any] | None,
                      seat: str) -> tuple[list[dict[str, Any]], str]:
    """按 `result-view-binding-v1` 的 **player viewer** 形成 `resultRows`。

    返回 `(rows, mode)`，`mode` 说明用的是哪一种口径（便于页面与用例说明）：

    - `"view"`   —— 作者配了 `resultViews`，按字段顺序与 public/本席位过滤；
    - `"public"` —— 没配置：用既有的公开比分、出口与局状态；
    - `"zero"`   —— 明确零项：**零行**；
    - `"conflict"` —— 多个同类视图：**零行**（作者端另有冲突提示）。
    """
    if result is None:
        return [], "waiting"

    kinds = [str(one.get("kind") or "") for one in fields or ()]
    compare_entries = [one for one, kind in zip(fields or (), kinds)
                       if kind == "compareResult"]
    if len(compare_entries) > 1:
        return [], "conflict"
    if not compare_entries:
        rows: list[dict[str, Any]] = []
        scores = result.get("scores") or {}
        if isinstance(scores, Mapping):
            for region in sorted(scores):
                rows.append({"label": f"{region} 分数",
                             "value": int(scores.get(region) or 0)})
        rows.insert(0, {"label": "出口", "value": str(result.get("exit") or "")})
        lifecycle = str(result.get("lifecycle") or "")
        if lifecycle != "":
            rows.append({"label": "终局状态", "value": lifecycle})
        return rows, "public"

    entry = compare_entries[0]
    entry_fields = entry.get("fields")
    if not isinstance(entry_fields, list):
        return [], "zero"
    if not entry_fields:
        return [], "zero"

    rows = []
    for one in entry_fields:
        if not isinstance(one, Mapping):
            continue
        visible_to = str(one.get("visibleTo") or "public")
        if visible_to != "public" and visible_to != seat:
            continue
        source = str(one.get("source") or "")
        if source == "exit":
            rows.append({"label": "出口", "value": str(result.get("exit") or "")})
        elif source == "lifecycle":
            rows.append({"label": "终局状态",
                         "value": str(result.get("lifecycle") or "")})
        elif source == "sourceEventId":
            # **PLAN「两处数据来源」**：显式配置的 `sourceEventId` 要**沿 `visibleTo`** 处理
            # —— 公开则两人都可见；指定 p1 则仅甲可见。
            # 我上轮无条件跳过它，那是错的：作者**显式**配了就是想让被授予的人看到。
            # （作者预览"自动追加来源"是另一项显示规则，与本条无关。
            #   这里只处理**显式配置**的行，而 visibleTo 过滤已在上面做过。）
            rows.append({"label": "来源事件",
                         "value": str(result.get("sourceEventId") or "")})
        elif source == "score":
            region_id = str(one.get("regionId") or "")
            scores = result.get("scores") or {}
            raw = scores.get(region_id) if isinstance(scores, Mapping) else None
            rows.append({"label": f"{region_id} 分数",
                         "value": int(raw if isinstance(raw, int) else (raw or 0))})
    return rows, "view"
