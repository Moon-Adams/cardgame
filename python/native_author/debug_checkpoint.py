"""M034：规则窗里的资格冻结检查点组件。

三步：**冻结** → **查看** → **裁决**。全部走
`tools/region_event_session.py` 的已签接口，本模块只做展示与转发。

契约要点（都从 manager 源码读出来，不是猜的）：

- `freeze_region_checkpoint(session_id, command_id)` —— **写命令**。
  业务前提由 `prepare_region_checkpoint` 按顺序校验：
  `session_closed` → `author_mode_required` → `match_ended` →
  `port_mismatch` → `queue_not_drained` → …。
  所以「显式待办未清」的实际拒绝码是 `queue_not_drained`；
  非 author 会话先被 `author_mode_required` 拦下。
  回执 `status` 为 `frozen` 或 `no_new_matches`（后者**不造检查点**）。
- `view_region_checkpoint(session_id, checkpoint_id="")` —— **只读**。
  空串是**列表**（内部约定），非空串才是详情；旧会话的 id 在新会话查不到
  （`unknown_checkpoint`，身份隔离）。
- `arbitrate_region_checkpoint(session_id, command_id, checkpoint_id="")` ——
  **写命令**。空串取最新一个；同一冻结点重复裁决沿已有记录回 `replayed=True`。

三种失败形状不同（`stage` 不同、字段不同），本模块按各自形状显示具名原因，
**不把它们揉成一个"操作失败"**。
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

__all__ = ["CheckpointPanel"]


class CheckpointPanel(QWidget):
    """资格冻结检查点面板。

    与 `DebugControlPanel` 解耦：只收 `bind(manager, session_id,
    next_command_id)`，不持有 `DebugSession`，也不导入邻片。
    """

    #: 面板自己更新完一轮后发（宿主据此刷新它自己的显示）
    changed = Signal()

    def __init__(self, parent=None, notify: Callable[[str, bool], None] | None
                 = None) -> None:
        super().__init__(parent)
        self._manager = None
        self._session_id = ""
        self._next_command_id: Callable[[], str] | None = None
        self._notify = notify
        #: 最近一次冻结/裁决的回执（供宿主与测试核）
        self.last_result: Mapping[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        # ---- 冻结 ----
        freeze_row = QHBoxLayout()
        self.freeze_button = QPushButton("冻结资格")
        self.freeze_button.setToolTip(
            "在显式队列已结清的边界冻结一次资格；待办未清会被拒绝并给出原因。")
        self.freeze_button.clicked.connect(lambda: self.freeze())
        freeze_row.addWidget(self.freeze_button)
        freeze_row.addStretch(1)
        outer.addLayout(freeze_row)

        # ---- 查看 ----
        view_row = QHBoxLayout()
        self.list_button = QPushButton("列出检查点")
        self.list_button.setToolTip("只读列出本会话已冻结的检查点（不发写命令）。")
        self.list_button.clicked.connect(lambda: self.list_checkpoints())
        view_row.addWidget(self.list_button)

        view_row.addWidget(QLabel("编号"))
        self.checkpoint_box = QComboBox()
        self.checkpoint_box.setMinimumWidth(190)
        self.checkpoint_box.setToolTip(
            "从本会话真实编号里选一个查详情。")
        view_row.addWidget(self.checkpoint_box)
        self.view_button = QPushButton("查看详情")
        self.view_button.setToolTip("只读查看所选检查点的详情（不发写命令）。")
        self.view_button.clicked.connect(lambda: self.view_checkpoint())
        view_row.addWidget(self.view_button)

        view_row.addStretch(1)
        outer.addLayout(view_row)

        # ---- 裁决 ----
        arbitrate_row = QHBoxLayout()
        self.arbitrate_button = QPushButton("裁决")
        self.arbitrate_button.setToolTip(
            "对所选（或最新）检查点做一次裁决，把获选事项装入队列。")
        self.arbitrate_button.clicked.connect(lambda: self.arbitrate())
        arbitrate_row.addWidget(self.arbitrate_button)
        arbitrate_row.addStretch(1)
        outer.addLayout(arbitrate_row)

        # ---- 显示 ----
        self.detail_view = QPlainTextEdit()
        self.detail_view.setReadOnly(True)
        self.detail_view.setMaximumHeight(190)
        self.detail_view.setPlaceholderText(
            "冻结/查看/裁决的结果在这里显示：拒绝原因、冻结资格、"
            "获选事项与当前队列。")
        outer.addWidget(self.detail_view)

        self.label = QLabel("未绑定会话")
        self.label.setWordWrap(True)
        outer.addWidget(self.label)

        self.bind(None, "", None)

    # ---- 绑定 ----

    def bind(self, manager, session_id: str,
             next_command_id: Callable[[], str] | None) -> None:
        """接一个真实会话；空绑定即禁用全部动作并清显示。"""
        self._manager = manager if session_id else None
        self._session_id = str(session_id or "")
        self._next_command_id = next_command_id
        self.last_result = None
        self.detail_view.setPlainText("")
        self.checkpoint_box.clear()
        bound = self._manager is not None
        for button in (self.freeze_button, self.list_button, self.view_button,
                       self.arbitrate_button):
            button.setEnabled(bound)
        self.checkpoint_box.setEnabled(bound)
        self.label.setText(
            f"会话 {self._session_id[:14]}" if bound else "未绑定会话")

    @property
    def bound(self) -> bool:
        return self._manager is not None and bool(self._session_id)

    def _announce(self, text: str, error: bool = False) -> None:
        if self._notify is not None:
            self._notify(text, error)

    def _require(self) -> bool:
        if not self.bound or self._next_command_id is None:
            self.detail_view.setPlainText("未绑定会话：先编译并开局。")
            self._announce("未绑定会话", True)
            return False
        return True

    # ---- 作者动作 ----

    def freeze(self) -> bool:
        """冻结一次资格（**写命令**）。"""
        if not self._require():
            return False
        command_id = self._next_command_id()
        reply = self._manager.freeze_region_checkpoint(
            self._session_id, command_id)
        ok = self._show(reply, "冻结", command_id=command_id)
        if ok:
            self._fill_choices_from_arbitration(reply.get("checkpoint") or {})
        return ok

    def list_checkpoints(self) -> bool:
        """列出本会话已冻结的检查点（**只读**）。"""
        if not self._require():
            return False
        reply = self._manager.view_region_checkpoint(self._session_id, "")
        ok = self._show(reply, "列出检查点")
        if ok:
            self._fill_choices(reply)
        return ok

    def view_checkpoint(self) -> bool:
        """查看所选检查点详情（**只读**）。"""
        if not self._require():
            return False
        target = (self.checkpoint_box.currentText() or "").strip()
        reply = self._manager.view_region_checkpoint(
            self._session_id, target)
        return self._show(reply, f"查看 {target or '（列表）'}")

    def arbitrate(self) -> bool:
        """对所选（或最新）检查点裁决一次（**写命令**）。"""
        if not self._require():
            return False
        target = (self.checkpoint_box.currentText() or "").strip()
        command_id = self._next_command_id()
        reply = self._manager.arbitrate_region_checkpoint(
            self._session_id, command_id, target)
        ok = self._show(reply, f"裁决 {target or '（最新）'}",
                        command_id=command_id)
        if ok:
            self._fill_choices_from_arbitration(reply)
        return ok

    # ---- 显示 ----

    def _fill_choices(self, reply: Mapping[str, Any]) -> None:
        listing = reply.get("checkpoints") or []
        ids = [str(one.get("checkpointId")) for one in listing
               if isinstance(one, Mapping) and one.get("checkpointId")]
        current = self.checkpoint_box.currentText()
        self.checkpoint_box.clear()
        self.checkpoint_box.addItems(ids)
        # 默认选**最新**（列表里 seq 最大的通常在后，直接取最后一个）
        self.checkpoint_box.setCurrentText(current or (ids[-1] if ids else ""))

    def _fill_choices_from_arbitration(self, reply: Mapping[str, Any]) -> None:
        """裁决回执里带 `checkpointId`；把它补进下拉，便于接着查看。"""
        used = reply.get("checkpointId")
        if not isinstance(used, str) or used == "":
            return
        existing = [self.checkpoint_box.itemText(index)
                    for index in range(self.checkpoint_box.count())]
        if used not in existing:
            self.checkpoint_box.addItem(used)
        self.checkpoint_box.setCurrentText(used)

    def _show(self, reply, what: str, *,
              command_id: str | None = None) -> bool:
        """渲染一份回执。三种接口的失败形状各不相同，按形状分辨。"""
        if not isinstance(reply, Mapping):
            self.detail_view.setPlainText(f"{what}：没有回执")
            self._announce(f"{what}没有回执", True)
            return False
        self.last_result = reply
        ok = bool(reply.get("ok"))
        lines = [f"动作：{what}" + (f"（{command_id}）" if command_id else "")]
        if not ok:
            error = reply.get("error") or {}
            stage = error.get("stage") if isinstance(error, Mapping) else None
            message = (error.get("message") if isinstance(error, Mapping)
                       else error)
            lines.append(f"被拒：{message or '—'}")
            lines.append(f"  拒绝码：{stage or '—'}")
            lines.append(f"  外壳：{reply.get('stage') or '—'}"
                         f"｜状态：{reply.get('status') or '—'}")
            for one in reply.get("diagnostics") or []:
                lines.append("  · " + self._compact(one, 240))
            self.detail_view.setPlainText("\n".join(lines))
            self._announce(f"{what}被拒：{message or '—'}", True)
            return False

        lines.append(f"外壳：{reply.get('stage') or '—'}"
                     f"｜状态：{reply.get('status') or '—'}")
        for key in ("sessionId", "matchId", "seq", "revision",
                    "checkpointId", "arbitrationId", "replayed"):
            if key in reply:
                lines.append(f"  {key}：{reply[key]}")
        checkpoint = reply.get("checkpoint")
        if isinstance(checkpoint, Mapping):
            lines.extend(self._describe_checkpoint(checkpoint))
        listing = reply.get("checkpoints")
        if isinstance(listing, list):
            lines.append(f"  已冻结 {len(listing)} 个：")
            for one in listing:
                if isinstance(one, Mapping):
                    lines.append(
                        f"    · {one.get('checkpointId')}"
                        f"（seq {one.get('seq')}，revision {one.get('revision')}，"
                        f"候选 {one.get('candidateCount')}，"
                        f"事项 {one.get('entryCount')}）")
        arbitration = reply.get("arbitration")
        if isinstance(arbitration, Mapping):
            lines.extend(self._describe_arbitration(arbitration))
        queue = reply.get("queue")
        if isinstance(queue, Mapping):
            lines.append("  当前队列："
                         + self._compact(queue, 240))
        for one in reply.get("diagnostics") or []:
            lines.append("  · " + self._compact(one, 240))
        self.detail_view.setPlainText("\n".join(lines))
        self._announce(f"{what}完成")
        self.changed.emit()
        return True

    def _describe_checkpoint(self, checkpoint: Mapping[str, Any]) -> list[str]:
        """冻结资格：候选与事项的分类计数，外加拒绝原因（若有）。"""
        lines = [f"  检查点：{checkpoint.get('checkpointId')}"
                 f"（seq {checkpoint.get('seq')}）"]
        entries = checkpoint.get("entries")
        if isinstance(entries, list):
            counts: dict[str, int] = {}
            for one in entries:
                if isinstance(one, Mapping):
                    status = str(one.get("status") or "unknown")
                    counts[status] = counts.get(status, 0) + 1
            if counts:
                lines.append("  冻结资格（按登记状态）："
                             + "、".join(f"{key} {value}"
                                         for key, value in sorted(counts.items())))
            for one in entries:
                if not isinstance(one, Mapping):
                    continue
                reason = one.get("reason") or one.get("diagnostic")
                if reason:
                    lines.append(
                        f"    · {one.get('eventId') or one.get('key')}："
                        f"{self._compact(reason, 200)}")
        candidates = checkpoint.get("candidates")
        if isinstance(candidates, list):
            lines.append(f"  候选 {len(candidates)} 项")
            for one in candidates:
                if isinstance(one, Mapping):
                    event = (one.get("key") or {}).get("eventId", "—")
                    lines.append(f"    {one.get('candidateId')}  事件 {event}  ·  优先级 {one.get('priority', '—')}")
            session = getattr(self._manager, "sessions", {}).get(self._session_id)
            frozen = getattr(session, "checkpoints", {}).get(checkpoint.get("checkpointId"))
            for row in getattr(frozen, "candidates", ()):
                for kind, actor, field, path in row.write_set:
                    target = " / ".join(str(v) for v in (kind, actor, field, *path) if v)
                    lines.append(f"    {row.candidate_id}  预计修改 {target}")
                if row.write_set_unresolved:
                    lines.append(f"    {row.candidate_id}  另有 {len(row.write_set_unresolved)} 项执行时确定")
        return lines

    def _describe_arbitration(self, arbitration: Mapping[str, Any]) -> list[str]:
        """裁决结果：获选事项与未获选原因。"""
        lines: list[str] = []
        items = arbitration.get("items")
        if isinstance(items, list):
            picked = [one for one in items
                      if isinstance(one, Mapping) and one.get("status") == "picked"]
            skipped = [one for one in items
                       if isinstance(one, Mapping)
                       and one.get("status") not in (None, "picked")]
            lines.append(f"  获选 {len(picked)} 项：")
            for one in picked:
                # C484：获选身份在 `one["key"]` 里 —— 顶层 `eventId`/`instanceId`
                # 在这份真实回包中是空的（面板曾因此两处都显示 None）。
                key = one.get("key")
                key = key if isinstance(key, Mapping) else {}
                event_id = key.get("eventId")
                instance = key.get("targetInstance")
                lines.append(
                    f"    · {one.get('candidateId')}"
                    f"｜eventId {event_id if event_id is not None else '(无)'}"
                    f"｜实例 {instance if instance is not None else '(无)'}")
            if skipped:
                lines.append(f"  未获选 {len(skipped)} 项：")
                for one in skipped:
                    lines.append(
                        f"    · {one.get('candidateId')}"
                        f"｜事件 {(one.get('key') or {}).get('eventId', '—')}"
                        f"｜{one.get('status')}"
                        f"｜{self._compact(one.get('reason') or '', 160)}")
        for edge in arbitration.get("conflictEdges") or []:
            lines.append(f"  互斥候选 {edge.get('leftCandidateId')} ↔ {edge.get('rightCandidateId')}")
        for draw in arbitration.get("drawRounds") or []:
            group = "、".join(draw.get("participants", ()))
            lines.append(f"  同优先级抽签  {group}  →  {draw.get('winner')} 获选")
        consumed = arbitration.get("consumed") or arbitration.get("quotaDelta")
        if isinstance(consumed, list):
            for charge in consumed:
                slot = charge.get("quotaKey") if isinstance(charge, Mapping) else None
                if isinstance(slot, Mapping):
                    period = slot.get("periodKind")
                    title = {"match": "本局", "state": "当前状态", "round": "本轮",
                             "flow": "当前流程"}.get(period, period)
                    lines.append(f"  扣额：事件 {slot.get('eventId')} · {title} · "
                                 f"归属 {slot.get('ownerId')} · 扣除 {charge.get('amount')} 次"
                                 f"（{slot.get('periodInstance')}）")
                else:
                    lines.append(f"  扣额：{charge}")
        return lines

    @staticmethod
    def _compact(value: Any, limit: int = 200) -> str:
        text = str(value)
        return text if len(text) <= limit else text[:limit] + "…"
