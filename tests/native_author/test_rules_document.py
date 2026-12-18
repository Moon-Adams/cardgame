"""N2b 第 1、2 步回归：规则工程文件 + 内置种子 + 单槽快照导入。

`EC-NEXT-N2B-RULES-WINDOW / 2026-12-06-v1` 细则第 1、2 步。

覆盖：
- **严格读取**：重复键 / NaN / 坏 JSON 拒；正式信封 schema；
  `importId` 唯一且 UUIDv4；快照过正式物料契约 + `contentDigest` 比对 + 素材可解码。
- **版本白名单**：19 个版本可读；`0.2.7`/`0.2.8`/`0.2.10`/未知版本具名拒；
  逐字保 `schemaVersion`，**不自动升级**。
- **原子保存**：成功写盘；坏工程 / 写失败 → 磁盘字节不变。
- **内置种子**：无需手写 JSON 即可得到合法 document；深拷贝互不影响。
- **单槽导入**：空槽导入一次；重复同内容**无操作且保 importId**；同版异内容拒；
  较新 revision 提示待后续；版本回退拒；第二包拒；非空依赖拒。全部**保旧工程**。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


def _material_package(package_id: str = "shop", revision: int = 0) -> dict:
    package = md.empty_material_package(package_id)
    package["revision"] = revision
    package = md.add_card_material(package, "card_a").package
    return package


def _text(package: dict) -> str:
    return json.dumps(package, ensure_ascii=False)


class StrictReadTests(unittest.TestCase):
    """严格 JSON 与信封/schema 门。"""

    def test_duplicate_keys_rejected(self) -> None:
        self.assertFalse(rd.read_rules_project('{"a": 1, "a": 2}').ok)

    def test_nan_rejected(self) -> None:
        self.assertFalse(rd.read_rules_project('{"format": NaN}').ok)

    def test_broken_json_rejected(self) -> None:
        self.assertFalse(rd.read_rules_project("{oops").ok)

    def test_wrong_format_const_rejected(self) -> None:
        project = rd.new_rules_project()
        project["format"] = "cardgame-material-package"
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems)
        self.assertIn("$.format", str(problems[0]))

    def test_missing_material_imports_rejected(self) -> None:
        project = rd.new_rules_project()
        del project["materialImports"]
        self.assertTrue(rd.validate_rules_project(project))

    def test_good_project_passes(self) -> None:
        project = rd.new_rules_project()
        self.assertEqual(rd.validate_rules_project(project), [])
        self.assertTrue(rd.read_rules_project(json.dumps(project)).ok)


class VersionWhitelistTests(unittest.TestCase):
    """document 必须按自己声明的版本校验，白名单与 validate.ts 一致。"""

    def test_whitelist_has_nineteen_versions(self) -> None:
        self.assertEqual(len(rd.SUPPORTED_SCHEMA_VERSIONS), 19)
        for version in ("0.1.0", "0.1.9", "0.2.0", "0.2.6", "0.2.9", "0.2.11"):
            self.assertIn(version, rd.SUPPORTED_SCHEMA_VERSIONS)

    def test_excluded_versions_are_not_supported(self) -> None:
        for version in ("0.2.7", "0.2.8", "0.2.10"):
            self.assertNotIn(version, rd.SUPPORTED_SCHEMA_VERSIONS,
                             "这几个版本不在 validate.ts 的已发布集合里")
            self.assertIsNone(rd.document_schema_dir(version))

    def test_whitelisted_schema_dirs_all_exist(self) -> None:
        for version in rd.SUPPORTED_SCHEMA_VERSIONS:
            directory = rd.document_schema_dir(version)
            self.assertIsNotNone(directory, version)
            self.assertTrue((directory / "author-package.schema.json").is_file(),
                            f"{version} 缺 author-package.schema.json")

    def test_unsupported_version_named_rejected(self) -> None:
        project = rd.new_rules_project()
        for version in ("0.2.7", "9.9.9", "0.3.0"):
            with self.subTest(version=version):
                broken = json.loads(json.dumps(project))
                broken["document"]["schemaVersion"] = version
                problems = rd.validate_rules_project(broken)
                self.assertTrue(problems)
                self.assertIn("schemaVersion", str(problems[0]))
                self.assertIn(version, str(problems[0]))

    def test_schema_version_is_preserved_verbatim(self) -> None:
        project = rd.new_rules_project()
        self.assertEqual(project["document"]["schemaVersion"], "0.1.0")
        reread = rd.read_rules_project(json.dumps(project))
        self.assertTrue(reread.ok)
        self.assertEqual(reread.package["document"]["schemaVersion"], "0.1.0",
                         "读取不能改写版本")


class AtomicSaveTests(unittest.TestCase):
    """保存要么整份写成，要么磁盘不变。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="n2b_save_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_save_then_read_back(self) -> None:
        project = rd.new_rules_project()
        target = self.directory / "规则 工程.json"
        result = rd.save_rules_project(project, target)
        self.assertTrue(result.ok, result.diagnostics)
        reread = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(reread.ok, reread.diagnostics)

    def test_rejected_project_does_not_touch_disk(self) -> None:
        target = self.directory / "规则.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), target).ok)
        before = target.read_bytes()
        result = rd.save_rules_project({"format": "wrong"}, target)
        self.assertFalse(result.ok)
        self.assertEqual(target.read_bytes(), before, "坏工程不许改盘")

    def test_writer_failure_does_not_touch_disk(self) -> None:
        target = self.directory / "规则.json"
        self.assertTrue(rd.save_rules_project(rd.new_rules_project(), target).ok)
        before = target.read_bytes()
        result = rd.save_rules_project(rd.new_rules_project(), target,
                                       writer=lambda path, text: False)
        self.assertFalse(result.ok)
        self.assertEqual(target.read_bytes(), before)


