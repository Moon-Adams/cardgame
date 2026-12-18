"""Load the original author documents behind the eight legacy editor buttons."""

from dataclasses import dataclass
from pathlib import Path

from . import rules_document as rd


@dataclass(frozen=True)
class LegacySample:
    package_id: str
    title: str
    version: str
    purpose: str
    run_note: str

    @property
    def label(self) -> str:
        return f"{self.title}（{self.version}）"


SAMPLES = (
    LegacySample(
        "demo-method", "方法示例", "0.2.0",
        "检查 table 上的 ev1 和 Z.FACE 调用 flipB。",
        "选择「方法试玩」，流程 main，调用 flipB，区域 table，成员 a,b,c。",
    ),
    LegacySample(
        "demo-input", "输入示例", "0.2.0",
        "p1、p2 各提交 answer，以 p1.answer < p2.answer 决定是否转到 s2。",
        "选择「首个输入轮」，流程 main，给 p1.answer 填 1，p2.answer 填 2。",
    ),
    LegacySample(
        "demo-capacity-multi", "多区域容量示例", "0.2.0",
        "对照 tableA 的容量 3 和 tableB 的容量 1，成员为 a、b、c。",
        "选择「只初始化」，流程 main，区域 tableA，成员 a,b,c。换成 tableB 可查看超容量诊断。",
    ),
    LegacySample(
        "demo-query-multi", "多查询示例", "0.2.0",
        "qA 和 qB 共用节点名，分别负责 main 的 s1→s2 和 s2→s3。",
        "选择「条件试玩（pc）」，流程 main，输入 1,3,5 观察三轮的状态。",
    ),
    LegacySample(
        "demo-flow-multi", "多流程示例", "0.2.0",
        "flowA 和 flowB 各保存自己的状态顺序和查询出口。",
        "选择「条件试玩（pc）」，分别选 flowA、flowB，输入 3 比较各自的目标状态。",
    ),
    LegacySample(
        "demo-collection", "集合判定示例", "0.2.0",
        "集合 [3,3] 通过 all_equal 决定是否转到 s2。",
        "选择「条件试玩（pc）」，流程 main，输入 0。",
    ),
    LegacySample(
        "demo-collection-aggregate", "数量/极值示例", "0.2.0",
        "集合 [3,3,4] 经 count 得到 3，达到阈值后转到 s2。",
        "选择「条件试玩（pc）」，流程 main，输入 0。",
    ),
    LegacySample(
        "demo-consecutive-numeric", "数值连续示例", "0.2.1",
        "[3,4,5] 经 consecutive_numeric 按数值步长 1 判断。",
        "选择「条件试玩（pc）」，流程 main，输入 0。",
    ),
)
_SAMPLE_DIR = Path(__file__).resolve().parent / "examples" / "legacy"


def load_sample(package_id: str) -> dict:
    """Read a fresh candidate with the same strict reader used to open a project."""
    sample = next((item for item in SAMPLES if item.package_id == package_id), None)
    if sample is None:
        raise ValueError(f"没有旧网页示例「{package_id}」。")
    try:
        text = (_SAMPLE_DIR / f"{sample.package_id}.json").read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise ValueError(f"{sample.label}无法读取：{error}") from error
    result = rd.read_rules_project(text)
    if not result.ok:
        problems = "\n".join(str(problem) for problem in result.diagnostics[:4])
        raise ValueError(f"{sample.label}未通过工程校验：\n{problems}")
    project = result.package
    document = project["document"]
    if (project["formatVersion"] != rd.RULES_FORMAT_VERSION
            or document["packageId"] != sample.package_id
            or document["schemaVersion"] != sample.version):
        raise ValueError(f"{sample.label}的工程身份或规则版本与随附示例不一致。")
    return project


def choose_sample(parent) -> dict | None:
    """Offer the eight original samples and return a validated candidate or None."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QComboBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout,
    )

    dialog = QDialog(parent)
    dialog.setWindowTitle("载入旧网页示例")
    layout = QVBoxLayout(dialog)
    label = QLabel("示例", dialog)
    picker = QComboBox(dialog)
    label.setBuddy(picker)
    picker.setAccessibleName("旧网页示例")
    for sample in SAMPLES:
        picker.addItem(sample.label)
    details = QLabel(dialog)
    details.setWordWrap(True)
    details.setTextFormat(Qt.TextFormat.PlainText)

    def describe(index: int) -> None:
        sample = SAMPLES[index]
        details.setText(f"{sample.purpose}\n{sample.run_note}")

    describe(0)
    picker.currentIndexChanged.connect(describe)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        dialog,
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("载入副本")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    guide = QLabel("载入后到「运行调试」，先点「编译当前工程」，再点「试跑上次编译…」。", dialog)
    guide.setWordWrap(True)
    for widget in (label, picker, details, guide, buttons):
        layout.addWidget(widget)
    picker.setFocus()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    package_id = SAMPLES[picker.currentIndex()].package_id
    dialog.deleteLater()
    if not accepted:
        return None
    try:
        return load_sample(package_id)
    except ValueError as error:
        QMessageBox.warning(parent, "示例无法载入", str(error))
        return None

