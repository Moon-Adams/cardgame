"""Visual language for the material workspace and its card dialogs."""
from string import Template

from PySide6.QtGui import QPalette, QColor
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QMenu

NUMBER_NAMES = {"rank": "点数", "cost": "费用", "attack": "攻击力", "health": "生命值", "defense": "防御力"}

# Window, sheet, ink, secondary, divider, action, on-action, selection, hover, stroke
THEMES = {
    "海盐": ("EEF5F4 FFFFFF 142C31 405C61 CCDCD9 086D63 FFFFFF D6EEE8 EBF7F3 6B8784", 12, 7),
    "纸墨": ("F5EFE5 FFFDF8 32251F 685247 E2D3C3 A23E28 FFFFFF F7DFD0 FCF0E5 927C6E", 4, 3),
    "蓝图": ("EDF2F9 FFFFFF 182B47 475D7B D1DCEE 244EB5 FFFFFF DDE8FC EEF4FF 7586A3", 2, 2),
    "夜航": ("121824 1B2433 ECF2FB AEBCD0 36455C A8BFFF 11203E 2B3A56 243149 697E9E", 9, 5),
}


def theme_name():
    return QApplication.instance().property("cardgameTheme") or "海盐"


def colors():
    return ["#" + token for token in THEMES[theme_name()][0].split()]


def current_style():
    theme = theme_name()
    bg, paper, ink, muted, line, accent, on, soft, hover, edge = colors()
    _, panel, radius = THEMES[theme]
    rule = "1px solid @accent" if theme == "纸墨" else "none"
    tab = "border:1px solid @accent;background:@soft;" if theme in ("纸墨", "夜航") else (
        "border-bottom:3px solid @accent;" if theme == "蓝图" else "border-bottom:2px solid @accent;")
    qss = """
QWidget { color:@ink; font:10pt "Microsoft YaHei UI"; }
QMainWindow, QWidget#workbench, QDialog, QMessageBox, QWidget#page { background:@bg; }
QWidget#library, QWidget#proof, QWidget#sheet, QFrame#assistantSidebar, QFrame#block {
    background:@paper; border:1px solid @line; border-radius:@panelpx; }
QLabel { background:transparent; }
QLabel#hero { font-size:24px; font-weight:700; }
QLabel#title { font-size:19px; font-weight:700; }
QLabel#muted, QPushButton#fold { color:@muted; }
QLabel#badge, QFrame#assistantContext { background:@soft; border-radius:@radiuspx; }
QLabel#badge { color:@accent; padding:5px 9px; }
QLabel#section { font-size:15px; font-weight:600; }
QLabel#scope { color:@accent; font-weight:600; }
QGroupBox { background:@paper; border:1px solid @line; border-radius:@panelpx;
            padding:30px 10px 8px; margin-top:2px; font-weight:600; }
QGroupBox::title { subcontrol-origin:margin; left:15px; top:10px; color:@ink; }
QPushButton { background:@paper; border:1px solid @line; border-radius:@radiuspx;
              min-height:22px; padding:@padpx 10px; color:@ink; }
QPushButton[toolbar="true"] { padding:4px 6px; }
QPushButton#fold { border:none; }
QPushButton#nav { text-align:left; background:transparent; padding:8px 14px; border:none; }
QPushButton#assistantToggle { color:@accent; border-color:@edge; font-weight:600; }
QPushButton:hover, QPushButton#nav:hover, QPushButton#fold:hover { background:@hover; border-color:@edge; }
QPushButton:pressed { background:@soft; }
QPushButton[accent="true"], QPushButton:default, QPushButton#assistantToggle:checked {
    background:@accent; border-color:@accent; color:@on; font-weight:600; }
QPushButton[accent="true"]:hover, QPushButton:default:hover { border-color:@ink; }
QPushButton:disabled { background:@bg; border-color:@line; color:@muted; }
QPushButton#appearance { padding-right:16px; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QListWidget, QTableWidget, QTreeWidget, QTextEdit {
    border:1px solid @edge; border-radius:@radiuspx; background:@paper;
    selection-background-color:@accent; selection-color:@on; padding:4px; }
QComboBox, QLineEdit, QSpinBox { min-height:21px; }
QComboBox QAbstractItemView, QMenu, QToolTip { background:@paper; color:@ink; border:1px solid @edge; }
QMenu::item { padding:6px 22px; }
QMenu::item:selected { background:@soft; color:@accent; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus,
QListWidget:focus, QTableWidget:focus { border:1px solid @accent; }
QLineEdit:disabled, QComboBox:disabled { color:@muted; background:@bg; }
QTableWidget { gridline-color:@line; alternate-background-color:@hover; }
QHeaderView::section { padding:6px; background:@soft; border:0; border-right:1px solid @paper; color:@ink; }
QListWidget#templates { padding:0; border:none; background:@paper; }
QListWidget#templates::item { padding:8px; border-radius:@radiuspx; margin:1px 0; }
QListWidget#templates::item:hover { background:@hover; }
QListWidget#templates::item:selected, QPushButton#nav:checked {
    background:@soft; color:@accent; font-weight:600; border:@rule; border-left:@track solid @accent; }
QScrollArea { border:none; background:transparent; }
QScrollArea > QWidget > QWidget, QTabWidget, QTabBar, QMenuBar, QMenuBar::item { background:@bg; }
QMenuBar::item:selected { background:@soft; }
QScrollBar { background:@bg; border:none; }
QScrollBar:vertical { width:12px; }
QScrollBar:horizontal { height:12px; }
QScrollBar::handle { background:@edge; border-radius:5px; margin:2px; min-width:20px; min-height:20px; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:none; }
QTabWidget::pane { border:0; background:@bg; }
QTabBar::tab { padding:8px 13px; color:@muted; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color:@accent; font-weight:600; @tab }
QTabBar::tab:hover { background:@hover; }
QSplitter::handle { background:@bg; }
QSplitter::handle:hover { background:@edge; }
QLabel[tone="error"] { color:@error; font-weight:600; }
QLabel[tone="ok"] { color:@accent; }
QLabel#badge[tone="pending"] { background:@soft; color:@ink; font-weight:600; }
"""
    qss = qss.replace("@tab", tab).replace("@rule", rule).replace("@track", "1px" if theme == "纸墨" else "3px")
    pad = 3 if theme == "蓝图" else 4
    error = "#FFABA6" if theme == "夜航" else "#AF342A"
    return Template(qss.replace("@", "$")).substitute(
        bg=bg, paper=paper, ink=ink, muted=muted, line=line, accent=accent, on=on,
        soft=soft, hover=hover, edge=edge, panelpx=f"{panel}px", radiuspx=f"{radius}px",
        padpx=f"{pad}px", error=error)


