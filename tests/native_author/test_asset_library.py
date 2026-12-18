"""M007 素材库回归（`M007 N2 素材库`）。

行内验收：作者在素材页导入并列出 PNG/JPEG；补交只接受合法字节且比对声明；
删除使用中的素材要**定位到物料/面**，无引用素材可删除；坏图或摘要不符保旧；
**保存重开核字节**。

覆盖三层：
- 模型 `asset_library`：查看/列表/使用位置/补交/删除/非法输入；
- 素材页 `AssetLibraryDialog`：列出、导入、补交被拒、删在用被拒、删无引用；
- 物料窗 `material_window.open_asset_library`：按钮可见、采用为草稿、
  **不自校验就不采用**、有未应用输入时拒绝打开、保存重开后字节一致。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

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

from native_author import asset_library as al  # noqa: E402
from native_author import material_document as md  # noqa: E402

TINY = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"
LIGHTHOUSE = ROOT / "reports" / "codex" / "workflow" / "20261206-n1-review" / "lighthouse.png"


def build_package(with_field: bool = True) -> dict:
    package = md.empty_material_package("shop")
    package = md.add_card_material(package, "card_a").package
    package = md.add_form(package, "card_a", "front").package
    package = md.add_face(package, "card_a", "front", "default").package
    added = md.import_image(package, "art", TINY, package_path="assets/art.png")
    assert added.ok, added.diagnostics
    styled = md.set_face_style(added.package, "card_a", "front", "default",
                               {"text": "牌", "imageAssetId": "art"})
    assert styled.ok, styled.diagnostics
    if not with_field:
        return styled.package
    with_field_result = md.apply_card_field_changes(
        styled.package, "card_a",
        [md.FieldChange("add", "cost", "integer", integer_text="3")])
    assert with_field_result.ok, with_field_result.diagnostics
    return with_field_result.package


class InspectTests(unittest.TestCase):
    """查看与列表。"""

    def setUp(self) -> None:
        self.package = build_package()

    def test_inspect_reports_path_type_bytes(self) -> None:
        info = al.inspect_asset(self.package, "art")
        self.assertIsNotNone(info)
        self.assertEqual(info.packagePath, "assets/art.png")
        self.assertEqual(info.mediaType, "image/png")
        self.assertGreater(info.bytes, 0)
        self.assertTrue(info.decodable)

    def test_inspect_locates_usage_by_material_form_face(self) -> None:
        info = al.inspect_asset(self.package, "art")
        self.assertTrue(info.inUse)
        usage = info.usage[0]
        self.assertEqual(usage.materialId, "card_a")
        self.assertEqual(usage.formId, "front", "键名是 formId 不是 id")
        self.assertEqual(usage.faceId, "default", "键名是 faceId 不是 id")
        self.assertIn("形态 front", usage.describe())
        self.assertIn("面 default", usage.describe())

    def test_inspect_missing_asset_is_none(self) -> None:
        self.assertIsNone(al.inspect_asset(self.package, "nope"))

    def test_list_assets(self) -> None:
        infos = al.list_assets(self.package)
        self.assertEqual([one.assetId for one in infos], ["art"])


class ChangeAssetTests(unittest.TestCase):
    """补交与删除。"""

    def setUp(self) -> None:
        self.package = build_package()

    def test_fill_same_bytes_ok_and_input_untouched(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        result = al.change_asset(self.package, "art", "fill", str(TINY))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before,
                         "不许改传入的包")

    def test_fill_rejects_undecodable_bytes(self) -> None:
        directory = Path(tempfile.mkdtemp(prefix="asset_"))
        try:
            bad = directory / "bad.png"
            bad.write_bytes(b"not an image at all")
            result = al.change_asset(self.package, "art", "fill", str(bad))
            self.assertFalse(result.ok)
            self.assertIsNone(result.package, "失败不返回候选")
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    @unittest.skipUnless(LIGHTHOUSE.is_file(), "缺灯塔图夹具")
    def test_fill_rejects_digest_mismatch(self) -> None:
        result = al.change_asset(self.package, "art", "fill", str(LIGHTHOUSE))
        self.assertFalse(result.ok)
        self.assertIn("摘要", str(result.diagnostics[0]))

    def test_remove_in_use_rejected_with_location(self) -> None:
        result = al.change_asset(self.package, "art", "remove")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("正被使用", message)
        self.assertIn("card_a", message)

    def test_remove_unreferenced_ok(self) -> None:
        # 导入但**从未绑定**到任何面 → 无引用，可删
        # （注意：set_face_style 是**合并**语义，传 {"text": ...} 不会清掉
        #  已有的 imageAssetId，所以不能用它来"解绑"）
        package = md.empty_material_package("shop")
        package = md.add_card_material(package, "card_a").package
        package = md.add_form(package, "card_a", "front").package
        package = md.add_face(package, "card_a", "front", "default").package
        imported = md.import_image(package, "art", TINY,
                                   package_path="assets/art.png")
        self.assertTrue(imported.ok, imported.diagnostics)
        self.assertFalse(al.usage_of(imported.package, "art"))
        before = json.dumps(imported.package, sort_keys=True)
        result = al.change_asset(imported.package, "art", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["assets"], [])
        self.assertEqual(result.package["files"], [])
        self.assertEqual(json.dumps(imported.package, sort_keys=True), before,
                         "不许改传入的包")

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(al.change_asset(self.package, "art", "explode").ok)

    def test_missing_asset_rejected(self) -> None:
        self.assertFalse(al.change_asset(self.package, "nope", "remove").ok)


def display_value_case() -> dict:
    """C367 `QA-M007-REFERENCE01` 的夹具。

    `card_a/double`：`front` 的文字与形状值恰好与素材 ID 同名，但**没有**
    `imageAssetId`；`back` 真正引用 `art`。
    """
    package = md.empty_material_package("shop")
    package = md.add_card_material(package, "card_a").package
    package = md.add_form(package, "card_a", "double").package
    package = md.add_face(package, "card_a", "double", "front").package
    package = md.add_face(package, "card_a", "double", "back").package
    for asset_id, path in (("art", "assets/art.png"),
                           ("caption-art", "assets/caption-art.png"),
                           ("ellipse", "assets/ellipse.png")):
        added = md.import_image(package, asset_id, TINY, package_path=path)
        assert added.ok, added.diagnostics
        package = added.package
    package = md.set_face_style(package, "card_a", "double", "front",
                                {"text": "caption-art", "shape": "ellipse"}).package
    package = md.set_face_style(package, "card_a", "double", "back",
                                {"imageAssetId": "art"}).package
    return package


SHARED_FILE = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round367"
               / "shared-file.json")


class ReferenceSemanticsTests(unittest.TestCase):
    """`QA-M007-REFERENCE01`：只有 `style.imageAssetId` 才是图片引用。"""

    def setUp(self) -> None:
        self.package = display_value_case()

    def test_display_text_same_name_is_not_a_reference(self) -> None:
        self.assertEqual(al.usage_of(self.package, "caption-art"), [],
                         "卡面文字与素材 ID 同名不算引用")

    def test_display_text_same_name_can_be_removed(self) -> None:
        result = al.change_asset(self.package, "caption-art", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["assetId"] for one in result.package["assets"]],
                         ["art", "ellipse"])
        face = result.package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
        self.assertEqual(face["style"]["text"], "caption-art", "同名文字必须原样保留")

    def test_legal_shape_value_same_name_is_not_a_reference(self) -> None:
        self.assertEqual(al.usage_of(self.package, "ellipse"), [])
        self.assertTrue(al.change_asset(self.package, "ellipse", "remove").ok)

    def test_real_image_reference_still_refused_on_later_face(self) -> None:
        usage = al.usage_of(self.package, "art")
        self.assertEqual(len(usage), 1)
        self.assertEqual(usage[0].faceId, "back", "要指到非首面")
        self.assertEqual(usage[0].styleKey, "imageAssetId")
        result = al.change_asset(self.package, "art", "remove")
        self.assertFalse(result.ok, "真正被引用的素材仍必须拒删")
        self.assertIn("back", str(result.diagnostics[0]))


class SharedFileRemovalTests(unittest.TestCase):
    """`QA-M007-SHARED01`：共用路径时只删声明，最后一条才清字节。"""

    def setUp(self) -> None:
        self.package = json.loads(SHARED_FILE.read_text(encoding="utf-8"))

    def test_unused_alias_shares_path_with_used_art(self) -> None:
        self.assertEqual(len(self.package["assets"]), 2)
        self.assertEqual({one["packagePath"] for one in self.package["assets"]},
                         {"assets/art.png"})
        self.assertEqual(len(self.package["files"]), 1)

    def test_remove_unused_alias_keeps_shared_file(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        result = al.change_asset(self.package, "unused_alias", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["assetId"] for one in result.package["assets"]], ["art"])
        self.assertEqual([one["packagePath"] for one in result.package["files"]],
                         ["assets/art.png"], "共享文件必须保留")
        self.assertIsNotNone(md.image_bytes_of(result.package, "art"),
                             "在用的 art 仍要能逐字节读回")
        self.assertEqual(json.dumps(self.package, sort_keys=True), before,
                         "不许改传入的包")

    def test_last_declaration_removal_clears_bytes(self) -> None:
        only_alias = dict(self.package, materials=[],
                          assets=[one for one in self.package["assets"]
                                  if one["assetId"] == "unused_alias"])
        result = al.change_asset(only_alias, "unused_alias", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["assets"], [])
        self.assertEqual(result.package["files"], [],
                         "最后一条同路径声明移除时才清字节")


SHRUNK_ATTR = {"type": "integer", "default": 1, "imageAssetId": "unused_alias"}


class AttributeExtensionTests(unittest.TestCase):
    """`QA-M007-ATTR01`：`cardAttributes` 的扩展键不是图片引用。

    C368 原例：合法包给整数属性 `rank` 附带扩展键 `imageAssetId`，窗口曾把
    同名素材显示为已引用而拒删。只有命名面的 `style.imageAssetId` 才是正式引用。
    """

    def setUp(self) -> None:
        self.package = json.loads(SHARED_FILE.read_text(encoding="utf-8"))
        self.package["materials"][0]["body"]["cardAttributes"] = {
            "rank": dict(SHRUNK_ATTR)}
        self.assertTrue(md.validate_material_package(self.package) == [],
                        "这份含扩展键的输入必须是合法包")

    def test_extension_key_is_not_a_reference(self) -> None:
        self.assertEqual(al.usage_of(self.package, "unused_alias"), [])
        info = al.inspect_asset(self.package, "unused_alias")
        self.assertFalse(info.inUse, "素材页不得把它显示为已引用")

    def test_extension_does_not_block_removal(self) -> None:
        result = al.change_asset(self.package, "unused_alias", "remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["assetId"] for one in result.package["assets"]], ["art"])

    def test_extension_survives_save_and_reopen(self) -> None:
        removed = al.change_asset(self.package, "unused_alias", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="asset_attr_"))
        self.addCleanup(shutil.rmtree, directory, True)
        target = directory / "attribute.json"
        saved = md.save_material_package(removed.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        read = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(read.ok, read.diagnostics)
        attributes = read.package["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes, {"rank": dict(SHRUNK_ATTR)},
                         "扩展字典必须原值保留")
        self.assertEqual(len(read.package["files"]), 1, "共享文件仍在")
        self.assertIsNotNone(md.image_bytes_of(read.package, "art"),
                             "真正被命名面引用的 art 仍可读")

    def test_formal_image_reference_still_refused(self) -> None:
        result = al.change_asset(self.package, "art", "remove")
        self.assertFalse(result.ok, "命名面真实引用仍必须拒删")
        message = str(result.diagnostics[0])
        self.assertIn("形态 front", message)
        self.assertIn("面 default", message)


class SavedReopenTests(unittest.TestCase):
    """关闭条件里的"保存重开"：真实写盘后再读回。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="asset_reopen_"))
        self.addCleanup(shutil.rmtree, self.directory, True)

    def _round_trip(self, package: dict, name: str) -> dict:
        target = self.directory / name
        saved = md.save_material_package(package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        read = md.read_material_package(target.read_text(encoding="utf-8"))
        self.assertTrue(read.ok, read.diagnostics)
        return read.package

    def test_same_name_text_survives_reopen_and_image_is_gone(self) -> None:
        removed = al.change_asset(display_value_case(), "caption-art", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        reopened = self._round_trip(removed.package, "same-name-text.json")
        face = reopened["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
        self.assertEqual(face["style"]["text"], "caption-art")
        self.assertIsNotNone(md.image_bytes_of(reopened, "art"), "在用的 art 保留")
        self.assertEqual({one["assetId"] for one in reopened["assets"]},
                         {"art", "ellipse"}, "同名素材声明已消失")

    def test_shared_file_survives_reopen(self) -> None:
        package = json.loads(SHARED_FILE.read_text(encoding="utf-8"))
        removed = al.change_asset(package, "unused_alias", "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        reopened = self._round_trip(removed.package, "shared-file.json")
        self.assertEqual([one["assetId"] for one in reopened["assets"]], ["art"])
        self.assertEqual(len(reopened["files"]), 1, "共享文件必须保留")
        self.assertIsNotNone(md.image_bytes_of(reopened, "art"), "art 可逐字节读回")
        usage = al.usage_of(reopened, "art")
        self.assertEqual([(one.formId, one.faceId, one.styleKey) for one in usage],
                         [("front", "default", "imageAssetId")])


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self._question = QMessageBox.question
        self._open = QFileDialog.getOpenFileName
        self._save = QFileDialog.getSaveFileName
        self.opens: list[str] = []
        self.saves: list[str] = []
        # 全局脚本化：未保存门/覆盖门选 Discard，删除确认选 Yes
        QMessageBox.question = staticmethod(
            lambda parent, title, text, *a, **k:
            QMessageBox.StandardButton.Yes if "确定删除" in str(text)
            else QMessageBox.StandardButton.Discard)
        QFileDialog.getOpenFileName = staticmethod(
            lambda *a, **k: (self.opens.pop(0) if self.opens else "", ""))
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
        self.directory = Path(tempfile.mkdtemp(prefix="m007_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        # 先关窗再恢复真模态（否则 closeEvent 会弹真框挂死）
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QFileDialog.getOpenFileName = self._open
        QFileDialog.getSaveFileName = self._save
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)


class DialogTests(_QtCase):
    """素材页本身。"""

    def make_dialog(self, package: dict):
        from native_author.asset_library_dialog import AssetLibraryDialog
        dialog = AssetLibraryDialog(package)
        dialog.show()
        self.application.processEvents()
        return dialog

    def test_lists_existing_asset(self) -> None:
        dialog = self.make_dialog(build_package())
        self.assertEqual(dialog.table.rowCount(), 1)
        self.assertEqual(dialog.table.item(0, 0).text(), "art")
        self.assertEqual(dialog.table.item(0, 1).text(), "assets/art.png")
        self.assertFalse(dialog.changed, "打开时不算改动")

    def test_import_adds_asset(self) -> None:
        dialog = self.make_dialog(build_package())
        self.opens.append(str(TINY))
        self.assertTrue(dialog.import_new_asset(), dialog.status_label.text())
        self.assertTrue(dialog.changed)
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertEqual([one.assetId for one in al.list_assets(dialog.package)],
                         ["art", "asset-1"])

    def test_remove_in_use_refused_in_dialog(self) -> None:
        dialog = self.make_dialog(build_package())
        self.assertTrue(dialog.select_asset("art"))
        self.assertFalse(dialog.remove_selected())
        self.assertIn("不能删除", dialog.status_label.text())
        self.assertEqual(dialog.table.rowCount(), 1)

    def test_remove_unreferenced_in_dialog(self) -> None:
        dialog = self.make_dialog(build_package())
        self.opens.append(str(TINY))
        dialog.import_new_asset()
        self.assertTrue(dialog.select_asset("asset-1"))
        self.assertTrue(dialog.remove_selected(), dialog.status_label.text())
        self.assertEqual(dialog.table.rowCount(), 1)

    @unittest.skipUnless(LIGHTHOUSE.is_file(), "缺灯塔图夹具")
    def test_fill_mismatch_refused_in_dialog(self) -> None:
        dialog = self.make_dialog(build_package())
        dialog.select_asset("art")
        self.opens.append(str(LIGHTHOUSE))
        self.assertFalse(dialog.fill_selected())
        self.assertIn("摘要", dialog.status_label.text())


class WindowIntegrationTests(_QtCase):
    """物料窗：按钮、采用为草稿、保存重开核字节、未应用输入护栏。"""

    def open_window(self):
        from native_author.material_window import MaterialWindow
        window = MaterialWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def _source(self, package: dict) -> Path:
        source = self.directory / "物料 工程.json"
        self.assertTrue(md.save_material_package(package, source).ok)
        return source

    def test_button_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.open_window()
        texts = [button.text() for button in window.findChildren(QPushButton)]
        self.assertIn("素材库…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.asset_library_button.parent())
        self.assertTrue(window.asset_library_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_asset_library())
        self.assertIn("先新建或打开", window.status_label.text())

    def test_adopt_dialog_result_as_draft(self) -> None:
        window = self.open_window()
        source = self._source(build_package())
        self.assertTrue(window.open_project(source))
        before = len(window.applied.get("assets") or [])

        class _Stub:
            def __init__(self, package, parent=None):
                self.package = md._deep_copy(dict(package))
                self.changed = True
                added = md.import_image(self.package, "extra", TINY,
                                        package_path="assets/extra.png")
                if added.ok:
                    self.package = added.package

            def exec(self):
                return 1

        import native_author.asset_library_dialog as ald
        real = ald.AssetLibraryDialog
        ald.AssetLibraryDialog = _Stub
        try:
            self.assertTrue(window.open_asset_library(),
                            window.status_label.text())
        finally:
            ald.AssetLibraryDialog = real
        self.assertEqual(len(window.applied.get("assets") or []), before + 1)
        self.assertTrue(window._unsaved_changes, "采用后应为未保存草稿")

    def test_invalid_dialog_result_refused(self) -> None:
        """对话框若返回坏包，窗口不许采用（不盲信返回值）。"""
        window = self.open_window()
        source = self._source(build_package())
        self.assertTrue(window.open_project(source))
        before = json.dumps(window.applied, sort_keys=True)

        class _Bad:
            def __init__(self, package, parent=None):
                self.package = {"format": "wrong"}
                self.changed = True

            def exec(self):
                return 1

        import native_author.asset_library_dialog as ald
        real = ald.AssetLibraryDialog
        ald.AssetLibraryDialog = _Bad
        try:
            self.assertFalse(window.open_asset_library())
        finally:
            ald.AssetLibraryDialog = real
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "坏包不许进当前工程")
        self.assertIn("不合法", window.status_label.text())

    def test_cancelled_dialog_changes_nothing(self) -> None:
        window = self.open_window()
        source = self._source(build_package())
        self.assertTrue(window.open_project(source))
        before = json.dumps(window.applied, sort_keys=True)

        class _Cancel:
            def __init__(self, package, parent=None):
                self.package = md._deep_copy(dict(package))
                self.changed = False

            def exec(self):
                return 0

        import native_author.asset_library_dialog as ald
        real = ald.AssetLibraryDialog
        ald.AssetLibraryDialog = _Cancel
        try:
            self.assertFalse(window.open_asset_library())
        finally:
            ald.AssetLibraryDialog = real
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_unapplied_input_blocks_dialog(self) -> None:
        window = self.open_window()
        source = self._source(build_package())
        self.assertTrue(window.open_project(source))
        edit = window.integer_edits.get("cost")
        self.assertIsNotNone(edit, "要有 cost 整数字段输入框")
        edit.setText("99")
        self.application.processEvents()
        self.assertTrue(window.pending_state()["unapplied"])
        self.assertFalse(window.open_asset_library())
        self.assertIn("未应用", window.status_label.text())

    def test_save_and_reopen_keeps_bytes(self) -> None:
        """M007 的核心验收：采用素材页改动 → 保存 → 重开核字节。"""
        window = self.open_window()
        source = self._source(build_package())
        self.assertTrue(window.open_project(source))

        class _Stub:
            def __init__(self, package, parent=None):
                self.package = md._deep_copy(dict(package))
                self.changed = True
                added = md.import_image(self.package, "extra", TINY,
                                        package_path="assets/extra.png")
                if added.ok:
                    self.package = added.package

            def exec(self):
                return 1

        import native_author.asset_library_dialog as ald
        real = ald.AssetLibraryDialog
        ald.AssetLibraryDialog = _Stub
        try:
            self.assertTrue(window.open_asset_library())
        finally:
            ald.AssetLibraryDialog = real
        expected = md.image_bytes_of(window.applied, "extra")
        self.assertIsNotNone(expected)

        self.assertTrue(window.save_project(), window.status_label.text())
        # read_material_package 接的是 **JSON 文本**，不是路径
        reread = md.read_material_package(source.read_text(encoding="utf-8"))
        self.assertTrue(reread.ok, reread.diagnostics)
        self.assertEqual(len(reread.package.get("assets") or []), 2)
        self.assertEqual(md.image_bytes_of(reread.package, "extra"), expected,
                         "重开后素材字节必须逐字节一致")
        self.assertEqual(
            json.dumps(reread.package, sort_keys=True),
            json.dumps(window.applied, sort_keys=True),
            "磁盘与内存必须一致")


if __name__ == "__main__":
    unittest.main()