class SeedTests(unittest.TestCase):
    """内置种子让作者不用写 JSON。"""

    def test_seed_is_byte_copy_of_fixture(self) -> None:
        fixture = ROOT / "tests" / "rules_v1" / "fixtures" / "contracts" / \
            "author-package.valid.json"
        self.assertEqual(rd.RULES_SEED_PATH.read_bytes(), fixture.read_bytes(),
                         "种子必须原字节复制，不能重排")

    def test_new_project_is_valid_without_handwritten_json(self) -> None:
        project = rd.new_rules_project()
        self.assertEqual(project["format"], "cardgame-rules-project")
        self.assertEqual(project["formatVersion"], "1.0.0")
        self.assertEqual(project["materialImports"], [])
        self.assertEqual(rd.validate_rules_project(project), [])

    def test_package_id_override_changes_only_that_field(self) -> None:
        baseline = rd.new_rules_project()
        renamed = rd.new_rules_project("my-rules")
        self.assertEqual(renamed["document"]["packageId"], "my-rules")
        self.assertEqual(renamed["document"]["schemaVersion"],
                         baseline["document"]["schemaVersion"])
        self.assertEqual(renamed["document"]["definitions"],
                         baseline["document"]["definitions"])

    def test_deep_copy_is_independent(self) -> None:
        first = rd.new_rules_project()
        first["document"]["definitions"][0]["id"] = "mutated"
        second = rd.new_rules_project()
        self.assertNotEqual(second["document"]["definitions"][0]["id"], "mutated",
                            "两次新建不能共享可变结构")


