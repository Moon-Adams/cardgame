"""Build a comparison from author inputs and play the resulting compiled flow."""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)
from .card_ui import label, style_dialog, tone
from python.author_agent.creation import edit
from python.author_agent.cycle_play import Match


def cycles(project):
    return [f for f in project["document"].get("flows", []) if "cardCycle" in f]


def _spin(maximum, value):
    box = QSpinBox()
    box.setRange(1, maximum)
    box.setValue(value)
    return box


class ScoreTarget(QLineEdit):
    """The document supports larger exact integers than a Qt spin box."""
    def setValue(self, value):
        self.setText(str(value))

    def value(self):
        text = self.text().strip()
        if not text.isdecimal() or len(text) > 16 or not 1 <= int(text) <= 9007199254740991:
            raise ValueError("获胜所需分数请填 1 到 9007199254740991 之间的整数。")
        return int(text)


class RoundEditor(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.source = project
        self.candidate = None
        self.setWindowTitle("抽牌与计分")
        self.resize(610, 540)
        box = QVBoxLayout(self)
        self.options = QComboBox()
        for flow in cycles(project):
            self.options.addItem(flow["id"], flow)
        self.options.addItem("添加比较流程", None)
        box.addWidget(self.options)
        area = QScrollArea()
        area.setWidgetResizable(True)
        pane = QWidget()
        form = QFormLayout(pane)
        area.setWidget(pane)
        box.addWidget(area, 1)
        self.form = form
        self.flow = QLineEdit("比较")
        self.players = (QLineEdit("甲"), QLineEdit("乙"))
        self.field = QLineEdit("点数")
        self.deck = QLineEdit()
        self.deck.setPlaceholderText("按牌序填写，每张牌一个数字，用空格或逗号分隔")
        self.deck.setText("1 2 3 4 5 6 7 8 9 10 11 12 13")
        form.addRow("流程名称", self.flow)
        for title, widget in zip(("玩家一", "玩家二"), self.players):
            form.addRow(title, widget)
        form.addRow("比较属性", self.field)
        form.addRow("整副牌", self.deck)
        self.awards = []
        for index, text in enumerate(("玩家一点数较大", "玩家二点数较大", "点数相同")):
            choice = QComboBox()
            choice.addItems(["玩家一得分", "玩家二得分", "双方不得分"])
            choice.setCurrentIndex(index)
            self.awards.append(choice)
            form.addRow(text, choice)
        self.points = _spin(10000, 1)
        form.addRow("每次得分", self.points)
        self.target = ScoreTarget("3")
        form.addRow("获胜所需分数", self.target)
        self.shuffle = QCheckBox("开局洗牌")
        self.shuffle.setChecked(True)
        form.addRow("", self.shuffle)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        form.addRow(self.summary)
        self.feedback = QLabel()
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        tone(self.feedback, "error")
        box.addWidget(self.feedback)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.apply_button = QPushButton("应用到工程")
        self.apply_button.setProperty("accent", True)
        self.apply_button.clicked.connect(self.apply_edit)
        buttons.addWidget(self.apply_button)
        box.addLayout(buttons)
        self.options.currentIndexChanged.connect(self.refresh)
        self.refresh()
        style_dialog(self, "抽牌与计分", "每轮每人抽一张。结算后移到弃牌区，发牌不足时回收弃牌并洗牌。")

    def refresh(self):
        old = self.options.currentData()
        for w in (self.flow, *self.players, self.field, self.deck, *self.awards, self.points):
            self.form.setRowVisible(w, old is None)
        self.feedback.clear()
        self.apply_button.setEnabled(True)
        if old is not None:
            rule = old["cardCycle"]
            self.target.setValue(rule["targetScore"])
            self.shuffle.setChecked(rule["shuffleFirst"])
            self.summary.setText("牌堆  " + rule["deck"] + "   弃牌区  " + rule["discard"]
                                 + "\n计分区  " + "、".join(rule["scoreRegions"])
                                 + "\n可在开局卡牌中改点数，在事件与对象动作中改计分方式。")
        else:
            self.summary.setText("流程名用作区域和卡牌的名称前缀。选好计分规则后可以继续单独编辑。")

    def build(self):
        flow = self.options.currentData()
        p = self.source
        if flow is None:
            name, field = self.flow.text().strip(), self.field.text().strip()
            field = {"点数":"rank", "费用":"cost", "攻击力":"attack", "生命值":"health"}.get(field, field)
            players = [w.text().strip() for w in self.players]
            parts = re.split(r"[，,、\s]+", self.deck.text().strip())
            if not all(re.fullmatch(r"[+-]?\d+", v) for v in parts):
                raise ValueError("整副牌请填写整数，数字之间用空格或逗号隔开。")
            values = [int(v) for v in parts]
            if len(set(values)) < 2 and self.awards[2].currentIndex() == 2:
                raise ValueError("所有点数都相同，请增加其他点数或设置平局得分。")
            areas = [f"{name}_{player}" for player in players]
            awards = [(areas+[""])[combo.currentIndex()] for combo in self.awards]
            if not any(awards):
                raise ValueError("请至少设置一种可以得分的结果。")
            shared = dict(players=players, areas=areas, field=field)
            piles = dict(deck=name+"_牌堆", discard=name+"_弃牌")
            p = edit(p, "create_draw_table", dict(**shared, **piles, template=name+"_卡", values=values))
            p = edit(p, "create_comparison_flow", dict(**shared, flow_id=name,
                                                       awards=awards, points=self.points.value()))
            args = dict(flow_id=name, **piles, score_regions=areas)
            if not p["document"].get("resultViews"):
                p = edit(p, "edit_result_view", dict(operation="apply", fields=[
                    dict(source="score", visibleTo="public", regionId=area) for area in areas]))
        else:
            rule = flow["cardCycle"]
            args = dict(flow_id=flow["id"], deck=rule["deck"], discard=rule["discard"],
                        score_regions=rule["scoreRegions"], input_round=rule["inputRound"],
                        end_events=rule["endEvents"])
        args.update(target_score=self.target.value(), shuffle_first=self.shuffle.isChecked())
        return edit(p, "configure_card_cycle", args)

    def apply_edit(self):
        try:
            candidate = self.build()
            match = Match(candidate, self.options.currentText() if self.options.currentData()
                          else self.flow.text().strip())
            match.close()
        except (ValueError, TypeError, KeyError) as error:
            self.feedback.setText(str(error))
            return
        self.candidate = candidate
        self.accept()


class RoundPlay(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("逐轮试玩")
        self.resize(690, 475)
        self.project = project
        self.match = None
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.flow = QComboBox()
        self.flow.addItems([item["id"] for item in cycles(project)])
        row.addWidget(self.flow, 1)
        reset = QPushButton("重新开局")
        reset.clicked.connect(self.start)
        row.addWidget(reset)
        layout.addLayout(row)
        self.score = label("", "hero")
        self.status = QLabel()
        for item in (self.score, self.status):
            item.setTextFormat(Qt.TextFormat.PlainText)
            item.setWordWrap(True)
            layout.addWidget(item)
        self.history = QListWidget()
        layout.addWidget(self.history, 1)
        footer = QHBoxLayout()
        self.step = QPushButton("抽牌并结算本轮")
        self.step.setProperty("accent", True)
        self.step.clicked.connect(self.advance)
        footer.addWidget(self.step)
        footer.addStretch()
        close = QPushButton("返回编辑器")
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        layout.addLayout(footer)
        self.flow.currentIndexChanged.connect(self.start)
        style_dialog(self, "逐轮试玩")
        self.start()

    def start(self):
        if self.match:
            self.match.close()
            self.match = None
        self.step.setEnabled(False)
        self.history.clear()
        self.score.clear()
        try:
            self.match = Match(self.project, self.flow.currentText())
        except (ValueError, TypeError, KeyError) as error:
            self.status.setText(str(error))
            return
        self.names = dict(zip(self.match.policy.hands, self.match.waiting["players"]))
        self.show_score({s:0 for s in self.match.policy.scores})
        self.status.setText(f"先到 {self.match.policy.threshold} 分获胜。点下方按钮开始第一轮。")
        self.step.setEnabled(True)

    def show_score(self, scores):
        self.score.setText("     ".join(f"{self.names.get(key, key)}   {value}" for key,value in scores.items()))

    def advance(self):
        try:
            row = self.match.next_round()
        except ValueError as error:
            self.status.setText(str(error))
            self.step.setEnabled(False)
            return
        self.show_score(row["scores"])
        cards = "   ".join(f"{c['player']}  " + "、".join(
            f"{dict(rank='点数', cost='费用', attack='攻击力', health='生命值').get(k,k)} {v}" for k,v in c["values"].items() if type(v) is int) for c in row["cards"])
        self.history.insertItem(0, f"第 {row['round']} 轮    {cards}    比分 "
            + " : ".join(map(str, row["scores"].values())) + ("    回收洗牌" if row["recycled"] else ""))
        if row["ended"]:
            winners = [self.names.get(k,k) for k,v in row["scores"].items() if v >= self.match.policy.threshold]
            self.status.setText(f"对局结束，{'、'.join(winners)} 获胜。")
            self.step.setEnabled(False)
        else:
            self.status.setText(f"已结算 {row['round']} 轮，下一轮已经发牌。牌堆剩余 {row['remaining']} 张。")

    def done(self, result):
        if self.match:
            self.match.close()
            self.match = None
        super().done(result)
