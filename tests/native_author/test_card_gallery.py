"""定向验证卡牌画廊、牌面浏览和批量复用。"""
import base64
from copy import deepcopy
import hashlib
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QTimer, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from python.native_author import material_document as md
from python.native_author.card_gallery import CardGallery, _CopyDialog, _THUMB_CACHE_SIZE


def _package(version="1.0.0", count=2):
    package = md.empty_material_package("gallery")
    package["formatVersion"] = version
    image = QImage(8, 12, QImage.Format.Format_RGB32)
    image.fill(QColor("#277a57"))
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(output, "PNG")
    raw = bytes(output.data())
    file = {
        "packagePath": "assets/canopy.png",
        "mediaType": "image/png",
        "contentDigest": "sha256:" + hashlib.sha256(raw).hexdigest(),
    }
    package["assets"].append(dict(file, assetId="canopy"))
    package["files"].append(dict(file, dataBase64=base64.b64encode(raw).decode("ascii")))
    forms = [{
        "formId": "standard",
        "faces": [
            {"faceId": "back", "style": {"backgroundColor": "#222222"}},
            {"faceId": "front", "style": {"imageAssetId": "canopy"}},
        ],
    }, {
        "formId": "night",
        "faces": [
            {"faceId": "lantern", "displayName": "点灯",
             "style": {"text": "星港", "fontSize": 12.5 if version == "1.1.0" else 12}},
            {"faceId": "closed", "style": {"text": "星港关闭"}},
        ],
    }]
    package["materials"].append({
        "id": "星港", "kind": "material",
        "body": {"cardAttributes": {"cost": {"type": "integer", "default": 3}},
                 "appearance": {"version": "1.0.0", "forms": forms},
                 "x-author-note": "草稿设置"},
    })
    for i in range(count - 1):
        package["materials"].append({
            "id": f"Station {i + 1:02}", "kind": "material",
            "body": {"materialKind": "card", "cardAttributes": {}},
        })
    package["materials"].append({
        "id": "矿石", "kind": "material", "body": {"materialKind": "token"},
    })
    return package


class CardGalleryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _show(self, dialog, width=900, height=600):
        self.addCleanup(dialog.close)
        dialog.resize(width, height)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_grid_search_keyboard_and_accept_returns_only_selection(self):
        package = _package()
        original = deepcopy(package)
        gallery = self._show(CardGallery(package, "星港"))
        self.assertEqual(gallery.grid.count(), 2)
        self.assertEqual(gallery.grid.currentItem().text(), "星港")
        self.assertGreater(gallery.grid.visualItemRect(gallery.grid.item(1)).x(),
                           gallery.grid.visualItemRect(gallery.grid.item(0)).x())
        thumb = gallery._thumbnails._thumbnail("星港").toImage()
        self.assertEqual(thumb.pixelColor(thumb.width() // 2, thumb.height() // 2),
                         QColor("#277a57"))
        QTest.keyClicks(gallery.search, "missing")
        self.assertIn("没有符合", gallery.empty.text())
        self.assertFalse(gallery.edit_button.isEnabled())
        gallery.search.clear()
        QTest.keyClicks(gallery.search, "station")
        self.assertEqual(gallery.grid.count(), 1)
        QTest.mouseClick(gallery.edit_button, Qt.MouseButton.LeftButton)
        self.assertEqual(gallery.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(gallery.selected_id, "Station 01")
        self.assertIsNone(gallery.result_package)
        self.assertEqual(package, original)

    def test_zoom_opens_exact_target_and_switches_faces_and_cards(self):
        gallery = self._show(CardGallery(_package(), "星港", zoom=True,
                                         target=("星港", "night", "lantern")), 630, 440)
        self.assertEqual(gallery.pages.currentIndex(), 1)
        self.assertEqual(gallery.face_box.currentData(), ("night", "lantern"))
        self.assertIn("点灯", gallery.face_box.currentText())
        self.assertEqual(gallery.preview.width(), 330)
        self.assertEqual((gallery.width(), gallery.height()), (630, 440))
        self.assertEqual(gallery.face_box.count(), 4)
        for side, caption in (("back", "背面"), ("front", "正面")):
            index = next(index for index in range(gallery.face_box.count())
                         if gallery.face_box.itemData(index) == ("standard", side))
            gallery.face_box.setCurrentIndex(index)
            self.assertIn(caption, gallery.face_box.currentText())
        gallery.zoom_slider.setValue(480)
        self.app.processEvents()
        self.assertEqual(gallery.preview.width(), 480)
        self.assertGreater(gallery.preview_scroll.verticalScrollBar().maximum(), 0)
        QTest.mouseClick(gallery.next_button, Qt.MouseButton.LeftButton)
        self.assertFalse(gallery.zoom_slider.isEnabled())
        self.assertEqual(gallery.preview_pages.currentIndex(), 1)
        QTest.mouseClick(gallery.prev_button, Qt.MouseButton.LeftButton)
        self.assertEqual(gallery.face_box.currentData(), ("standard", "front"))
        QTest.mouseClick(gallery.zoom_button, Qt.MouseButton.LeftButton)
        self.assertIs(gallery.pages.currentWidget(), gallery.grid)
        QTest.keyClick(gallery, Qt.Key.Key_Escape)
        self.assertEqual(gallery.result(), QDialog.DialogCode.Rejected)
        self.assertIsNone(gallery.selected_id)
        self.assertIsNone(gallery.result_package)

    def test_copy_preserves_versions_source_assets_and_full_card_definition(self):
        for version in ("1.0.0", "1.1.0"):
            with self.subTest(version=version):
                package = _package(version)
                original = deepcopy(package)
                gallery = self._show(CardGallery(package, "星港"))

                def fill_dialog():
                    form = self.app.activeModalWidget()
                    try:
                        form.names_edit.setPlainText("晨港\n\n  月港  ")
                        form.replace_name.setChecked(True)
                        QTest.mouseClick(form.create_button, Qt.MouseButton.LeftButton)
                    finally:
                        if form.isVisible():
                            form.reject()

                QTimer.singleShot(0, fill_dialog)
                QTest.mouseClick(gallery.copy_button, Qt.MouseButton.LeftButton)
                self.assertEqual(gallery.result(), QDialog.DialogCode.Accepted)
                self.assertEqual(gallery.selected_id, "晨港")
                result = gallery.result_package
                self.assertEqual(result["formatVersion"], version)
                self.assertEqual(package, original)
                self.assertEqual(result["materials"][:-2], original["materials"])
                self.assertEqual(result["assets"], original["assets"])
                self.assertEqual(result["files"], original["files"])
                for card_name, card in zip(("晨港", "月港"), result["materials"][-2:]):
                    self.assertEqual(card["id"], card_name)
                    self.assertEqual(card["body"]["x-author-note"], "草稿设置")
                    self.assertEqual(card["body"]["cardAttributes"]["cost"]["default"], 3)
                    style, _ = md.read_face_style(result, card_name, "standard", "front")
                    self.assertEqual(style["imageAssetId"], "canopy")
                    style, _ = md.read_face_style(result, card_name, "night", "lantern")
                    self.assertEqual(style["text"], card_name)
                    self.assertEqual(style["fontSize"], 12.5 if version == "1.1.0" else 12)
                    style, _ = md.read_face_style(result, card_name, "night", "closed")
                    self.assertEqual(style["text"], "星港关闭")
                reopened = md.read_material_package(md.write_material_package(result))
                self.assertTrue(reopened.ok, reopened.diagnostics)
                self.assertEqual(reopened.package, result)

    def test_copy_rejects_existing_ids_unrelated_materials_and_duplicate_rows(self):
        package = _package()
        original = deepcopy(package)
        dialog = self._show(_CopyDialog(package, package["materials"][0], None), 480, 350)
        for text, problem in (("  ", "至少一个"),
                              ("月港\n矿石", "第 2 行"),
                              ("晨港\n 晨港 ", "第 1 行")):
            dialog.names_edit.setPlainText(text)
            QTest.mouseClick(dialog.create_button, Qt.MouseButton.LeftButton)
            self.assertIn(problem, dialog.error.text())
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.names_edit.toPlainText(), text)
            self.assertIsNone(dialog.result_package)
        dialog.names_edit.setPlainText("月港")
        QTest.mouseClick(dialog.create_button, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(package, original)
        style, _ = md.read_face_style(dialog.result_package, "月港", "night", "lantern")
        self.assertEqual(style["text"], "星港")

    def test_large_grid_scrolls_without_rendering_every_thumbnail(self):
        gallery = self._show(CardGallery(_package(count=220), None))
        self.assertEqual(gallery.grid.count(), 220)
        self.assertGreater(gallery.grid.verticalScrollBar().maximum(), 0)
        self.assertLess(len(gallery._thumbnails._cache), 30)
        for index in range(0, gallery.grid.count(), 20):
            gallery.grid.scrollToItem(gallery.grid.item(index))
            self.app.processEvents()
        self.assertLessEqual(len(gallery._thumbnails._cache), _THUMB_CACHE_SIZE)

    def test_empty_and_cancel_leave_result_clear(self):
        package = md.empty_material_package("empty")
        gallery = self._show(CardGallery(package, None, zoom=True))
        self.assertIn("还没有卡牌", gallery.empty.text())
        self.assertFalse(gallery.copy_button.isEnabled())
        gallery.close()
        self.assertIsNone(gallery.selected_id)
        self.assertIsNone(gallery.result_package)
        self.assertEqual(package["materials"], [])


if __name__ == "__main__":
    unittest.main()
