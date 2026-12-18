"""Compose the complete four-seat variant and export it using the native Qt editor."""

from copy import deepcopy
from pathlib import Path
from runpy import run_path
from unittest.mock import patch

from rules_v1.query.tile_score import HAN
from tests.rules_v1.scenarios.riichi_east.scenario import NAME, make_project as make_opening


TITLE = NAME + "·全局"
SEATS = dict(zip("ABCD", ("青松", "白鹭", "丹枫", "紫竹")))


def make_project():
    _, editor = make_opening()
    doc = editor["document"]
    doc.update(packageId="g05-riichi-east-full", metadata=dict(name=TITLE))
    setup = doc["initialSetup"]
    setup["tableSetup"]["seats"] = dict(SEATS)
    for row in doc["definitions"]:
        player = row["id"]
        if row["kind"] == "player":
            row["name"] = SEATS[player]
        elif player[0] in SEATS and player[1:] in ("手牌", "牌河", "副露"):
            row["name"] = SEATS[player[0]] + player[1:]
    policy = setup["turnPolicy"]
    policy["rules"]["settlement"] = dict(target=30000, deposit=1000, honors=list("东南西北白发中"),
                                         han=dict(HAN))
    public = dict(kind="public")
    metrics = ("winner", "reason", *(f"total:{p}" for p in SEATS), *(f"rank:{p}" for p in SEATS))
    setup["observerRules"] = [dict(kind="result", id="final", audience=public,
                                     fields=dict.fromkeys(metrics, public))]
    return editor


def configure_in_qt(expected):
    """Enable settlement through the ordinary rule dialog and apply a full edit."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDialog
    from native_author.turn_policy_dialog import TurnPolicyDialog
    from native_author.wall_fields import WallYakuDialog

    draft = deepcopy(expected)
    rule = draft["document"]["initialSetup"]["turnPolicy"]["rules"]
    settlement = rule.pop("settlement")
    dialog = TurnPolicyDialog(draft)
    dialog.tabs.setCurrentWidget(dialog.parameters)
    dialog.show()
    fields = dialog.editors["wall-play/1"]
    fields.settlement.setChecked(True)
    fields.target.setValue(settlement["target"])
    fields.deposit.setValue(settlement["deposit"])
    fields.honors.setText("，".join(settlement["honors"]))

    def set_yaku(yaku):
        yaku.show()
        enabled = set(rule["yakuDeclarations"])
        for role, (item, spin) in yaku.rows.items():
            item.setCheckState(Qt.CheckState.Checked if role in enabled else Qt.CheckState.Unchecked)
            if spin is not None:
                spin.setValue(settlement["han"][role])
        yaku.accept()
        return yaku.result()

    with patch.object(WallYakuDialog, "exec", new=set_yaku):
        fields.yaku_button.click()
    dialog.confirm.click()
    assert dialog.result() == QDialog.DialogCode.Accepted, dialog.notice.text()
    result = dialog.value.package
    assert result == expected
    dialog.close()
    return result


if __name__ == "__main__":
    import sys
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    expected = make_project()
    variant = deepcopy(expected)
    rules = variant["document"]["initialSetup"]["turnPolicy"]["rules"]
    settings = rules["settlement"]
    settings.update(target=31000, deposit=1200, honors=list("南东北西白发中"))
    settings["han"]["平和"] = 2
    rules["yakuDeclarations"].remove("一发")
    configure_in_qt(variant)
    helper = Path(__file__).resolve().parents[4] / "reports/codex/initial-demo/lg2/p10/export_qt.py"
    run_path(str(helper))["save_export"](configure_in_qt(expected), sys.argv[1], TITLE)