class ImportSnapshotTests(unittest.TestCase):
    """单槽导入的全部拒绝/接受分支，且失败一律保旧。"""

    def setUp(self) -> None:
        self.project = rd.new_rules_project()

    def test_import_one_snapshot(self) -> None:
        outcome = rd.import_material_snapshot(self.project, _text(_material_package()))
        self.assertEqual(outcome.status, "imported")
        self.assertTrue(outcome.changed)
        self.assertEqual(len(outcome.project["materialImports"]), 1)
        snapshot = outcome.project["materialImports"][0]
        self.assertEqual(snapshot["packageId"], "shop")
        self.assertEqual(snapshot["revision"], 0)
        self.assertEqual(uuid.UUID(snapshot["importId"]).version, 4)
        self.assertTrue(snapshot["contentDigest"].startswith("sha256:"))
        self.assertEqual(rd.validate_rules_project(outcome.project), [])

    def test_snapshot_only_has_frozen_keys(self) -> None:
        outcome = rd.import_material_snapshot(self.project, _text(_material_package()))
        snapshot = outcome.project["materialImports"][0]
        self.assertEqual(set(snapshot), set(rd.SNAPSHOT_KEYS))

    def test_repeat_import_is_noop_and_keeps_import_id(self) -> None:
        text = _text(_material_package())
        first = rd.import_material_snapshot(self.project, text)
        again = rd.import_material_snapshot(first.project, text)
        self.assertEqual(again.status, "unchanged")
        self.assertFalse(again.changed)
        self.assertEqual(again.project["materialImports"][0]["importId"],
                         first.project["materialImports"][0]["importId"],
                         "重复导入必须保 importId")

    def test_same_revision_different_content_rejected(self) -> None:
        text = _text(_material_package())
        first = rd.import_material_snapshot(self.project, text)
        altered = _material_package()
        altered = md.add_card_material(altered, "card_b").package
        outcome = rd.import_material_snapshot(first.project, _text(altered))
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(json.dumps(outcome.project, sort_keys=True),
                         json.dumps(first.project, sort_keys=True),
                         "拒了就不许改工程")

    def test_newer_revision_says_update_pending(self) -> None:
        first = rd.import_material_snapshot(self.project, _text(_material_package()))
        newer = _material_package(revision=1)
        outcome = rd.import_material_snapshot(first.project, _text(newer))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("较新版本", str(outcome.diagnostics[0]))
        self.assertIn("后续", str(outcome.diagnostics[0]))
        self.assertEqual(outcome.project, first.project)

    def test_second_package_rejected_keeps_old(self) -> None:
        first = rd.import_material_snapshot(self.project, _text(_material_package()))
        other = md.empty_material_package("another-shop")
        outcome = rd.import_material_snapshot(first.project, _text(other))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("只支持导入一个物料包", str(outcome.diagnostics[0]))
        self.assertEqual(outcome.project["materialImports"][0]["packageId"], "shop")

    def test_non_empty_dependencies_rejected(self) -> None:
        package = _material_package()
        package["dependencies"]["methods"] = ["some_method"]
        outcome = rd.import_material_snapshot(self.project, _text(package))
        self.assertEqual(outcome.status, "rejected")
        self.assertIn("未接依赖", str(outcome.diagnostics[0]))
        self.assertEqual(outcome.project["materialImports"], [])

    def test_existing_project_with_dependencies_still_opens(self) -> None:
        """已存非空依赖的规则工程要能原样打开（限制只在新导入入口）。

        注意：依赖必须在**包生成摘要之前**就在，否则 contentDigest 对不上
        —— 这是校验该拦的，不然后面那条断言就成了自欺。
        """
        package = _material_package()
        package["dependencies"]["methods"] = ["legacy_method"]
        snapshot = rd.build_snapshot(package)
        self.assertEqual(len(snapshot["dependencies"]["methods"]), 1)
        project = rd.new_rules_project()
        project["materialImports"] = [snapshot]
        self.assertEqual(rd.validate_rules_project(project), [],
                         "历史工程的非空依赖不该在读取时被拒")

    def test_bad_material_rejected(self) -> None:
        outcome = rd.import_material_snapshot(self.project, "{not json")
        self.assertEqual(outcome.status, "rejected")
        self.assertEqual(outcome.project["materialImports"], [])

    def test_tampered_digest_rejected(self) -> None:
        project = rd.new_rules_project()
        snapshot = rd.build_snapshot(_material_package())
        snapshot["contentDigest"] = "sha256:" + "0" * 64
        project["materialImports"] = [snapshot]
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems)
        self.assertIn("contentDigest", str(problems[0]))

    def test_non_v4_import_id_rejected(self) -> None:
        project = rd.new_rules_project()
        snapshot = rd.build_snapshot(_material_package(), import_id=str(uuid.uuid1()))
        project["materialImports"] = [snapshot]
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems)
        self.assertIn("UUIDv4", str(problems[0]))

    def test_duplicate_import_ids_rejected(self) -> None:
        project = rd.new_rules_project()
        first = rd.build_snapshot(_material_package())
        second = rd.build_snapshot(_material_package("second"),
                                   import_id=first["importId"])
        project["materialImports"] = [first, second]
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems)
        self.assertIn("importId", str(problems[0]))


