"""Author-only record of successful collection writes, in execution order."""
from PySide6.QtWidgets import QDialog, QVBoxLayout, QListWidget, QPlainTextEdit, QPushButton
from .card_ui import style_dialog
from .input_dialog import _live_session


def describe(batch):
    lines = [f"事件　{batch['eventId']}　·　查询　{batch['queryId']}",
             f"处理 {len(batch['outputs'])} 项　·　计算量 {batch['operations']}", ""]
    for i, outputs in enumerate(batch["outputs"], 1):
        for name, target in outputs.items():
            lines.append(f"{i}.　{name}　{target['instanceId']}")
    for item in batch["disclosures"]:
        lines.append(f"\n告知「{item['group']}」")
        for key, value in item["fields"].items():
            text = "、".join(map(str, value)) if isinstance(value, list) else str(value)
            lines.append(f"{key}　{text}")
    return "\n".join(lines)


def show_batches(window):
    session = _live_session(window, window._debug_session)
    if session is None:
        window._set_status("请先用当前工程编译并开局。", error=True)
        return
    history = session.runtime.state.batch_history
    dialog = QDialog(window)
    dialog.resize(580, 460)
    layout = QVBoxLayout(dialog)
    style_dialog(dialog, "批量操作记录", "选择一次已提交的操作，查看处理顺序和告知玩家的内容。")
    rows = QListWidget()
    rows.setMaximumHeight(130)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    details.setPlaceholderText("本局还没有提交批量操作。可在事件调试中查看执行结果。")
    for n, batch in enumerate(history, 1):
        stage = "支付" if batch["segment"] == "payment" else "结果"
        rows.addItem(f"{n}　{batch['batchId']}　·　{stage}　·　{len(batch['outputs'])} 项")
    rows.currentRowChanged.connect(lambda i: details.setPlainText(describe(history[i]) if i >= 0 else ""))
    if history:
        rows.setCurrentRow(len(history)-1)
    layout.addWidget(rows)
    layout.addWidget(details)
    close = QPushButton("返回调试")
    close.clicked.connect(dialog.accept)
    layout.addWidget(close)
    dialog.exec()
    dialog.deleteLater()
