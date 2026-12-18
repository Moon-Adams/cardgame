"""M011 地图与地点定义回归（模型层）。

行内验收：普通物料窗口新建地图、输入地点身份、追加第二地点、**重复 ID 拒绝**；
**导出和重开保顺序及 ID**。实际位置绑定在 M018，路径/环回在 M020，不在本项。

本文件只覆盖模型 `material_maps`；地图页接线见 `material_window.py` 的 `map_*`。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from PySide6.QtWidgets import QPushButton  # noqa: E402
from native_author import material_document as md  # noqa: E402
from native_author import material_maps as mm  # noqa: E402


def empty() -> dict:
    return md.empty_material_package("shop")


class CreateTests(unittest.TestCase):
    def test_create_map_with_two_locations(self) -> None:
        result = mm.edit_map(empty(), "boardA", ["port", "camp"], "create")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(mm.read_maps(result.package),
                         [{"materialId": "boardA",
                           "locations": ["port", "camp"]}])

    def test_created_definition_declares_material_kind_map(self) -> None:
        result = mm.edit_map(empty(), "boardA", ["port"], "create")
        self.assertTrue(result.ok, result.diagnostics)
        body = result.package["materials"][0]["body"]
        self.assertEqual(body["materialKind"], "map",
                         "类别靠 body.materialKind 声明，与网页端一致")
        self.assertEqual(result.package["materials"][0]["kind"], "material")

    def test_empty_locations_rejected(self) -> None:
        result = mm.edit_map(empty(), "boardA", [], "create")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("非空", str(result.diagnostics[0]))

    def test_duplicate_id_rejected(self) -> None:
        result = mm.edit_map(empty(), "boardA", ["port", "port"], "create")
        self.assertFalse(result.ok)
        self.assertIn("重复", str(result.diagnostics[0]))

    def test_blank_location_rejected(self) -> None:
        result = mm.edit_map(empty(), "boardA", ["port", "  "], "create")
        self.assertFalse(result.ok)
        self.assertIn("非空字符串", str(result.diagnostics[0]))

    def test_existing_material_id_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        result = mm.edit_map(with_card, "card_a", ["port"], "create")
        self.assertFalse(result.ok)
        self.assertIn("已存在", str(result.diagnostics[0]))

    def test_blank_definition_id_rejected(self) -> None:
        self.assertFalse(mm.edit_map(empty(), "  ", ["port"], "create").ok)


class AppendTests(unittest.TestCase):
    def setUp(self) -> None:
        created = mm.edit_map(empty(), "boardA", ["port", "camp"], "create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_append_keeps_order(self) -> None:
        result = mm.edit_map(self.package, "boardA", ["market"], "append")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(mm.read_maps(result.package)[0]["locations"],
                         ["port", "camp", "market"], "追加在末尾、原顺序不变")

    def test_append_duplicate_rejected_with_path(self) -> None:
        result = mm.edit_map(self.package, "boardA", ["camp"], "append")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("重复", message)
        self.assertIn("body.map.locations", message, "要指到作者改的那一项")

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        mm.edit_map(self.package, "boardA", ["market"], "append")
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)


class RenameAndRemoveTests(unittest.TestCase):
    def setUp(self) -> None:
        created = mm.edit_map(empty(), "boardA", ["port", "camp", "market"],
                              "create")
        self.assertTrue(created.ok, created.diagnostics)
        self.package = created.package

    def test_rename_keeps_position(self) -> None:
        result = mm.rename_location(self.package, "boardA", "camp", "harbor")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(mm.read_maps(result.package)[0]["locations"],
                         ["port", "harbor", "market"], "改名不许改变顺序")

    def test_rename_to_existing_rejected(self) -> None:
        result = mm.rename_location(self.package, "boardA", "camp", "port")
        self.assertFalse(result.ok)
        self.assertIn("重复", str(result.diagnostics[0]))

    def test_rename_missing_rejected(self) -> None:
        result = mm.rename_location(self.package, "boardA", "nope", "x")
        self.assertFalse(result.ok)
        self.assertIn("没有这个地点", str(result.diagnostics[0]))

    def test_rename_blank_rejected(self) -> None:
        self.assertFalse(
            mm.rename_location(self.package, "boardA", "camp", " ").ok)

    def test_remove_one(self) -> None:
        result = mm.edit_map(self.package, "boardA", ["port"], "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(mm.read_maps(result.package)[0]["locations"],
                         ["camp", "market"])

    def test_remove_last_rejected(self) -> None:
        result = mm.edit_map(self.package, "boardA",
                             ["port", "camp", "market"], "remove")
        self.assertFalse(result.ok)
        self.assertIn("最后一个", str(result.diagnostics[0]))


class GuardTests(unittest.TestCase):
    def test_non_map_material_rejected(self) -> None:
        with_card = md.add_card_material(empty(), "card_a").package
        result = mm.edit_map(with_card, "card_a", ["port"], "append")
        self.assertFalse(result.ok)
        self.assertIn("不是地图定义", str(result.diagnostics[0]))

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(mm.edit_map(empty(), "boardA", ["p"], "explode").ok)

    def test_missing_material_rejected(self) -> None:
        self.assertFalse(mm.edit_map(empty(), "nope", ["p"], "append").ok)

    def test_material_kind_of(self) -> None:
        self.assertEqual(mm.material_kind_of({"materialKind": "map"}), "map")
        self.assertEqual(mm.material_kind_of({"cardAttributes": {}}), "card")
        self.assertIsNone(mm.material_kind_of({}))
        self.assertIsNone(mm.material_kind_of({"materialKind": "nope"}))

    def test_read_maps_lists_only_maps(self) -> None:
        package = md.add_card_material(empty(), "card_a").package
        created = mm.edit_map(package, "boardA", ["port"], "create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertEqual([one["materialId"] for one in mm.read_maps(created.package)],
                         ["boardA"], "卡牌不该被当成地图")


class RawLocationsTests(unittest.TestCase):
    """C368 `QA-M011-LOC01`：编辑必须按**原始**地点数组校验。

    旧实现先用展示函数过滤掉非字符串项（`["port", 7]` → `["port"]`），
    追加后写盘把 `7` 连同 `annotation` 一起丢掉。
    """

    FIXTURE = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round368"
               / "maps-pawns" / "bad-map-input.json")

    def _fixture(self) -> dict:
        return json.loads(self.FIXTURE.read_text(encoding="utf-8"))

    def test_non_string_original_location_refuses_append(self) -> None:
        package = self._fixture()
        before = json.dumps(package, sort_keys=True)
        result = mm.edit_map(package, "boardMalformed", ["camp"], "append")
        self.assertFalse(result.ok, "原地点里有非字符串项时必须拒")
        self.assertIsNone(result.package, "失败不返回可采用的候选")
        self.assertIn("locations[1]", str(result.diagnostics[0]),
                      "诊断要指到具体位置")
        self.assertEqual(json.dumps(package, sort_keys=True), before,
                         "输入包不许被改")

    def test_non_string_original_location_refuses_rename(self) -> None:
        result = mm.rename_location(self._fixture(), "boardMalformed",
                                    "port", "harbor")
        self.assertFalse(result.ok, "改名同样不得静默丢非字符串项")
        self.assertIsNone(result.package)

    def test_empty_original_array_refused(self) -> None:
        package = self._fixture()
        package["materials"][0]["body"]["map"]["locations"] = []
        self.assertFalse(mm.edit_map(package, "boardMalformed", ["camp"],
                                     "append").ok)

    def test_duplicate_original_array_refused(self) -> None:
        package = self._fixture()
        package["materials"][0]["body"]["map"]["locations"] = ["port", "port"]
        self.assertFalse(mm.edit_map(package, "boardMalformed", ["camp"],
                                     "append").ok)

    def test_malformed_map_block_refused(self) -> None:
        package = self._fixture()
        package["materials"][0]["body"]["map"] = "not-an-object"
        self.assertFalse(mm.edit_map(package, "boardMalformed", ["camp"],
                                     "append").ok)

    def test_append_with_no_new_location_refused(self) -> None:
        package = self._fixture()
        package["materials"][0]["body"]["map"]["locations"] = ["port"]
        result = mm.edit_map(package, "boardMalformed", [], "append")
        self.assertFalse(result.ok, "空新增数组必须拒（网页端 material_locations_missing）")

    def test_legal_append_keeps_order(self) -> None:
        package = self._fixture()
        package["materials"][0]["body"]["map"]["locations"] = ["port"]
        result = mm.edit_map(package, "boardMalformed", ["camp"], "append")
        self.assertTrue(result.ok, result.diagnostics)
        body = result.package["materials"][0]["body"]
        self.assertEqual(body["map"]["locations"], ["port", "camp"], "保序")
        self.assertEqual(body["map"]["annotation"], "retain",
                         "合法编辑不得丢同块的其他键")


class _QtWindowCase(unittest.TestCase):
    """物料窗地图页：真实按钮 + 脚本化的文本输入与对话框返回值。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        self._exec = QDialog.exec
        self._get_text = QInputDialog.getText
        self._question = QMessageBox.question
        self.texts: list[str] = []
        self.clicks: list[str] = []
        self.pick_row: int | None = None
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        # QInputDialog.getText 返回 (文本, 是否确定) 两个值；只回文本会 Unpack 失败
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))

        def run(dialog):
            # 先按作者意图点选列表行（`QA-NONCARD-ID01` 的复现必需）
            if self.pick_row is not None:
                from PySide6.QtWidgets import QListWidget
                for box in dialog.findChildren(QListWidget):
                    if box.count() > self.pick_row:
                        box.setCurrentRow(self.pick_row)
                        break
            for label in self.clicks:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == label:
                        button.click()
                        break
            return 1

        QDialog.exec = run
        self.directory = Path(tempfile.mkdtemp(prefix="mapui_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
        QInputDialog.getText = self._get_text
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def _source(self) -> Path:
        source = self.directory / "地图 工程.json"
        self.assertTrue(md.save_material_package(empty(), source).ok)
        return source

    def test_button_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        self.assertIn("地图定义…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.map_editor_button.parent())
        self.assertTrue(window.map_editor_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_map_editor())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_create_map_then_save_and_reopen(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        self.texts = ["boardA", "port"]
        self.clicks = ["新建地图…"]
        self.assertTrue(window.open_map_editor(), window.status_label.text())
        self.assertEqual(mm.read_maps(window.applied)[0]["locations"], ["port"])
        self.assertTrue(window._unsaved_changes, "采用后应为未保存草稿")
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(mm.read_maps(back.package)[0]["materialId"], "boardA")
        self.assertEqual(mm.read_maps(back.package)[0]["locations"], ["port"])

    def test_append_second_location_from_window(self) -> None:
        window = self.open_window()
        source = self.directory / "已有地图.json"
        created = mm.edit_map(empty(), "boardA", ["port"], "create")
        self.assertTrue(created.ok, created.diagnostics)
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["camp"]
        self.clicks = ["追加地点…"]
        self.assertTrue(window.open_map_editor(), window.status_label.text())
        self.assertEqual(mm.read_maps(window.applied)[0]["locations"],
                         ["port", "camp"])

    def test_duplicate_location_refused_in_window(self) -> None:
        window = self.open_window()
        source = self.directory / "重复.json"
        created = mm.edit_map(empty(), "boardA", ["port"], "create")
        self.assertTrue(md.save_material_package(created.package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["port"]
        self.clicks = ["追加地点…"]
        self.assertFalse(window.open_map_editor())
        self.assertIn("未做改动", window.status_label.text())
        self.assertEqual(mm.read_maps(window.applied)[0]["locations"], ["port"],
                         "重复必须不被采用，原地点不变")

    def test_unapplied_input_blocks_map_editor(self) -> None:
        window = self.open_window()
        source = self._source()
        self.assertTrue(window.open_project(source))
        edit = window.integer_edits.get("cost")
        if edit is not None:
            edit.setText("99")
            self.application.processEvents()
        self.assertFalse(window.open_map_editor())

    # ── C368 两项返修的关闭条件 ──────────────────────────────────────────
    def _two_prefixed_maps(self) -> Path:
        """`队` 与 `队：乙`：前缀相同的两个合法 ID。"""
        package = empty()
        for name in ("队", "队：乙"):
            made = mm.edit_map(package, name, ["entry"], "create")
            self.assertTrue(made.ok, made.diagnostics)
            package = made.package
        source = self.directory / "同前缀.json"
        self.assertTrue(md.save_material_package(package, source).ok)
        return source

    def test_selecting_prefixed_id_edits_only_that_definition(self) -> None:
        """`QA-NONCARD-ID01`：点第二行，只许第二行改变。"""
        window = self.open_window()
        source = self._two_prefixed_maps()
        self.assertTrue(window.open_project(source))
        self.texts = ["middle"]
        self.clicks = ["追加地点…"]
        self.pick_row = 1                      # 作者点的是 `队：乙`
        self.assertTrue(window.open_map_editor(), window.status_label.text())
        locations = {one["materialId"]: one["locations"]
                     for one in mm.read_maps(window.applied)}
        self.assertEqual(locations["队"], ["entry"], "短 ID 必须原值保留")
        self.assertEqual(locations["队：乙"], ["entry", "middle"],
                         "长 ID 才是被编辑的目标")
        self.assertTrue(window.save_project(), window.status_label.text())
        back = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        after = {one["materialId"]: one["locations"]
                 for one in mm.read_maps(back.package)}
        self.assertEqual(after, {"队": ["entry"], "队：乙": ["entry", "middle"]},
                         "保存重开后错误归属仍须是第二行")

    def test_selection_survives_refresh_in_reverse_order(self) -> None:
        """刷新按**角色值**精确恢复选中，反向顺序也能选回长 ID。"""
        window = self.open_window()
        source = self.directory / "反向.json"
        package = empty()
        for name in ("队：乙", "队"):            # 长 ID 在前，制造前缀歧义
            made = mm.edit_map(package, name, ["entry"], "create")
            self.assertTrue(made.ok, made.diagnostics)
            package = made.package
        self.assertTrue(md.save_material_package(package, source).ok)
        self.assertTrue(window.open_project(source))
        self.texts = ["middle"]
        self.clicks = ["追加地点…"]
        self.pick_row = 0                      # 第一行就是 `队：乙`
        self.assertTrue(window.open_map_editor(), window.status_label.text())
        locations = {one["materialId"]: one["locations"]
                     for one in mm.read_maps(window.applied)}
        self.assertEqual(locations["队：乙"], ["entry", "middle"])
        self.assertEqual(locations["队"], ["entry"])

    def test_malformed_locations_refused_in_window_and_kept(self) -> None:
        """`QA-M011-LOC01`：坏地点夹具在窗口被拒，且保存后 JSON 仍含 7。"""
        window = self.open_window()
        fixture = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round368"
                   / "maps-pawns" / "bad-map-input.json")
        source = self.directory / "坏地点.json"
        shutil.copyfile(fixture, source)
        original = source.read_bytes()
        self.assertTrue(window.open_project(source), window.status_label.text())
        before = json.dumps(window.applied, sort_keys=True)
        self.texts = ["camp"]
        self.clicks = ["追加地点…"]
        self.assertFalse(window.open_map_editor(), "坏原地点必须拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "被拒后应用快照不变")
        self.assertFalse(window._unsaved_changes, "被拒不该标脏")
        self.assertTrue(window.save_project(), window.status_label.text())
        saved = json.loads(source.read_text(encoding="utf-8"))
        block = saved["materials"][0]["body"]["map"]
        self.assertEqual(block["locations"], ["port", 7], "原数字值不许被过滤")
        self.assertEqual(block["annotation"], "retain", "同块其他键不许丢")
        self.assertEqual(json.loads(source.read_text(encoding="utf-8")),
                         json.loads(original.decode("utf-8")),
                         "被拒后写盘内容（按值）应与原文件一致")


class RoundTripTests(unittest.TestCase):
    def test_save_and_reopen_keeps_order_and_ids(self) -> None:
        created = mm.edit_map(empty(), "boardA", ["port", "camp", "market"],
                              "create")
        self.assertTrue(created.ok, created.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="map_"))
        try:
            target = directory / "地图 工程.json"
            self.assertTrue(md.save_material_package(created.package, target).ok)
            # read_material_package 接的是 JSON 文本，不是路径
            back = md.read_material_package(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(mm.read_maps(back.package)[0]["locations"],
                             ["port", "camp", "market"])
            self.assertEqual(
                json.dumps(back.package, sort_keys=True),
                json.dumps(created.package, sort_keys=True))
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