class RoundTripTests(unittest.TestCase):
    """导入 → 保存 → 读回，快照与身份完整。"""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix="n2b_round_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_import_save_reopen_keeps_snapshot(self) -> None:
        project = rd.new_rules_project()
        outcome = rd.import_material_snapshot(project, _text(_material_package()))
        self.assertEqual(outcome.status, "imported")
        target = self.directory / "规则 工程.json"
        self.assertTrue(rd.save_rules_project(outcome.project, target).ok)
        reread = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(reread.ok, reread.diagnostics)
        before = outcome.project["materialImports"][0]
        after = reread.package["materialImports"][0]
        self.assertEqual(before["importId"], after["importId"])
        self.assertEqual(before["contentDigest"], after["contentDigest"])
        self.assertEqual(json.dumps(before, sort_keys=True),
                         json.dumps(after, sort_keys=True))
        self.assertEqual(reread.package["document"]["schemaVersion"], "0.1.0")


class ExternalSchemaRegistryTests(unittest.TestCase):
    """C384 `QA-M024-FORM-SCHEMA01`：按发布标识补注册外部冻结 schema。"""

    def _with_appearance(self, appearance):
        from native_author import material_document as md
        from native_author import rules_assembly as ra
        body = ra.load_sample_project()
        slot = body["materialImports"][0]
        black = next(one for one in slot["materials"] if one["id"] == "black")
        black["body"]["appearance"] = appearance
        slot["contentDigest"] = md.identity_of(slot)
        return body

    def test_external_appearance_ref_resolves(self) -> None:
        """规则版本 registry 要能解析 author-package 里的外部外观 $ref。

        v1 只注册规则版本目录，这条外部引用解析不了（Unresolvable）。
        """
        directory = rd.document_schema_dir("0.2.9")
        registry = rd._version_registry(directory)
        self.assertIsNotNone(registry)
        uri = ("https://cardgame.local/editor-material-appearance/1.0.0/"
               "appearance.schema.json")
        registry.resolver().lookup(uri)      # 解析不了会抛异常

    def test_legal_appearance_passes(self) -> None:
        project = self._with_appearance({
            "version": "1.0.0",
            "forms": [{"formId": "playingCard",
                       "faces": [{"faceId": "front", "style": {}}]}],
        })
        self.assertEqual(rd.validate_rules_project(project), [])

    def test_appearance_without_forms_is_refused(self) -> None:
        project = self._with_appearance({"version": "1.0.0"})
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems, "缺 forms 要按 schema 拒")
        self.assertIn("appearance", str(problems[0]))

    def test_appearance_unknown_asset_is_refused(self) -> None:
        project = self._with_appearance({
            "version": "1.0.0",
            "forms": [{"formId": "f", "faces": [
                {"faceId": "a", "style": {"imageAssetId": "nope"}}]}],
        })
        problems = rd.validate_rules_project(project)
        self.assertTrue(problems)
        self.assertIn("imageAssetId", str(problems[0]))

    def test_loader_registry_resolves_too(self) -> None:
        """`rules_v1.model.loader.build_registry` 是另一处注册入口。"""
        from rules_v1.model import loader
        registry = loader.build_registry(loader.SCHEMA_DIR)
        registry.resolver().lookup(
            "https://cardgame.local/editor-material-appearance/1.0.0/"
            "appearance.schema.json")