def tone(label, role):
    label.setProperty("tone", role)
    label.style().unpolish(label)
    label.style().polish(label)
    label.update()


def apply_theme(host):
    bg, paper, ink, muted, line, accent, on, soft, hover, edge = colors()
    palette = QPalette(QApplication.palette())
    for role, color in dict(Window=bg, Base=paper, AlternateBase=hover, Text=ink, WindowText=ink,
                            Button=paper, ButtonText=ink, Highlight=accent, HighlightedText=on,
                            PlaceholderText=muted, ToolTipBase=paper, ToolTipText=ink, Link=accent).items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    host.setPalette(palette)
    host.setStyleSheet(current_style())


def choose_theme(name):
    if name not in THEMES:
        raise ValueError(name)
    app = QApplication.instance()
    app.setProperty("cardgameTheme", name)
    for host in app.topLevelWidgets():
        if hasattr(host, "surface") and hasattr(host.surface, "appearance"):
            apply_theme(host)
            for item in host.surface.appearance.menu().actions():
                item.setChecked(item.data() == name)


def appearance_button():
    button = QPushButton("外观")
    button.setObjectName("appearance")
    button.setProperty("toolbar", True)
    menu = QMenu(button)
    for name in THEMES:
        item = menu.addAction("夜航 · 深色" if name == "夜航" else name)
        item.setData(name)
        item.setCheckable(True)
        item.setChecked(name == theme_name())
        item.triggered.connect(lambda checked, key=name: choose_theme(key))
    button.setMenu(menu)
    return button


def label(text, role):
    item = QLabel(text)
    item.setObjectName(role)
    return item


def style_dialog(dialog, title, hint=""):
    dialog.setStyleSheet(current_style())
    layout = dialog.layout()
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(9)
    layout.insertWidget(0, label(title, "title"))
    if not hint:
        return
    note = label(hint, "muted")
    note.setWordWrap(True)
    layout.insertWidget(1, note)
