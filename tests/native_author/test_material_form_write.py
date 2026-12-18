"""M024 卡模板形态写权限（`material_form_write` + 物料窗入口）。

依据：C383 派工与 C378 [实施依据](../../../reports/codex/TASK-00-15/20261208-round378/m024-interface.md)。
形状取自真实夹具 `tests/rules_v1/runtime/test_published_example_r268.py`
（`cardAttributes.rank.writes["T.FORM"]=["set"]`、`cardForms.transitions` 里
`plain→strong` 把 `rank` 置 8）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_form_write
```
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402
from native_author import material_form_write as mfw  # noqa: E402


def example_package() -> dict:
    """与 C378 夹具同样输入的物料包。"""
    return {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": "flip-example", "revision": 1,
        "materials": [
            {"kind": "material", "id": "playingCard", "body": {
                "materialKind": "card",
                "appearance": {"version": "1.0.0", "forms": [
                    {"formId": "plain",
                     "faces": [{"faceId": "front", "style": {"text": "p"}}]},
                    {"formId": "strong",
                     "faces": [{"faceId": "front", "style": {"text": "s"}}]},
                ]},
                "cardAttributes": {
                    "rank": {"type": "integer", "default": 3,
                             "integerMin": 0, "integerMax": 10,
                             "writes": {"T.FORM": ["set"]}},
                },
                "cardForms": {"initial": "plain", "transitions": [
                    {"from": "plain", "to": "strong", "set": {"rank": 8}},
                ]},
            }},
            {"kind": "material", "id": "table",
             "body": {"materialKind": "region", "fields": ["members"]}},
        ],
        "assets": [], "files": [],
        # 物料包 schema 要求 dependencies（真实夹具里也有），不能漏
        "dependencies": {"methods": [], "markers": [], "events": [],
                         "definitions": []},
    }


def no_transition_package() -> dict:
    package = example_package()
    package["materials"][0]["body"]["cardForms"]["transitions"] = []
    return package


class GrantsTests(unittest.TestCase):
    def test_reads_enabled_and_transition_site(self) -> None:
        got = mfw.form_write_grants(example_package(), "playingCard")
        self.assertEqual(got["diagnostics"], [])
        rank = got["fields"]["rank"]
        self.assertTrue(rank["enabled"], "夹具里 rank 已授权")
        self.assertEqual(rank["transitions"],
                         ["body.cardForms.transitions[0].set.rank"],
                         "要能显示 plain→strong 改 rank 的依赖")

    def test_unknown_template(self) -> None:
        got = mfw.form_write_grants(example_package(), "nope")
        self.assertTrue(got["diagnostics"])
        self.assertIn("没有模板", str(got["diagnostics"][0]))

    def test_non_card_template_reported(self) -> None:
        got = mfw.form_write_grants(example_package(), "table")
        self.assertTrue(got["diagnostics"])
        self.assertIn("不是卡模板", str(got["diagnostics"][0]))


class CancelTests(unittest.TestCase):
    def test_cancel_blocked_while_transition_consumes(self) -> None:
        """取消仍被变换消费的授权：报出具体变换位置并**保留输入**。"""
        package = example_package()
        before = json.dumps(package, sort_keys=True)
        result = mfw.set_form_write(package, "playingCard", "rank", False)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        message = str(result.diagnostics[0])
        self.assertIn("仍被形态变换消费", message)
        self.assertIn("transitions[0].set.rank", message)
        self.assertEqual(json.dumps(package, sort_keys=True), before,
                         "输入必须原样保留")

    def test_cancel_works_after_transition_removed(self) -> None:
        result = mfw.set_form_write(no_transition_package(), "playingCard",
                                    "rank", False)
        self.assertTrue(result.ok, result.diagnostics)
        attribute = result.package["materials"][0]["body"]["cardAttributes"]["rank"]
        self.assertNotIn("T.FORM", attribute.get("writes") or {})


class GrantTests(unittest.TestCase):
    def test_enable_adds_set(self) -> None:
        package = no_transition_package()
        package["materials"][0]["body"]["cardAttributes"]["rank"].pop("writes")
        result = mfw.set_form_write(package, "playingCard", "rank", True)
        self.assertTrue(result.ok, result.diagnostics)
        attribute = result.package["materials"][0]["body"]["cardAttributes"]["rank"]
        self.assertEqual(attribute["writes"]["T.FORM"], ["set"])

    def test_preserves_other_method_permissions(self) -> None:
        """**保留其他方法权限**。"""
        package = no_transition_package()
        package["materials"][0]["body"]["cardAttributes"]["rank"]["writes"] = {
            "T.FORM": ["set"], "M.INIT": ["replace"]}
        result = mfw.set_form_write(package, "playingCard", "rank", False)
        self.assertTrue(result.ok, result.diagnostics)
        writes = result.package["materials"][0]["body"]["cardAttributes"]["rank"]["writes"]
        self.assertEqual(writes, {"M.INIT": ["replace"]},
                         "别的权限要原样留着，只去掉 T.FORM 的 set")

    def test_preserves_unknown_fields(self) -> None:
        """**保留未知字段**。"""
        package = no_transition_package()
        attribute = package["materials"][0]["body"]["cardAttributes"]["rank"]
        attribute["totallyUnknown"] = {"deep": [1, 2]}
        result = mfw.set_form_write(package, "playingCard", "rank", False)
        self.assertTrue(result.ok, result.diagnostics)
        kept = result.package["materials"][0]["body"]["cardAttributes"]["rank"]
        self.assertEqual(kept["totallyUnknown"], {"deep": [1, 2]})

    def test_enable_is_idempotent(self) -> None:
        package = example_package()
        result = mfw.set_form_write(package, "playingCard", "rank", True)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(
            result.package["materials"][0]["body"]["cardAttributes"]["rank"]
            ["writes"]["T.FORM"], ["set"], "已授权再开启不该重复追加")


class DiagnosticTests(unittest.TestCase):
    def test_unknown_template(self) -> None:
        result = mfw.set_form_write(example_package(), "nope", "rank", True)
        self.assertFalse(result.ok)
        self.assertIn("没有模板", str(result.diagnostics[0]))

    def test_unknown_field(self) -> None:
        result = mfw.set_form_write(example_package(), "playingCard", "nope", True)
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("没有字段", message)
        self.assertIn("rank", message, "要列出已声明字段")

    def test_non_card(self) -> None:
        result = mfw.set_form_write(example_package(), "table", "members", True)
        self.assertFalse(result.ok)
        self.assertIn("不是卡模板", str(result.diagnostics[0]))

    def test_enabled_must_be_bool(self) -> None:
        result = mfw.set_form_write(example_package(), "playingCard", "rank", 1)
        self.assertFalse(result.ok)
        self.assertIn("布尔", str(result.diagnostics[0]))

    def test_input_not_mutated(self) -> None:
        package = example_package()
        before = json.dumps(package, sort_keys=True)
        mfw.set_form_write(package, "playingCard", "rank", False)
        self.assertEqual(json.dumps(package, sort_keys=True), before)


class SaveReopenTests(unittest.TestCase):
    def test_grant_survives_save_and_reopen(self) -> None:
        result = mfw.set_form_write(no_transition_package(), "playingCard",
                                    "rank", False)
        self.assertTrue(result.ok, result.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m024fw_"))
        try:
            target = directory / "形态 物料.json"
            saved = md.save_material_package(result.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            rank = back.package["materials"][0]["body"]["cardAttributes"]["rank"]
            self.assertNotIn("T.FORM", rank.get("writes") or {},
                             "保存重开后关闭状态要保持")
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.windows = []

    def tearDown(self) -> None:
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass

    def open_window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        window.applied = md._deep_copy(example_package())
        window._refresh_all() if hasattr(window, "_refresh_all") else None
        window.show()
        self.application.processEvents()
        return window

    def test_button_exists_and_enabled(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        buttons = {one.text(): one for one in window.findChildren(QPushButton)}
        self.assertIn("形态写权限…", buttons, "物料窗要有这个入口")
        self.assertTrue(buttons["形态写权限…"].isEnabled(),
                        "这是已支持的能力，不该像占位按钮那样禁用")

    def test_candidates_are_cards_with_fields(self) -> None:
        window = self.open_window()
        ids = [one[0] for one in window.card_template_choices()]
        self.assertIn("playingCard", ids)
        self.assertNotIn("table", ids, "区域不是卡模板")

    def test_no_project_refused(self) -> None:
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        self.assertFalse(window.edit_form_write_dialog())


class CompileObservationTests(unittest.TestCase):
    """C383 的最后一项：**经规则工程采用并编译观察 rank 权限**。

    这是决定性的对照——我的函数写出的授权必须正是编译器读取的那一项。
    """

    @classmethod
    def setUpClass(cls) -> None:
        from rules_v1.compiler.compile import AuthorPackage
        cls.AuthorPackage = AuthorPackage

    def _package(self, writes):
        import copy as _copy
        card = _copy.deepcopy(example_package()["materials"][0])
        attribute = card["body"]["cardAttributes"]["rank"]
        if writes is None:
            attribute.pop("writes", None)
        else:
            attribute["writes"] = writes
        return self.AuthorPackage(
            schemaVersion="0.2.9", semanticVersion="0.2.9",
            packageId="flip-example", revision=1, metadata={"name": "flip"},
            definitions=[card, {"kind": "region", "id": "table",
                                "fields": ["members"]}],
            flows=[], events=[], invocations=[], queries=[], patterns=[],
            assets=[], presentation={"layouts": []},
            initialSetup={
                "cards": [{"id": "left", "definitionId": "playingCard"},
                          {"id": "right", "definitionId": "playingCard"}],
                "players": [], "regions": []},
            resultViews=[], autoChainStepLimit=None)

    def _catalog(self):
        path = (ROOT / "packages/contracts/schema/rules-v1/0.2.9"
                / "method-catalog.json")
        cargo = json.loads(path.read_text(encoding="utf-8"))
        profile = cargo.get("capabilityProfile") or cargo.get("composeConfigs") or {}
        return cargo, profile

    def test_granted_compiles(self) -> None:
        """由 `set_form_write` 开启后的授权能被真实编译接受。"""
        from rules_v1.compiler.compile import compile_package
        granted = mfw.set_form_write(example_package(), "playingCard",
                                     "rank", True)
        self.assertTrue(granted.ok, granted.diagnostics)
        writes = (granted.package["materials"][0]["body"]
                  ["cardAttributes"]["rank"]["writes"])
        catalog, profile = self._catalog()
        compiled, diagnostics = compile_package(
            self._package(writes), catalog, profile)
        self.assertIsNotNone(
            compiled, [str(one) for one in (diagnostics or [])][:3])
        text = json.dumps(compiled, default=str)
        self.assertIn("rank", text)
        self.assertIn("T.FORM", text)

    def test_without_grant_compile_fails(self) -> None:
        """去掉授权后编译**必须**失败，并指出未授权 T.FORM 的 set。

        这条是关键对照：说明"编译通过"确实是授权带来的，不是编译太宽松。
        """
        from rules_v1.compiler.compile import compile_package
        catalog, profile = self._catalog()
        compiled, diagnostics = compile_package(
            self._package(None), catalog, profile)
        self.assertIsNone(compiled, "未授权不该编译通过")
        joined = " ".join(str(one) for one in (diagnostics or []))
        self.assertIn("未授权", joined)
        self.assertIn("T.FORM", joined)
        self.assertIn("rank", joined)


if __name__ == "__main__":
    unittest.main()
