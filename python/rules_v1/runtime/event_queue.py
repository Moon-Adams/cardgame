"""事件队列（P3）：当前完整事件完成后才处理下一项。"""
from __future__ import annotations

from dataclasses import dataclass, field

from rules_v1.domain.errors import BusinessFailure


@dataclass
class EventQueue:
    """按稳定执行序处理事项；active 未结清前不得启动下一项。"""
    pending: list[str] = field(default_factory=list)
    active: str | None = None

    def start_next(self) -> str:
        if self.active is not None:
            raise BusinessFailure("RUNTIME-004", f"active event {self.active} not complete")
        if not self.pending:
            raise BusinessFailure("RUNTIME-004", "queue empty")
        self.active = self.pending.pop(0)
        return self.active

    def complete(self) -> None:
        self.active = None

    def has_pending(self) -> bool:
        return bool(self.pending)


__all__ = ["EventQueue"]
