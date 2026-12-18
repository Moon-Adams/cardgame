"""Build the independently editable G05B project and export through Qt."""

from copy import deepcopy
from unittest.mock import patch

from tests.rules_v1.scenarios.card_project import export, face, project

NAME = "东风牌桌"
LABELS = dict(zip("ABCD", ("东家", "南家", "西家", "北家")))
DECK, DEAD_WALL, INDICATORS = "活牌墙", "未揭示王牌", "公开宝牌指示"
SUITS = {"万": "#8c3838", "筒": "#1f5563", "索": "#305c43"}
HONORS = ("东", "南", "西", "北", "白", "发", "中")
YAKU = (
    "立直", "一发", "门清自摸", "断幺九", "平和", "一杯口", "座风", "场风", "白", "发", "中",
    "抢杠", "岭上", "海底", "河底", "双立直", "七对", "对对", "三暗刻", "三杠", "三色同刻",
    "混老头", "小三元", "三色同顺", "一气通贯", "混全带幺九", "二杯口", "纯全带幺九",
    "混一色", "清一色", "国士", "四暗刻", "大三元", "小四喜", "大四喜", "字一色", "绿一色",
    "清老头", "九莲", "四杠", "天和", "地和",
)


def make_tiles():
    cards, assets = [], []
    suits = [*SUITS, "字"]

    def add(suit, rank, label, color):
        kind = f"牌{label}"
        attrs = {
            "花色": dict(type="enum", enumValues=suits, default=suit),
            "牌面": dict(type="integer", default=rank) if type(rank) is int else
            dict(type="enum", enumValues=list(HONORS), default=rank),
        }
        assets.append(face(kind, label, color, attrs))
        cards.extend(dict(id=f"{kind}-{copy}", definitionId=kind) for copy in range(1, 5))

    for suit, color in SUITS.items():
        for rank in range(1, 10):
            add(suit, rank, f"{rank}{suit}", color)
    for rank in HONORS:
        add("字", rank, rank, {"中": "#8c3838", "发": "#305c43"}.get(rank, "#4f4b64"))
    return cards, assets


def make_project():
    cards, assets = make_tiles()
    rule = dict(kind="wall-play/1", deck=DECK, discard="A牌河", handSize=13,
                deadWall=DEAD_WALL, indicatorRegion=INDICATORS,
                replacementCount=4, indicatorPairs=5, copiesPerTile=4, initialPoints=25000,
                tileSuitField="花色", tileRankField="牌面", sequenceSuits=list(SUITS),
                yakuDeclarations=list(YAKU))
    material, editor = project(NAME, LABELS, assets, cards, rule, "79087228-188c-49af-b01a-e81384e548bb")
    doc = editor["document"]
    setup = doc["initialSetup"]
    for seat in rule["seats"]:
        player = seat["playerId"]
        seat.update(riverId=f"{player}牌河", meldId=f"{player}副露")
    rule.pop("discard")
    zones = {DEAD_WALL: DEAD_WALL, INDICATORS: INDICATORS}
    for seat in rule["seats"]:
        player = seat["playerId"]
        zones[seat["riverId"]] = LABELS[player] + "牌河"
        zones[seat["meldId"]] = LABELS[player] + "副露"
    next(row for row in doc["definitions"] if row["id"] == "A牌河")["name"] = zones.pop("A牌河")
    doc["definitions"].extend(dict(id=key, kind="region", name=label, fields=["members"],
                                   body=dict(capacities=dict(members=len(cards))))
                              for key, label in zones.items())
    options = setup["matchOptions"]
    options["regions"][DEAD_WALL] = deepcopy(options["regions"][DECK])
    options["playerCount"] = dict(min=4, max=4)
    return material, editor


def configure_in_qt(editor):
    """Apply settings using the same editor dialog and seat bindings as an author."""
    from PySide6.QtWidgets import QDialog
    from native_author.turn_policy_dialog import SeatBindingsDialog, TurnPolicyDialog

    draft = deepcopy(editor)
    expected = draft["document"]["initialSetup"].pop("turnPolicy")["rules"]
    dialog = TurnPolicyDialog(draft)
    dialog.kind.setCurrentIndex(dialog.kind.findData("wall-play/1"))
    fields = dialog.editors["wall-play/1"]
    for key, combo in fields.selectors.items():
        combo.setCurrentIndex(combo.findData(expected[key]))
    for key, (field, _, _) in fields.numbers.items():
        field.setText(str(expected[key]))
    fields.sequence.setText("，".join(expected["sequenceSuits"]))
    fields.yaku.setPlainText("\n".join(expected["yakuDeclarations"]))

    def configure_seats(seat_dialog):
        seat_dialog.show()
        for bindings, seat in zip(seat_dialog.bindings, expected["seats"], strict=True):
            for key, combo in bindings.items():
                combo.setCurrentIndex(combo.findData(seat[key]))
        seat_dialog.accept()
        return seat_dialog.result()

    dialog.show()
    with patch.object(SeatBindingsDialog, "exec", new=configure_seats):
        fields.seat_button.click()
    dialog.confirm.click()
    assert dialog.result() == QDialog.DialogCode.Accepted, dialog.notice.text()
    assert dialog.value.package == editor
    dialog.close()
    return dialog.value.package


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    material, editor = make_project()
    export((material, configure_in_qt(editor)), sys.argv[1], NAME)
