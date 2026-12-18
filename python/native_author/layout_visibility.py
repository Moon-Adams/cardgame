"""M030 行动者显示设置（独立控件，M030-VISIBILITY-C430）。

C430：「仅 `layout_visibility.py` 与测试，独立做行动者显示设置及视角选择。
`LayoutVisibility(QWidget)` 提供 `set_element(project, element_id)`，列出工程
**行动者稳定 ID** 与当前元素勾选，**全部可见按模型空列表语义**。点击应用走
`layout_model.edit_element(project, element_id, "update", visibility=ids)`，
成功发 `edited(str,dict)` 携元素 ID 与候选工程，失败保原件并显示原因。
预览下拉含**全部视角**，切换发 `actor_changed(object)`，传 ID 或 `None`，
**不写工程**。」

要点：

- **全不勾 = 空列表**：模型会把该元素的 `actorVisibility` 条目去掉
  （无条目即不过滤，全部可见）——这正是「全部可见按空列表语义」；
- 视角切换**只发信号**，不碰工程；`None` 表示「不按行动者过滤」；
- 判据全交模型，本控件不复制校验；
- 行动者 ID 从工程里取**稳定 ID**（`players` 与区域/物料的行动者集合），去重保序。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
    QWidget,
)

from . import layout_model as lm

__all__ = ["ALL_ACTORS_LABEL", "LayoutVisibility"]

ALL_ACTORS_LABEL = "（不按行动者过滤）"


class LayoutVisibility(QWidget):
    """元素显示条件 + 预览视角选择。"""

    edited = Signal(str, dict)
    actor_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: dict = {}
        self._element_id: str | None = None
        self._actor: str | None = None
        self._checks: dict[str, Any] = {}
        self._build_ui()

    # ── 公共接口 ────────────────────────────────────────────────────────
    def set_element(self, project: Mapping[str, Any],
                    element_id: str) -> bool:
        """按**稳定 ID** 回显当前元素的勾选状态。"""
        self._project = dict(project or {})
        element = self._find(element_id)
        if element is None:
            self._element_id = None
            self._say(f"工程里没有元素 {element_id}", error=True)
            return False
        self._element_id = str(element_id)
        actors = self.project_actors(self._project)
        selected = self.actors_of(self._project, element_id)
        self._build_checks(actors, selected)
        self._say(self._hint_of(selected))
        return True

    @staticmethod
    def actors_of(project: Mapping[str, Any], element_id: str) -> list[str]:
        """某元素当前的行动者限制。

        **不读元素对象**：`layout_model.read_elements` 只返回
        `id/kind/几何/zIndex`，显示条件在**顶层** `presentation.actorVisibility`
        的 `{elementId, actors}` 数组里。我第一版读 `element["actors"]`，
        于是回显永远为空——那是读错了地方，不是模型的问题。
        """
        presentation = ((project.get("document") or {})
                        .get("presentation") or {})
        entries = presentation.get("actorVisibility")
        if not isinstance(entries, list):
            return []
        for one in entries:
            if isinstance(one, dict) and one.get("elementId") == element_id:
                return [str(value) for value in one.get("actors") or []]
        return []

    def element_id(self) -> str | None:
        return self._element_id

    def checked(self) -> list[str]:
        """勾选中的行动者（按工序列出顺序）。"""
        return [name for name in self._checks
                if self._checks[name].isChecked()]

    def selected_actor(self) -> str | None:
        return self._actor

    def set_checked(self, names: list[str]) -> None:
        """程序化勾选（测试与回填用）。"""
        wanted = {str(one) for one in names}
        for name, box in self._checks.items():
            box.setChecked(name in wanted)

    def hint_text(self) -> str:
        return self._hint.text()

    @staticmethod
    def project_actors(project: Mapping[str, Any]) -> list[str]:
        """工程的**行动者稳定 ID**（按顺序去重）。

        C432 `QA-M030-ACTORS01`：来源是 `document.definitions` 里
        **`kind == "player"`** 的定义 `id`。**摆放成员本身不能证明是玩家**
        ——v1 把 `initialSetup.placements[].member` 与区域/物料的 `owner`
        也当行动者，于是下拉里出现 `pawnA`/`left`/`right` 这些棋子与区域名。

        另外：已有 `actorVisibility` 条目里的**其他合法 ID 仍须可见可选**
        （否则作者一打开控件、下拉漏项就把原来的限制清空了）。
        """
        document = (project.get("document") or {}) if isinstance(
            project, Mapping) else {}
        found: list[str] = []

        def push(value: Any) -> None:
            if isinstance(value, str) and value and value not in found:
                found.append(value)

        # ① 真正的玩家：定义表里 kind=player
        for one in document.get("definitions") or []:
            if isinstance(one, Mapping) and one.get("kind") == "player":
                push(one.get("id"))
        # ② 已有 actorVisibility 里出现的 ID 也要保留（合法即可选，不因漏项清空）
        presentation = document.get("presentation") or {}
        if isinstance(presentation, Mapping):
            for entry in presentation.get("actorVisibility") or []:
                if not isinstance(entry, Mapping):
                    continue
                for actor in entry.get("actors") or []:
                    push(actor)
        return found
        return found

    # ── 应用 ────────────────────────────────────────────────────────────
    def apply(self) -> bool:
        """读取勾选 → `edit_element(..., visibility=ids)`。

        **全不勾 = 空列表**：模型据此去掉该元素的条目（= 全部可见）。
        """
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        ids = self.checked()
        result = lm.edit_element(self._project, self._element_id, "update",
                                 visibility=ids)
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._project = result.package
        self.edited.emit(self._element_id, result.package)
        self._say(self._hint_of(ids))
        return True

    def clear(self) -> bool:
        """清除限制 → 该元素对所有行动者可见。"""
        self.set_checked([])
        return self.apply()

    # ── 视角 ────────────────────────────────────────────────────────────
    def set_actor(self, actor_id: str | None) -> None:
        """切换预览视角并发 `actor_changed`；**不写工程**。"""
        self._actor = actor_id
        index = self.actor_box.findData(actor_id)
        if index >= 0 and index != self.actor_box.currentIndex():
            self.actor_box.blockSignals(True)
            self.actor_box.setCurrentIndex(index)
            self.actor_box.blockSignals(False)
        elif index < 0:
            self.actor_box.blockSignals(True)
            self.actor_box.setCurrentIndex(0)
            self.actor_box.blockSignals(False)
        self.actor_changed.emit(actor_id)

    def _on_actor_picked(self, _index: int) -> None:
        self._actor = self.actor_box.currentData()
        self.actor_changed.emit(self._actor)

    # ── 内部 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        from PySide6.QtWidgets import QCheckBox
        self._CheckBox = QCheckBox
        layout = QVBoxLayout(self)
        group = QGroupBox("行动者显示条件", self)
        inner = QVBoxLayout(group)
        self.checks_area = QWidget(group)
        self.checks_layout = QVBoxLayout(self.checks_area)
        self.checks_layout.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.checks_area)
        self.empty_hint = QLabel("这个工程里没有可用的行动者。", group)
        self.empty_hint.setWordWrap(True)
        inner.addWidget(self.empty_hint)
        row = QHBoxLayout()
        self.apply_button = QPushButton("应用", group)
        self.clear_button = QPushButton("全部可见", group)
        row.addWidget(self.apply_button)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        inner.addLayout(row)
        self._hint = QLabel("", group)
        self._hint.setWordWrap(True)
        inner.addWidget(self._hint)
        layout.addWidget(group)

        preview = QGroupBox("预览视角", self)
        pv = QHBoxLayout(preview)
        pv.addWidget(QLabel("按行动者看："))
        self.actor_box = QComboBox(preview)
        pv.addWidget(self.actor_box, 1)
        layout.addWidget(preview)
        layout.addStretch(1)

        self.apply_button.clicked.connect(self.apply)
        self.clear_button.clicked.connect(self.clear)
        self.actor_box.currentIndexChanged.connect(self._on_actor_picked)

    def _build_checks(self, actors: list[str], selected: list[str]) -> None:
        while self.checks_layout.count():
            item = self.checks_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._checks = {}
        for one in actors:
            box = self._CheckBox(one, self.checks_area)
            box.setChecked(one in selected)
            self.checks_layout.addWidget(box)
            self._checks[one] = box
        self.empty_hint.setVisible(not actors)
        # 视角下拉：先「不按行动者过滤」，再全部行动者
        self.actor_box.blockSignals(True)
        self.actor_box.clear()
        self.actor_box.addItem(ALL_ACTORS_LABEL, None)
        for one in actors:
            self.actor_box.addItem(one, one)
        self.actor_box.setCurrentIndex(0)
        self.actor_box.blockSignals(False)
        self._actor = None

    def _find(self, element_id: str) -> dict | None:
        for one in lm.read_elements(self._project):
            if one.get("id") == element_id:
                return one
        return None

    @staticmethod
    def _hint_of(ids: list[str]) -> str:
        if not ids:
            return "当前**全部可见**（空列表 = 不按行动者过滤）。"
        return "仅这些行动者可见：" + "、".join(ids)

    def _say(self, message: str, error: bool = False) -> None:
        self._hint.setText(message)
        self._hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
