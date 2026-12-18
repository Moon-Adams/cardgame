"""M029 第 2–3 项：命名面的读取与变更（`layout_assets`）。

行内要点：`resolve_face` 按**三个稳定 ID** 取完整身份与图片字节；
`change_named_face` 改显示名**保持稳定 ID**、复制**整面深拷贝并共用图片**、
删除**只查本次编辑上下文的元素引用**并列出位置。

依据：`m029.md` 第 2–3 条、`editor-material-appearance/1.0.0/appearance.schema.json`
（face 的 `additionalProperties` 为 True，`displayName` 是合法扩展）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_layout_assets
```
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import layout_assets as la  # noqa: E402

BASE = ROOT / "packages" / "contracts" / "schema" / "native-author" / "1.1.0" / "examples"
# C373 的双槽反例与 C379 的卡属性样例都在各自证据目录
C373_MODEL = (ROOT / "reports" / "codex" / "TASK-00-15"
              / "20261208-round373" / "model")


class _Carrier:
    """在 `BASE` 与 C373 模型目录两处找夹具（`FIXTURES / name` 可用）。"""

    def __truediv__(self, name: str) -> Path:
        for directory in (BASE, C373_MODEL):
            candidate = directory / name
            if candidate.exists():
                return candidate
        return BASE / name


FIXTURES = _Carrier()


def package() -> dict:
    return json.loads((BASE / "material.json").read_text(encoding="utf-8"))


def project() -> dict:
    return json.loads((BASE / "rules-snapshot.json").read_text(encoding="utf-8"))


def material_id(document: dict) -> str:
    return document["materials"][0]["id"]


def faces_of(document: dict, wanted: str) -> list[dict]:
    return la.read_named_faces(document, wanted)


class ResolveTests(unittest.TestCase):
    def test_resolve_in_material_package(self) -> None:
        document = package()
        got = la.resolve_face(document, material_id(document), "front", "default")
        self.assertTrue(got["ok"], got["diagnostics"])
        self.assertEqual(got["displayName"], "default", "缺省显示 faceId")
        self.assertEqual(got["imageAssetId"], "lighthouse-front")
        self.assertIsNotNone(got["file"], "物料包里应能取到图片字节")
        self.assertEqual(got["diagnostics"], [])

    def test_returns_full_face_with_style(self) -> None:
        """C373 `QA-M029-RESOLVE-FACE01`：必须回完整面，`style` 不能丢。

        v1 只回 ID、显示名与图片文件记录，调用方拿不到 `style.fontSize`。
        """
        document = package()
        got = la.resolve_face(document, material_id(document), "front", "default")
        self.assertTrue(got["ok"], got["diagnostics"])
        self.assertIsNotNone(got.get("face"), "要回面本身")
        self.assertEqual((got["face"].get("style") or {}).get("fontSize"), 12.5)

    def test_mutating_result_does_not_write_back(self) -> None:
        document = package()
        got = la.resolve_face(document, material_id(document), "front", "default")
        got["face"]["style"]["fontSize"] = 99
        again = la.resolve_face(document, material_id(document), "front", "default")
        self.assertEqual((again["face"].get("style") or {}).get("fontSize"), 12.5,
                         "改结果不得回写原工程")

    def test_dual_slot_same_path_returns_owning_slot_bytes(self) -> None:
        """C379 `QA-M029-ASSET-OWNER01`：两个快照同路径不同字节，必须给归属槽的。

        夹具：第一槽 only `other-art`，第二槽 `lighthouse-front`，两者都用
        `assets/lighthouse.png` 但字节与摘要不同。v1 拍平索引后返回了第一槽的
        `20955bd0…`，而灯塔声明是第二槽的 `56f11711…`。
        """
        fixture = (FIXTURES / "conflicting-paths.json")
        if not fixture.exists():
            self.skipTest("C373 双槽夹具不在工作区")
        project = json.loads(fixture.read_text(encoding="utf-8"))
        got = la.resolve_face(project, "lighthouse_card", "front", "default")
        self.assertTrue(got["ok"], got["diagnostics"])
        self.assertEqual(got["diagnostics"], [], "同槽一致时不该有冲突诊断")
        self.assertTrue(str((got["asset"] or {}).get("contentDigest")).startswith(
            "sha256:56f11711"), "应为第二槽自己的声明摘要")
        self.assertEqual((got["file"] or {}).get("contentDigest"),
                         (got["asset"] or {}).get("contentDigest"),
                         "文件记录必须与声明同一份字节")

    def test_three_frozen_carriers_keep_frozen_png_digest(self) -> None:
        """三个合法载体都解析到冻结的灯塔 PNG 摘要。"""
        for name in ("material.json", "rules-inline.json", "rules-snapshot.json"):
            carrier = FIXTURES / name
            if not carrier.exists():
                continue
            project = json.loads(carrier.read_text(encoding="utf-8"))
            got = la.resolve_face(project, "lighthouse_card", "front", "default")
            self.assertTrue(got["ok"], f"{name}: {got['diagnostics']}")
            self.assertEqual(got["diagnostics"], [], name)
            digest = (got["file"] or {}).get("contentDigest")
            self.assertTrue(str(digest).startswith("sha256:bb0e6e28"),
                            f"{name} 的字节摘要应为冻结值，实际 {digest}")

    def test_resolve_in_rules_project_snapshot(self) -> None:
        document = project()
        got = la.resolve_face(document, material_id(package()), "front", "default")
        self.assertTrue(got["ok"], got["diagnostics"])
        self.assertIsNotNone(got["file"], "快照里应能取到图片字节")

    def test_same_face_same_identity_across_carriers(self) -> None:
        """同一面在物料包与规则工程里解析出**同一个**稳定身份。"""
        first = la.resolve_face(package(), material_id(package()), "front", "default")
        second = la.resolve_face(project(), material_id(package()), "front", "default")
        for key in ("materialId", "formId", "faceId", "imageAssetId"):
            self.assertEqual(first[key], second[key], key)

    def test_unknown_definition(self) -> None:
        got = la.resolve_face(package(), "nope", "front", "default")
        self.assertFalse(got["ok"])
        self.assertIn("没有这个物料定义", str(got["diagnostics"][0]))

    def test_unknown_form_and_face(self) -> None:
        document = package()
        self.assertFalse(la.resolve_face(document, material_id(document),
                                         "nope", "default")["ok"])
        self.assertFalse(la.resolve_face(document, material_id(document),
                                         "front", "nope")["ok"])


class RenameTests(unittest.TestCase):
    def test_rename_sets_display_name_and_keeps_ids(self) -> None:
        document = package()
        wanted = material_id(document)
        result = la.change_named_face(document, wanted, "front", "default",
                                      "rename", "灯塔正面")
        self.assertTrue(result.ok, result.diagnostics)
        faces = faces_of(result.package, wanted)
        self.assertEqual(faces[0]["faceId"], "default", "稳定 ID 不变")
        self.assertEqual(faces[0]["formId"], "front")
        self.assertEqual(faces[0]["shownAs"], "灯塔正面")
        self.assertEqual(result.package["materials"][0]["id"], wanted)

    def test_rename_keeps_font_size(self) -> None:
        document = package()
        result = la.change_named_face(document, material_id(document), "front",
                                      "default", "rename", "改名")
        self.assertTrue(result.ok, result.diagnostics)
        style = (result.package["materials"][0]["body"]["appearance"]["forms"][0]
                 ["faces"][0]["style"])
        self.assertEqual(style["fontSize"], 12.5, "改显示名不许动样式")

    def test_empty_text_reverts_to_face_id(self) -> None:
        document = package()
        wanted = material_id(document)
        named = la.change_named_face(document, wanted, "front", "default",
                                     "rename", "有名字")
        self.assertTrue(named.ok, named.diagnostics)
        cleared = la.change_named_face(named.package, wanted, "front",
                                      "default", "rename", "")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertEqual(faces_of(cleared.package, wanted)[0]["shownAs"],
                         "default")

    def test_input_not_mutated(self) -> None:
        document = package()
        before = json.dumps(document, sort_keys=True)
        la.change_named_face(document, material_id(document), "front",
                             "default", "rename", "x")
        self.assertEqual(json.dumps(document, sort_keys=True), before)


class CopyTests(unittest.TestCase):
    def test_copy_deep_copies_style_and_shares_image(self) -> None:
        document = package()
        wanted = material_id(document)
        result = la.change_named_face(document, wanted, "front", "default",
                                      "copy", "back")
        self.assertTrue(result.ok, result.diagnostics)
        source = document["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
        clone = result.package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][1]
        self.assertEqual(clone["faceId"], "back")
        self.assertEqual(clone["style"], source["style"], "整面样式深拷贝")
        self.assertEqual(clone["style"]["imageAssetId"],
                         source["style"]["imageAssetId"], "共用同一个图片 ID")
        self.assertIsNot(clone["style"], source["style"], "不是同一个对象")

    def test_copy_keeps_unknown_extensions(self) -> None:
        document = package()
        wanted = material_id(document)
        face = document["materials"][0]["body"]["appearance"]["forms"][0]["faces"][0]
        face["someExtension"] = {"a": [1, 2, 3]}
        result = la.change_named_face(document, wanted, "front", "default",
                                      "copy", "back")
        self.assertTrue(result.ok, result.diagnostics)
        clone = result.package["materials"][0]["body"]["appearance"]["forms"][0]["faces"][1]
        self.assertEqual(clone["someExtension"], {"a": [1, 2, 3]})

    def test_duplicate_face_id_refused(self) -> None:
        document = package()
        result = la.change_named_face(document, material_id(document), "front",
                                      "default", "copy", "default")
        self.assertFalse(result.ok)
        self.assertIn("已有命名面", str(result.diagnostics[0]))

    def test_blank_new_id_refused(self) -> None:
        document = package()
        self.assertFalse(la.change_named_face(document, material_id(document),
                                              "front", "default", "copy", " ")
                         .ok)


class RemoveTests(unittest.TestCase):
    def test_last_face_removable_when_unreferenced(self) -> None:
        """C373 `QA-M029-EMPTY-FACE01`：无引用的最后一面允许删。

        v1 硬拒"至少要留一个命名面"；但旧网页允许空 `faces`、冻结 schema 无最小长度，
        独立构造的 `faces=[]` 能通过 1.1.0 冻结校验，所以限制不该加在模型里。
        """
        document = package()
        result = la.change_named_face(document, material_id(document), "front",
                                      "default", "remove")
        self.assertTrue(result.ok, result.diagnostics)

    def test_unreferenced_face_removable(self) -> None:
        document = package()
        wanted = material_id(document)
        two = la.change_named_face(document, wanted, "front", "default",
                                   "copy", "spare")
        self.assertTrue(two.ok, two.diagnostics)
        removed = la.change_named_face(two.package, wanted, "front", "spare",
                                       "remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual([one["faceId"] for one in faces_of(removed.package,
                                                            wanted)],
                         ["default"])

    def test_element_reference_blocks_and_is_located(self) -> None:
        document = package()
        wanted = material_id(document)
        two = la.change_named_face(document, wanted, "front", "default",
                                   "copy", "spare")
        self.assertTrue(two.ok, two.diagnostics)
        holder = json.loads(json.dumps(two.package))
        holder["presentation"] = {"elements": [
            {"binding": {"appearance": {"definitionRef": {"id": wanted},
                                        "formId": "front",
                                        "faceId": "spare"}}}]}
        blocked = la.change_named_face(two.package, wanted, "front", "spare",
                                       "remove", project=holder)
        self.assertFalse(blocked.ok)
        message = str(blocked.diagnostics[0])
        self.assertIn("elements[0]", message, "要列出已用的元素位置")
        self.assertIn("spare", message)

    def test_two_elements_both_listed(self) -> None:
        """同一面可供两个元素引用 → 两条都要列出来。"""
        document = package()
        wanted = material_id(document)
        holder = json.loads(json.dumps(document))
        binding = {"appearance": {"definitionRef": {"id": wanted},
                                  "formId": "front", "faceId": "default"}}
        holder["presentation"] = {"elements": [{"binding": binding},
                                               {"binding": json.loads(
                                                   json.dumps(binding))}]}
        found = la.element_references(holder, wanted, "front", "default")
        self.assertEqual(len(found), 2)

    def test_rules_project_document_presentation_checked(self) -> None:
        document = project()
        wanted = material_id(package())
        document["document"]["presentation"] = {"elements": [
            {"binding": {"appearance": {"definitionRef": {"id": wanted},
                                        "formId": "front",
                                        "faceId": "default"}}}]}
        found = la.element_references(document, wanted, "front", "default")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("$.document.presentation.elements[0]"),
                        found)
        self.assertIn("无 id", found[0], "元素没有 id 时回退到位置")

    def test_plain_binding_without_appearance_ignored(self) -> None:
        document = package()
        wanted = material_id(document)
        holder = json.loads(json.dumps(document))
        holder["presentation"] = {"elements": [{"binding": {"text": "default"}}]}
        self.assertEqual(la.element_references(holder, wanted, "front",
                                               "default"), [])


class OperationTests(unittest.TestCase):
    def test_unknown_operation_refused(self) -> None:
        document = package()
        self.assertFalse(la.change_named_face(document, material_id(document),
                                              "front", "default", "boom").ok)

    def test_operation_list(self) -> None:
        self.assertEqual(la.OPERATIONS, ("rename", "copy", "remove"))


class AttachmentAnchorTests(unittest.TestCase):
    """C414 `QA-M029-ASSET-OWNER01`：纯附件回退要以**原文声明**为锚。"""

    ASSET = "lighthouse-front"

    def _base(self) -> dict:
        import json
        return json.loads((FIXTURES / "conflicting-paths.json").read_text(
            encoding="utf-8"))

    def _inline_definition(self, project: dict) -> dict:
        """把 lighthouse_card 定义搬到规则原文，让附件只能靠回退找。"""
        document = project["document"]
        for slot in project.get("materialImports") or []:
            for one in slot.get("materials") or []:
                if one.get("id") == "lighthouse_card":
                    document.setdefault("definitions", []).append({
                        "kind": "material", "id": "lighthouse_card",
                        "body": copy.deepcopy(one.get("body") or {})})
                    slot["materials"] = [
                        item for item in slot["materials"]
                        if item.get("id") != "lighthouse_card"]
        return project

    def test_two_slot_control_still_resolves(self) -> None:
        """对照：双槽原例仍按所属槽自包含解析。"""
        outcome = la.resolve_face(self._base(), "lighthouse_card", "front",
                                  "default")
        self.assertTrue(outcome["ok"], outcome["diagnostics"])
        self.assertTrue(str(
            (outcome["asset"] or {}).get("contentDigest", "")).startswith(
                "sha256:56f"))
        self.assertTrue(outcome["file"], "要带回实际字节")

    def test_no_attachment_matches_anchor_is_refused(self) -> None:
        """只有异内容附件时：具名拒绝、不返回任何字节、`ok=False`。

        v1 会 `ok=True` 并把异内容附件的 PNG 当合法结果返回。
        """
        project = self._inline_definition(self._base())
        outcome = la.resolve_face(project, "lighthouse_card", "front",
                                  "default")
        self.assertFalse(outcome["ok"], "与原文声明不符的附件不能当结果")
        self.assertIsNone(outcome["file"], "不能泄漏异内容字节")
        message = str(outcome["diagnostics"][0])
        self.assertIn(self.ASSET, message)
        self.assertIn("sha256:", message)

    def test_ok_is_consistent_with_diagnostics(self) -> None:
        """整体结果要和失败诊断一致：有诊断就不能 `ok=True`。"""
        project = self._inline_definition(self._base())
        outcome = la.resolve_face(project, "lighthouse_card", "front",
                                  "default")
        if outcome["diagnostics"]:
            self.assertFalse(outcome["ok"])


if __name__ == "__main__":
    unittest.main()
