"""Choose the first recipient for an open local play session."""
from PySide6.QtWidgets import QInputDialog, QWidget


def select_first_seat(seats: tuple[str, ...],
                      parent: QWidget | None = None) -> str | None:
    """Return the selected seat from the actual waiting round, or None on cancel."""
    if not seats:
        return None
    seat, accepted = QInputDialog.getItem(
        parent, "同设备试玩", "请选择第一位接手玩家", list(seats), 0, False)
    return seat if accepted else None
