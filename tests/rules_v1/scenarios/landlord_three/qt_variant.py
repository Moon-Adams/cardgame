"""Exercise the normal Qt author dialog and replay a capped settlement."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from native_author.trick_fields import PatternOptions
from native_author.turn_policy_dialog import TurnPolicyDialog
from tests.rules_v1.scenarios.landlord_three.scenario import export, make_project
from tests.rules_v1.scenarios.landlord_three.test_landlord_full import LandlordSpringTests


def main():
    app = QApplication.instance() or QApplication([])
    material, editor = make_project(True)
    dialog = TurnPolicyDialog(editor)
    dialog.show()
    fields = dialog.editors["trick/1"]

    def set_bomb_factor():
        modal = app.activeModalWidget()
        if not isinstance(modal, PatternOptions):
            if modal is not None:
                modal.reject()
            return
        bomb = next(index for index, pattern in enumerate(modal.patterns) if pattern["id"] == "四炸")
        modal.table.cellWidget(bomb, 2).setText("10")
        modal.accept()

    QTimer.singleShot(0, set_bomb_factor)
    fields.pattern_options.click()
    dialog.accept()
    assert dialog.value.ok, dialog.value.diagnostics
    variant = dialog.value.package
    rules = variant["document"]["initialSetup"]["turnPolicy"]["rules"]
    assert rules["scoring"]["patternFactors"]["四炸"] == 10

    with TemporaryDirectory() as folder:
        export((material, variant), folder, "倍率验证")
        saved = json.loads((Path(folder) / "倍率验证·工程.json").read_bytes())
        saved_rules = saved["document"]["initialSetup"]["turnPolicy"]["rules"]
        assert saved_rules["scoring"]["patternFactors"]["四炸"] == 10

        class CappedSpring(LandlordSpringTests):
            package = Path(folder) / "倍率验证·玩家.json"
            after_bomb = 10
            final_multiplier = 16
            expected_scores = {"total:A": 96, "total:B": -48, "total:C": -48}

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(CappedSpring)
        return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(not main())