class GeometryDecimalWriteTests(unittest.TestCase):
    """B417-L `QA-M030-GEOMETRY01`：写入口必须用与读**同一套**口径。"""

    DISPATCH = (Path(__file__).resolve().parents[2] / 'reports' / 'codex'
                / 'workflow' / '20261209-m030-dispatch')

    def _fixture(self, name: str) -> dict:
        return json.loads((self.DISPATCH / name).read_text(encoding='utf-8'))

    def _target(self, name: str) -> Path:
        holder = Path(tempfile.mkdtemp(prefix='m030geo_'))
        target = holder / name
        target.write_text('{"sentinel":"original"}', encoding='utf-8')
        return target

    def test_fractional_geometry_is_refused_and_file_kept(self) -> None:
        """1.0.0 的 `x=10.5`：写盘要拒、要定位、要保住原目标文件。

        修前 `save_rules_project` 直接成功，把目标文件覆盖成一个自己读不回的件。
        """
        project = self._fixture('geometry-1.0.0-10.5.json')
        target = self._target('geo.json')
        result = rd.save_rules_project(project, target)
        self.assertFalse(result.ok, "1.0.0 不许写入小数几何")
        message = str(result.diagnostics[0])
        self.assertIn('presentation', message)
        self.assertIn('x', message)
        self.assertIn('不接受小数', message)
        self.assertEqual(target.read_text(encoding='utf-8'),
                         '{"sentinel":"original"}',
                         "拒绝时原目标文件必须保留")

    def test_integer_geometry_still_saves_and_reopens(self) -> None:
        """整数对照：可保存、可重开。"""
        project = self._fixture('geometry-1.0.0-10.json')
        target = self._target('geo10.json')
        result = rd.save_rules_project(project, target)
        self.assertTrue(result.ok, result.diagnostics)
        reopened = rd.read_rules_project(target.read_text(encoding='utf-8'))
        self.assertTrue(reopened.ok, reopened.diagnostics)

    def test_write_criterion_matches_read_criterion(self) -> None:
        """写的判据不能比读松：读拒的，写也必须拒。"""
        project = self._fixture('geometry-1.0.0-10.5.json')
        text = json.dumps(project, ensure_ascii=False, indent=2)
        read_outcome = rd.read_rules_project(text)
        self.assertFalse(read_outcome.ok, "读口径本就拒绝小数")
        save_outcome = rd.save_rules_project(
            project, self._target('geo-same.json'))
        self.assertFalse(save_outcome.ok, "写口径必须同样拒绝")

    def test_new_version_geometry_decimal_still_refused(self) -> None:
        """1.1.0 只开放**字号**，几何小数仍须拒。"""
        project = self._fixture('geometry-1.1.0-10.json')
        elements = project['document']['presentation']['elements']
        elements[0]['x'] = 10.5
        target = self._target('geo110.json')
        result = rd.save_rules_project(project, target)
        self.assertFalse(result.ok, "1.1.0 不放宽几何小数")
        self.assertEqual(target.read_text(encoding='utf-8'),
                         '{"sentinel":"original"}')


