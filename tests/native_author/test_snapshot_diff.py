"""C361 回归：`QA-N2B-UPDATE-PREVIEW01` 完整素材记录差异。

`EC-NEXT-N2B-SNAPSHOT-UPDATE / 2026-12-07-v2`；细则
[round361/detail.md](../../../reports/codex/TASK-00-15/20261206-round361/detail.md)。

缺陷：`_snapshot_diff` 的 `assetsChanged` 只比 `contentDigest`，于是
**只改合法素材路径/媒体类型**的新 revision 会显示"没有逐项改动"，
候选本身能通过校验并进入确认——作者确认前看到的变化信息不完整。

本片要求：
- 素材按**完整 assetId** 建索引，共同 ID 用**完整记录深值**比较（不只比摘要），
  覆盖 `packagePath`/`mediaType` 及 schema 其余字段；
- `files` 以完整 `packagePath` 索引，给 `filesAdded/Removed/Changed`，
  比较完整记录但 **UI 不输出 base64**；路径迁移显示**旧删+新增**；
- 顺序变化而逐项相同 → 明确"顺序变化"，不能称完全无变化；
- 内容不变仅 revision 提高 → "仅版本变更，内容未变"；
- 确认框**默认可见**正文必须出现"只更新选中快照，规则文档保持原样"，
  默认按钮仍是取消。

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

from native_author import material_document as md  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

TINY_PNG = ROOT / "reports" / "deepseek" / "native-n1" / "samples" / "tiny-valid.png"


def _package(revision: int = 0, asset_path: str = "assets/art.png",
             extra: str | None = None) -> dict:
    package = md.empty_material_package("shop")
    package["revision"] = revision
    package = md.add_card_material(package, "card_a").package
    if extra:
        package = md.add_card_material(package, extra).package
    added = md.import_image(package, "art", TINY_PNG, package_path=asset_path)
    assert added.ok, added.diagnostics
    return added.package


def _snapshot(revision: int = 0, asset_path: str = "assets/art.png",
              extra: str | None = None) -> dict:
    return rd.build_snapshot(_package(revision, asset_path, extra))


class AssetRecordDiffTests(unittest.TestCase):
    """素材按完整记录比较。"""

    def test_path_only_change_counts_as_asset_change(self) -> None:
        """C361 原例：同 assetId、同字节、同 digest，只改 packagePath。"""
        before = _snapshot(0, "assets/art.png")
        after = _snapshot(1, "moved/c361-picture.png")
        # 先确认这确实是"只改路径"
        self.assertEqual(before["assets"][0]["assetId"],
                         after["assets"][0]["assetId"])
        self.assertEqual(before["assets"][0]["contentDigest"],
                         after["assets"][0]["contentDigest"],
                         "字节与摘要都不变")
        self.assertNotEqual(before["assets"][0]["packagePath"],
                            after["assets"][0]["packagePath"])
        diff = rd._snapshot_diff(before, after)
        self.assertEqual(diff["assetsChanged"], ["art"],
                         "合法路径变化必须算素材改动")
        self.assertFalse(diff["contentUnchanged"])
        self.assertTrue(diff["itemsChanged"])

    def test_path_change_reports_old_and_new(self) -> None:
        before = _snapshot(0, "assets/art.png")
        after = _snapshot(1, "moved/c361-picture.png")
        diff = rd._snapshot_diff(before, after)
        moves = {one["assetId"]: one for one in diff["assetMoves"]}
        self.assertIn("art", moves)
        self.assertEqual(moves["art"]["from"], "assets/art.png")
        self.assertEqual(moves["art"]["to"], "moved/c361-picture.png")
        self.assertFalse(moves["art"]["digestChanged"])

    def test_files_show_old_removed_and_new_added(self) -> None:
        before = _snapshot(0, "assets/art.png")
        after = _snapshot(1, "moved/c361-picture.png")
        diff = rd._snapshot_diff(before, after)
        self.assertEqual(diff["filesRemoved"], ["assets/art.png"])
        self.assertEqual(diff["filesAdded"], ["moved/c361-picture.png"])
        self.assertEqual(diff["filesChanged"], [])

    def test_media_type_change_counts(self) -> None:
        before = _snapshot(0)
        after = json.loads(json.dumps(before))
        after["assets"][0]["mediaType"] = "image/jpeg"
        diff = rd._snapshot_diff(before, after)
        self.assertEqual(diff["assetsChanged"], ["art"])
        moves = {one["assetId"]: one for one in diff["assetMoves"]}
        self.assertEqual(moves["art"]["mediaTypeFrom"], "image/png")
        self.assertEqual(moves["art"]["mediaTypeTo"], "image/jpeg")

    def test_asset_added_and_removed_keep_classification(self) -> None:
        before = _snapshot(0)
        after = json.loads(json.dumps(before))
        extra = json.loads(json.dumps(after["assets"][0]))
        extra["assetId"] = "second"
        extra["packagePath"] = "assets/second.png"
        after["assets"].append(extra)
        diff = rd._snapshot_diff(before, after)
        self.assertEqual(diff["assetsAdded"], ["second"])
        self.assertEqual(diff["assetsRemoved"], [])
        self.assertEqual(diff["assetsChanged"], [], "新增不算改动")


class ContentUnchangedTests(unittest.TestCase):
    """只抬 revision 不能虚报内容变化。"""

    def test_revision_only_is_content_unchanged(self) -> None:
        before = _snapshot(0)
        after = _snapshot(5)
        diff = rd._snapshot_diff(before, after)
        self.assertTrue(diff["contentUnchanged"])
        self.assertFalse(diff["itemsChanged"])
        self.assertEqual(diff["materialsChanged"], [])
        self.assertEqual(diff["assetsChanged"], [])

    def test_order_change_is_named_not_silent(self) -> None:
        before = _snapshot(0, extra="card_b")
        after = json.loads(json.dumps(before))
        after["materials"] = list(reversed(after["materials"]))
        diff = rd._snapshot_diff(before, after)
        self.assertTrue(diff["orderChanged"]["materials"])
        self.assertTrue(diff["orderOnly"], "只改顺序要单独说明")
        self.assertFalse(diff["contentUnchanged"])

    def test_real_material_add_still_reported(self) -> None:
        before = _snapshot(0)
        after = _snapshot(1, extra="card_new")
        diff = rd._snapshot_diff(before, after)
        self.assertEqual(diff["materialsAdded"], ["card_new"])
        self.assertTrue(diff["itemsChanged"])


class DescribeDiffTests(unittest.TestCase):
    """`_describe_diff` 的文案不许再说"没有逐项改动"。"""

    def setUp(self) -> None:
        from native_author.rules_window import RulesWindow
        self.describe = RulesWindow._describe_diff

    def test_path_change_text_mentions_move(self) -> None:
        diff = rd._snapshot_diff(_snapshot(0, "assets/art.png"),
                                 _snapshot(1, "moved/c361-picture.png"))
        text = self.describe(diff)
        self.assertIn("assets/art.png", text)
        self.assertIn("moved/c361-picture.png", text)
        self.assertIn("素材改动", text)
        self.assertNotIn("没有逐项改动", text)

    def test_revision_only_text_says_version_only(self) -> None:
        diff = rd._snapshot_diff(_snapshot(0), _snapshot(3))
        text = self.describe(diff)
        self.assertIn("仅版本变更", text)
        self.assertIn("内容未变", text)

    def test_order_only_text_mentions_order(self) -> None:
        before = _snapshot(0, extra="card_b")
        after = json.loads(json.dumps(before))
        after["materials"] = list(reversed(after["materials"]))
        text = self.describe(rd._snapshot_diff(before, after))
        self.assertIn("顺序变化", text)


class ConfirmBoxTests(unittest.TestCase):
    """确认框：边界说明必须在默认可见区域，默认取消。"""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def _capture(self, old: dict, new: dict):
        from PySide6.QtWidgets import QMessageBox
        from native_author.rules_window import RulesWindow

        captured: dict = {}
        original = QMessageBox

        class FakeBox:
            def __init__(self) -> None:
                pass

            def setWindowTitle(self, value):
                captured["title"] = value

            def setIcon(self, value):
                pass

            def setText(self, value):
                captured["text"] = value

            def setInformativeText(self, value):
                captured["info"] = value

            def setDetailedText(self, value):
                captured["details"] = value

            def setStandardButtons(self, value):
                captured["buttons"] = value

            def setDefaultButton(self, value):
                captured["default"] = value

            def exec(self):
                return 0

        shim = type("QMessageBox", (), {
            "Icon": original.Icon,
            "StandardButton": original.StandardButton,
            "__new__": lambda cls, *a, **k: FakeBox(),
        })
        import PySide6.QtWidgets as widgets
        widgets.QMessageBox = shim
        try:
            window = RulesWindow()
            diff = rd._snapshot_diff(old, new)
            window._confirm_snapshot_update(old, new, diff)
            window.close()
        finally:
            widgets.QMessageBox = original
        return captured, original

    def test_boundary_note_is_in_default_visible_text(self) -> None:
        old = _snapshot(0)
        new = _snapshot(1, "moved/c361-picture.png")
        captured, message_box = self._capture(old, new)
        self.assertIn("只更新选中快照", captured.get("text", ""),
                      "边界说明不许只藏在详情里")
        self.assertIn("规则文档保持原样", captured.get("text", ""))

    def test_default_button_is_cancel(self) -> None:
        old = _snapshot(0)
        new = _snapshot(1)
        captured, message_box = self._capture(old, new)
        self.assertEqual(captured.get("default"),
                         message_box.StandardButton.Cancel, "默认必须取消")

    def test_details_include_full_paths_and_digests(self) -> None:
        old = _snapshot(0, "assets/art.png")
        new = _snapshot(1, "moved/c361-picture.png")
        captured, _ = self._capture(old, new)
        details = captured.get("details", "")
        self.assertIn("moved/c361-picture.png", details)
        self.assertIn(old["contentDigest"], details, "详情要有完整旧 digest")
        self.assertIn(new["contentDigest"], details, "详情要有完整新 digest")


class UpdateStillWorksTests(unittest.TestCase):
    """本片不许破坏已通过的更新/拒绝门。"""

    def test_path_change_update_still_applies(self) -> None:
        project = rd.new_rules_project()
        base = rd.import_material_snapshot(project,
                                           json.dumps(_package(0), ensure_ascii=False))
        self.assertTrue(base.ok)
        outcome = rd.update_material_snapshot(
            base.project, base.project["materialImports"][0]["importId"],
            json.dumps(_package(1, "moved/c361-picture.png"), ensure_ascii=False))
        self.assertEqual(outcome.status, "updated")
        self.assertEqual(outcome.project["materialImports"][0]["assets"][0]
                         ["packagePath"], "moved/c361-picture.png")
        # 字节不变、importId 不变
        self.assertEqual(outcome.project["materialImports"][0]["importId"],
                         base.project["materialImports"][0]["importId"])

    def test_unchanged_still_unchanged(self) -> None:
        project = rd.new_rules_project()
        base = rd.import_material_snapshot(project,
                                           json.dumps(_package(0), ensure_ascii=False))
        outcome = rd.update_material_snapshot(
            base.project, base.project["materialImports"][0]["importId"],
            json.dumps(_package(0), ensure_ascii=False))
        self.assertEqual(outcome.status, "unchanged")

    def test_rollback_still_rejected(self) -> None:
        project = rd.new_rules_project()
        base = rd.import_material_snapshot(project,
                                           json.dumps(_package(3), ensure_ascii=False))
        outcome = rd.update_material_snapshot(
            base.project, base.project["materialImports"][0]["importId"],
            json.dumps(_package(1), ensure_ascii=False))
        self.assertEqual(outcome.status, "rejected")


if __name__ == "__main__":
    unittest.main()
