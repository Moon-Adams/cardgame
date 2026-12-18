"""原生物料编辑器的后续类别入口。

C368 `QA-NONCARD-NAV01`：v1 固定列出六个"待补专属编辑页面"标签，但这些类别
（地图、棋子、旗帜与设施、资源/骰子/标记）已在本窗口交付真实编辑入口，
菜单与实际能力不一致。现在只列**确实还没有专属编辑器**的项；已交类别给出
可点击的入口，直接调窗口已有的打开动作。
"""
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

# 未交专属编辑器的类别（按排期后续工单补齐后从这里删除）
PENDING_LABELS: tuple[str, ...] = ()

# 已交入口：(菜单文字, MaterialWindow 上的动作方法名)
DELIVERED_ENTRIES: tuple[tuple[str, str], ...] = (
    ("地图定义…", "open_map_editor"),
    ("棋子定义…", "open_pawn_editor"),
    ("旗帜/设施定义…", "open_site_editor"),
    ("资源/骰子/标记…", "open_family_editor"),
)


def add_material_roadmap(window):
    page = QDialog(window)
    page.setWindowTitle("物料类别")
    layout = QVBoxLayout(page)
    if PENDING_LABELS:
        layout.addWidget(QLabel("卡牌优先开发。以下类别待补专属编辑页面。"))
        for name in PENDING_LABELS:
            layout.addWidget(QLabel(name))
    else:
        layout.addWidget(QLabel("下列类别已有专属编辑页面，可直接进入。"))
    close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(page.close)
    layout.addWidget(close)
    existing = getattr(window, "material_menu", None)
    if existing is not None:
        menu = existing
    else:
        menu = window.menuBar().addMenu("物料")
        window.material_menu = menu
    for label, action_name in DELIVERED_ENTRIES:
        handler = getattr(window, action_name, None)
        if callable(handler):
            menu.addAction(label, lambda _checked=False, run=handler: window._open_in_package(run))
    if PENDING_LABELS:
        menu.addAction("待补物料…", page.open)