class GeometryVersionTests(unittest.TestCase):
    """M030-FILE-C422 / C423：规则工程 **1.2.0** 的元素几何小数。

    两条具名：**1.2.0 的 10.5 保存重开** 与
    **旧几何写门、非整数图层拒绝且原文件不变**。
    """

    SAMPLE = (ROOT / "packages" / "contracts" / "schema" / "native-author"
              / "1.2.0" / "geometry.json")

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m030file_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _sample(self) -> str:
        return self.SAMPLE.read_text(encoding="utf-8")

    def test_reads_120_with_decimal_geometry(self) -> None:
        result = rd.read_rules_project(self._sample())
        self.assertTrue(result.ok, result.diagnostics)
        presentation = result.package["document"]["presentation"]
        self.assertEqual(presentation["elements"][0]["x"], 10.5,
                         "1.2.0 的元素 x 按十进制读")
        self.assertEqual(presentation["canvas"],
                         {"width": 800, "height": 600, "extra": "keep"},
                         "canvas 扩展键保留")

    def test_save_and_reopen_10_5(self) -> None:
        """具名 ①：**1.2.0 的 10.5 保存重开**。"""
        first = rd.read_rules_project(self._sample())
        self.assertTrue(first.ok, first.diagnostics)
        target = self.workspace / "另存 的工程.json"
        saved = rd.save_rules_project(first.package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        presentation = back.package["document"]["presentation"]
        self.assertEqual(presentation["elements"][0]["x"], 10.5)
        self.assertEqual(presentation["canvas"]["extra"], "keep")
        self.assertEqual(back.package["formatVersion"], "1.2.0")

    def test_old_versions_still_refuse_geometry_decimals(self) -> None:
        """具名 ②：**旧几何写门**——1.0.0 / 1.1.0 都不放宽。"""
        sample = json.loads(self._sample())
        for version in ("1.0.0", "1.1.0"):
            project = json.loads(json.dumps(sample))
            project["formatVersion"] = version
            target = self.workspace / f"旧版-{version}.json"
            target.write_text('{"sentinel":"original"}', encoding="utf-8")
            saved = rd.save_rules_project(project, target)
            self.assertFalse(saved.ok, f"{version} 不放宽几何小数")
            self.assertEqual(target.read_text(encoding="utf-8"),
                             '{"sentinel":"original"}',
                             "被拒时目标文件保原字节")

    def test_120_refuses_decimal_zindex(self) -> None:
        """具名 ②：**非整数图层拒绝且原文件不变**。"""
        project = json.loads(self._sample())
        element = project["document"]["presentation"]["elements"][0]
        element["zIndex"] = 1.5
        target = self.workspace / "图层小数.json"
        target.write_text('{"sentinel":"original"}', encoding="utf-8")
        saved = rd.save_rules_project(project, target)
        self.assertFalse(saved.ok, "zIndex 在 1.2.0 仍是整数")
        self.assertEqual(target.read_text(encoding="utf-8"),
                         '{"sentinel":"original"}')

    def test_120_reads_back_its_own_saved_file(self) -> None:
        """写盘口径与读取口径同一判据：存下去的文件必须自己读得回来。"""
        first = rd.read_rules_project(self._sample())
        self.assertTrue(first.ok, first.diagnostics)
        target = self.workspace / "自读.json"
        self.assertTrue(rd.save_rules_project(first.package, target).ok)
        again = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(again.ok, again.diagnostics)
        self.assertEqual(
            again.package["document"]["presentation"]["elements"],
            first.package["document"]["presentation"]["elements"])


class GeometryUpgradeTests(unittest.TestCase):
    """M030-UPGRADE-C424：旧文件**另存**升为 1.2.0（不原地升版）。

    两条具名：**旧文件另存升级重开** 与 **同址拒绝、失败保原件**。
    """

    SAMPLE = (ROOT / "packages" / "contracts" / "schema" / "native-author"
              / "1.2.0" / "geometry.json")

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m030up_"))
        self.addCleanup(shutil.rmtree, self.workspace, True)

    def _old(self, version: str = "1.1.0") -> dict:
        project = json.loads(self.SAMPLE.read_text(encoding="utf-8"))
        project["formatVersion"] = version
        for element in project["document"]["presentation"]["elements"]:
            for key in ("x", "y", "width", "height"):
                if isinstance(element[key], float):
                    element[key] = int(element[key])
        return project

    def test_fractional_100_source_is_refused_and_target_kept(self) -> None:
        """C426 `QA-M030-UPGRADE01`：1.0.0 的 `x=10.5` 不能升版，目标原字节不动。

        修前 `save_geometry_copy` 只跑结构校验，小数几何能过它就升成 1.2.0 写出去，
        等于把一份"自己读不回"的工程带给新版本。
        """
        old = self._old("1.0.0")
        old["document"]["presentation"]["elements"][0]["x"] = 10.5
        target = self.workspace / "不该写.json"
        target.write_bytes(b'{"sentinel": "original"}')
        result = rd.save_geometry_copy(old, None, target)
        self.assertFalse(result.ok, "小数几何的 1.0.0 工程不能升版")
        self.assertTrue(result.diagnostics)
        self.assertIn("不接受小数", str(result.diagnostics[0]))
        self.assertEqual(target.read_bytes(), b'{"sentinel": "original"}',
                         "拒绝时目标文件必须原字节不动")

    def test_legal_100_integer_upgrade_still_works(self) -> None:
        """合法对照：1.0.0 的整数几何仍可另存 1.2.0 并重开。"""
        old = self._old("1.0.0")
        target = self.workspace / "合法升版.json"
        result = rd.save_geometry_copy(old, None, target)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.detail["fromVersion"], "1.0.0")
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["formatVersion"], "1.2.0")

    def test_old_file_saved_as_120_and_reopened(self) -> None:
        """具名 ①：**旧文件另存升级重开**——内层与原文件一致。"""
        old = self._old()
        source = self.workspace / "旧版 工程.json"
        target = self.workspace / "升版 工程.json"
        self.assertTrue(rd.save_rules_project(old, source).ok)
        result = rd.save_geometry_copy(old, source, target)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.detail["fromVersion"], "1.1.0")
        self.assertEqual(result.detail["toVersion"], "1.2.0")

        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["formatVersion"], "1.2.0")
        self.assertEqual(back.package["document"], old["document"],
                         "内层文档逐字段不变")
        self.assertEqual(
            back.package["document"]["presentation"]["canvas"]["extra"],
            "keep")

    def test_same_path_is_refused_and_original_kept(self) -> None:
        """具名 ②：**同址拒绝、失败保原件**。"""
        old = self._old()
        source = self.workspace / "原文件.json"
        self.assertTrue(rd.save_rules_project(old, source).ok)
        before = source.read_bytes()
        result = rd.save_geometry_copy(old, source, source)
        self.assertFalse(result.ok)
        self.assertEqual(source.read_bytes(), before,
                         "同址被拒时原文件保原字节")

    def test_already_120_is_refused(self) -> None:
        project = json.loads(self.SAMPLE.read_text(encoding="utf-8"))
        result = rd.save_geometry_copy(project, None,
                                       self.workspace / "x.json")
        self.assertFalse(result.ok)
        self.assertIn("不需要另存升版", result.diagnostics[0].message)

    def test_unsupported_version_is_refused(self) -> None:
        project = json.loads(self.SAMPLE.read_text(encoding="utf-8"))
        project["formatVersion"] = "0.9.0"
        result = rd.save_geometry_copy(project, None,
                                       self.workspace / "y.json")
        self.assertFalse(result.ok)
        self.assertIn("只支持把", result.diagnostics[0].message)

    def test_source_path_may_be_empty(self) -> None:
        """`source_path` 为空表示**未落盘**，仍可另存。"""
        result = rd.save_geometry_copy(self._old(), "",
                                       self.workspace / "未落盘.json")
        self.assertTrue(result.ok, result.diagnostics)


if __name__ == "__main__":
    unittest.main()
