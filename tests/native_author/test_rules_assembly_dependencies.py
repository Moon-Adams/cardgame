"""M031-接口：四类依赖来源、身份与诊断（`resolve_dependencies`）。

契约：`reports/codex/TASK-00-15/20261208-round366/dependencies.md`（B 工程决定）
与 C382 派工。样例：同目录 `dependency-project.json`（双槽）与
`remove-marker-candidate.json`（删标记候选）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest \
  tests.native_author.test_rules_assembly_dependencies
```
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402

SAMPLE_DIR = ROOT / "reports/codex/TASK-00-15/20261208-round366"
PROJECT = SAMPLE_DIR / "dependency-project.json"
CANDIDATE = SAMPLE_DIR / "remove-marker-candidate.json"


def project() -> dict:
    return json.loads(PROJECT.read_text(encoding="utf-8"))


def candidate() -> dict:
    return json.loads(CANDIDATE.read_text(encoding="utf-8"))


def slot_b_deps(body: dict) -> dict:
    return body["materialImports"][1]["dependencies"]


class FourKindsTests(unittest.TestCase):
    def test_all_four_kinds_resolve(self) -> None:
        """B 槽依赖：M.INIT（方法目录）、qaFace（事件）、shield（A 槽标记）、
        black（A 槽卡牌）。"""
        result = ra.resolve_dependencies(project(), "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])
        by_kind = {one.kind: one for one in result.entries}
        self.assertEqual(set(by_kind),
                         {"definitions", "markers", "events", "methods"})
        self.assertEqual(by_kind["definitions"].stable_id, "black")
        self.assertEqual(by_kind["markers"].stable_id, "shield")
        self.assertEqual(by_kind["events"].stable_id, "qaFace")
        self.assertEqual(by_kind["methods"].stable_id, "M.INIT")

    def test_sources_point_back_to_slot_a(self) -> None:
        result = ra.resolve_dependencies(project(), "")
        by_kind = {one.kind: one for one in result.entries}
        self.assertIn("materialImports[0]", by_kind["definitions"].source)
        self.assertIn("materialImports[0]", by_kind["markers"].source)
        self.assertIn("events", by_kind["events"].source)
        # C405：方法来源必须是**真的能打开**的 `0.2.9/method-catalog.json`，
        # 且下标要能按下标读回方法 ID（`tool-catalog.json` 里没有 methods 键）。
        source = by_kind["methods"].source
        self.assertIn("method-catalog.json", source)
        self.assertIn("0.2.9", source)
        self.assertTrue(source.endswith("methods[0]"), source)

    def test_reference_paths_are_exact(self) -> None:
        """诊断/引用要指到 `materialImports[i].dependencies.<kind>[j]`。"""
        result = ra.resolve_dependencies(project(), "")
        for entry in result.entries:
            self.assertEqual(
                entry.where,
                f"$.materialImports[1].dependencies.{entry.kind}[0]")

    def test_order_preserved(self) -> None:
        """**数组顺序维持摘要语义**：按槽与分类顺序输出。"""
        result = ra.resolve_dependencies(project(), "")
        kinds = [one.kind for one in result.entries]
        self.assertEqual(kinds, ["definitions", "markers", "events", "methods"])

    def test_input_not_mutated(self) -> None:
        body = project()
        before = json.dumps(body, sort_keys=True)
        ra.resolve_dependencies(body, "")
        self.assertEqual(json.dumps(body, sort_keys=True), before)

    def test_z_face_resolves_from_current_catalog(self) -> None:
        """B 的说明：样例中的 `Z.FACE` 也能按当前目录找到。"""
        body = project()
        slot_b_deps(body)["methods"] = ["Z.FACE"]
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])


class MissingAndWrongCategoryTests(unittest.TestCase):
    def test_missing_marker(self) -> None:
        body = project()
        slot_b_deps(body)["markers"] = ["nope"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("materialImports[1].dependencies.markers[0]", message)
        self.assertIn("标记定义", message)

    def test_map_used_as_marker(self) -> None:
        """B 的说明：把 `markers[0]` 改成 `route` 可观察**已定义地图被用作标记**。"""
        body = project()
        slot_b_deps(body)["markers"] = ["route"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("不是标记", message)
        self.assertIn("materialKind='map'", message)

    def test_pawn_used_as_marker(self) -> None:
        body = project()
        slot_b_deps(body)["markers"] = ["token"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("不是标记", str(result.diagnostics[0]))

    def test_call_id_is_not_an_event(self) -> None:
        """B 的说明：`qaFaceOp` 是调用 ID，不能充当事件 ID。"""
        body = project()
        slot_b_deps(body)["events"] = ["qaFaceOp"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("调用 ID 不能充当事件 ID", str(result.diagnostics[0]))

    def test_instance_id_is_not_a_definition(self) -> None:
        """B 的说明：`left` 是开局实例，不能充当定义 ID。"""
        body = project()
        slot_b_deps(body)["definitions"] = ["left"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("找不到来源", str(result.diagnostics[0]))

    def test_marker_definition_itself_is_a_definition(self) -> None:
        """B 的说明：`definitions` 可以命中标记定义本身。"""
        body = project()
        slot_b_deps(body)["definitions"] = ["shield"]
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])

    def test_unknown_method(self) -> None:
        body = project()
        slot_b_deps(body)["methods"] = ["NO.SUCH"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("不在本版方法目录里", str(result.diagnostics[0]))


class DuplicateTests(unittest.TestCase):
    def test_duplicate_in_same_array_rejected(self) -> None:
        """数组内重复：第二处下标 + 首次来源。"""
        body = project()
        slot_b_deps(body)["events"] = ["qaFace", "qaFace"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("dependencies.events[1]", message)
        self.assertIn("首次出现在下标 0", message)

    def test_duplicate_marker_rejected(self) -> None:
        body = project()
        slot_b_deps(body)["markers"] = ["shield", "shield"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("重复", str(result.diagnostics[0]))


class SlotSwapTests(unittest.TestCase):
    def test_removing_marker_candidate_is_rejected(self) -> None:
        """C366 的核心对照：把 A 槽换成删标记候选 → 拒绝，
        并指到 **B 槽 markers[0]** 与 A 槽移除的 shield。"""
        body = project()
        slot_a = body["materialImports"][0]["importId"]
        result = ra.resolve_dependencies(body, slot_a, candidate())
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("materialImports[1].dependencies.markers[0]", message,
                      "必须指到 B 槽的引用位置")
        self.assertIn("shield", message, "必须点出 A 槽移除的那个标记")

    def test_candidate_without_change_still_resolves(self) -> None:
        """换成**等价**候选（自己）也应通过，说明换槽逻辑本身没把人挡住。"""
        body = project()
        slot_a = body["materialImports"][0]["importId"]
        result = ra.resolve_dependencies(body, slot_a,
                                         body["materialImports"][0])
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])

    def test_unknown_slot_reported(self) -> None:
        result = ra.resolve_dependencies(project(), "没有这个槽", {})
        self.assertFalse(result.ok)
        self.assertIn("没有 importId", str(result.diagnostics[0]))

    def test_cross_slot_equal_definitions_share(self) -> None:
        """跨槽**等值**同名定义可共用；第三槽仍提供时，移除 A 槽仍能找到。"""
        body = project()
        slot_a = body["materialImports"][0]
        clone = copy.deepcopy(slot_a)
        clone["importId"] = "11111111-2222-3333-4444-555555555555"
        clone["dependencies"] = {"methods": [], "markers": [],
                                 "events": [], "definitions": []}
        body["materialImports"].append(clone)
        # 移除 A 槽（把它的 materials 清空），B 槽仍应找到 shield/black
        body["materialImports"][0]["materials"] = []
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])


class CatalogVersionTests(unittest.TestCase):
    def test_version_mismatch_is_not_fallen_back(self) -> None:
        """B 的说明：误传另一版目录时，**即使两版都有 M.INIT** 也要报版本不匹配。"""
        body = project()
        version = body["document"]["schemaVersion"]
        catalog = json.loads(
            (Path(rd.document_schema_dir(version)) / "method-catalog.json")
            .read_text(encoding="utf-8"))
        tampered = copy.deepcopy(catalog)
        tampered["schemaVersion"] = "0.2.8"
        result = ra.resolve_dependencies(body, "", method_catalog=tampered)
        self.assertFalse(result.ok)
        self.assertIn("不一致", str(result.diagnostics[0]))
        self.assertIn("不按默认版本回退", str(result.diagnostics[0]))

    def test_current_catalog_has_56_unique_methods(self) -> None:
        """B 的独立核查：0.2.9 目录含 56 个唯一方法 ID。"""
        body = project()
        catalog = json.loads(
            (Path(rd.document_schema_dir(body["document"]["schemaVersion"]))
             / "method-catalog.json").read_text(encoding="utf-8"))
        ids = [one["methodId"] for one in catalog["methods"]]
        self.assertEqual(len(ids), len(set(ids)), "方法 ID 必须唯一")
        self.assertEqual(len(ids), 56)

    def test_missing_schema_version_reported(self) -> None:
        body = project()
        del body["document"]["schemaVersion"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("schemaVersion", str(result.diagnostics[0]))


class ShapeTests(unittest.TestCase):
    def test_not_a_mapping(self) -> None:
        self.assertFalse(ra.resolve_dependencies(None, "").ok)

    def test_missing_document(self) -> None:
        self.assertFalse(ra.resolve_dependencies({"materialImports": []},
                                                 "").ok)

    def test_dependencies_not_a_mapping_tolerated(self) -> None:
        body = project()
        body["materialImports"][1]["dependencies"] = None
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, "没有 dependencies 数组不该报错")

    def test_non_list_dependencies_reported(self) -> None:
        body = project()
        body["materialImports"][1]["dependencies"]["events"] = "qaFace"
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("必须是数组", str(result.diagnostics[0]))

    def test_empty_string_entry_reported(self) -> None:
        body = project()
        slot_b_deps(body)["events"] = [""]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIn("非空字符串", str(result.diagnostics[0]))

    def test_ok_result_carries_project(self) -> None:
        result = ra.resolve_dependencies(project(), "")
        self.assertTrue(result.ok)
        self.assertIsNotNone(result.project)
        self.assertEqual(result.project["document"]["schemaVersion"], "0.2.9")

    def test_failure_keeps_no_project(self) -> None:
        """有诊断时**保留原工程**：结果不带候选工程。"""
        body = project()
        slot_b_deps(body)["markers"] = ["nope"]
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        self.assertIsNone(result.project)


class SlotReplacementTests(unittest.TestCase):
    """C383 `QA-M031-SLOT01`：换包资格 + 候选投影。"""

    def _import_id(self, body: dict) -> str:
        return str(body["materialImports"][0]["importId"])

    def test_legal_upgrade_projects_to_snapshot(self) -> None:
        """合法同源升版：结果必须是**可读的冻结快照**，不是候选包原文。

        v1 直接把候选包塞进槽里，成功结果带着 format/formatVersion、缺
        contentDigest，`validate_rules_project` 立刻拒绝。
        """
        from native_author import rules_document as rd
        body = project()
        replacement = candidate()
        # 候选仍要供得起 B 槽的依赖（shield 等），所以保留原有 materials
        replacement["materials"] = copy.deepcopy(
            body["materialImports"][0]["materials"])
        replacement["revision"] = int(body["materialImports"][0]["revision"]) + 1
        result = ra.resolve_dependencies(body, self._import_id(body),
                                         replacement)
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])
        slot = result.project["materialImports"][0]
        self.assertNotIn("format", slot, "快照不该带包信封键")
        self.assertNotIn("formatVersion", slot)
        self.assertIn("contentDigest", slot, "快照必须带内容摘要")
        self.assertEqual(slot["importId"], body["materialImports"][0]["importId"],
                         "槽位自己的 importId 要保留")
        self.assertEqual(rd.validate_rules_project(result.project), [],
                         "成功结果要能按规则工程格式读回")

    def test_foreign_package_is_refused(self) -> None:
        body = project()
        replacement = candidate()
        replacement["packageId"] = "foreign-package"
        result = ra.resolve_dependencies(body, self._import_id(body),
                                         replacement)
        self.assertFalse(result.ok, "不同 packageId 不能换包")
        self.assertIn("packageId", str(result.diagnostics[0]))

    def test_same_revision_different_content_is_refused(self) -> None:
        body = project()
        replacement = candidate()
        replacement["revision"] = body["materialImports"][0]["revision"]
        replacement["materials"] = []          # 同修订、内容不同
        result = ra.resolve_dependencies(body, self._import_id(body),
                                         replacement)
        self.assertFalse(result.ok, "同修订异内容不能隐式替换")
        self.assertIn("内容不同", str(result.diagnostics[0]))

    def test_rollback_is_refused(self) -> None:
        body = project()
        body["materialImports"][0]["revision"] = 1
        replacement = candidate()
        replacement["revision"] = 0
        result = ra.resolve_dependencies(body, self._import_id(body),
                                         replacement)
        self.assertFalse(result.ok, "修订回退要拒")
        self.assertIn("回退", str(result.diagnostics[0]))

    def test_failed_replacement_keeps_input(self) -> None:
        body = project()
        before = json.dumps(body, sort_keys=True)
        replacement = candidate()
        replacement["packageId"] = "foreign-package"
        result = ra.resolve_dependencies(body, self._import_id(body),
                                         replacement)
        self.assertFalse(result.ok)
        self.assertIsNone(result.project, "失败不返回候选工程")


class SourceAndDiagnosticTests(unittest.TestCase):
    """C383 `QA-M031-SOURCE01` / `DIAG01` / `ASSET01`。"""

    def test_legal_region_definition_is_a_source(self) -> None:
        """`table` 是**区域**定义，同样是合法注入定义（v1 只看 material 才漏掉它）。"""
        body = project()
        slot_b_deps(body)["definitions"] = ["table"]
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])
        entry = result.entries[0]
        self.assertEqual(entry.stable_id, "table")
        self.assertIn("$.document.definitions[", entry.source,
                      "来源要追到实际下标，不能只到槽根")

    def test_snapshot_source_reaches_material_index(self) -> None:
        """快照来源要给到 `materials[i]`，不只到槽根。"""
        result = ra.resolve_dependencies(project(), "")
        self.assertTrue(result.ok)
        by_kind = {one.kind: one for one in result.entries}
        self.assertIn("materials[", by_kind["definitions"].source)
        self.assertIn("materials[", by_kind["markers"].source)

    def test_duplicate_event_is_refused(self) -> None:
        """同 ID 事件在两个位置都声明 -> 拒（v1 取第一个就成功）。"""
        body = project()
        events = body["document"]["events"]
        events.append(copy.deepcopy(events[0]))
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok, "重复事件必须拒")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("出现 2 次", message)

    def test_wrong_class_names_the_provider_path(self) -> None:
        """改类时诊断要同时给消费方与**提供方**路径（DIAG01）。"""
        body = project()
        for one in body["materialImports"][0]["materials"]:
            if one.get("id") == "shield":
                one["body"] = {"materialKind": "pawn"}
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok)
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("$.materialImports[0].materials[", message,
                      "要指出提供方在 A 槽的哪个 material")
        self.assertIn("$.materialImports[1].dependencies.markers", message,
                      "也要指出消费方位置")

    def test_catalog_problem_is_reported_per_method(self) -> None:
        """目录版本不符：逐条方法依赖报错，其余三类仍被核查（DIAG01）。"""
        body = project()
        catalog = {"schemaVersion": "0.2.11", "methods": []}
        result = ra.resolve_dependencies(body, "", method_catalog=catalog)
        self.assertFalse(result.ok)
        methods = [one for one in result.diagnostics
                   if "methods[" in str(one.path)]
        self.assertTrue(methods, f"要逐条报方法依赖：{result.diagnostics}")
        self.assertIn("0.2.11", str(methods[0]))
        kinds = {one.kind for one in result.entries}
        self.assertIn("definitions", kinds, "其余条目要保留可核查")
        self.assertIn("markers", kinds)

    def test_same_path_different_bytes_is_refused(self) -> None:
        """候选与另一槽共用包内路径但字节不同 -> 拒（ASSET01）。"""
        body = project()
        a = body["materialImports"][0]
        b = body["materialImports"][1]
        shared = "images/a.png"
        for slot, asset_id, raw in ((a, "asset-a", b"\xff\x00\x00"),
                                    (b, "asset-b", b"\x00\xff\x00")):
            slot.setdefault("files", []).append({
                "packagePath": shared,
                "mediaType": "image/png",
                "contentDigest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                "dataBase64": base64.b64encode(raw).decode("ascii")})
            slot.setdefault("assets", []).append({
                "assetId": asset_id, "packagePath": shared,
                "mediaType": "image/png",
                "contentDigest": "sha256:" + hashlib.sha256(raw).hexdigest()})
        result = ra.resolve_dependencies(body, "")
        self.assertFalse(result.ok, "同路径异字节必须拒")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn(shared, message)

    def test_different_paths_equal_bytes_keep_both(self) -> None:
        """同字节在不同路径：不算冲突，两个路径身份都保留（ASSET01 对照）。"""
        body = project()
        a = body["materialImports"][0]
        b = body["materialImports"][1]
        raw = b"\xff\x00\x00"
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        payload = base64.b64encode(raw).decode("ascii")
        for slot, asset_id, path in ((a, "asset-a", "images/a.png"),
                                     (b, "asset-b", "images/b.png")):
            slot.setdefault("files", []).append({
                "packagePath": path, "mediaType": "image/png",
                "contentDigest": digest, "dataBase64": payload})
            slot.setdefault("assets", []).append({
                "assetId": asset_id, "packagePath": path,
                "mediaType": "image/png", "contentDigest": digest})
        result = ra.resolve_dependencies(body, "")
        self.assertTrue(result.ok, [str(one) for one in result.diagnostics])


if __name__ == "__main__":
    unittest.main()
