"""N2b 0.2.9 装配与初态检查回归（`EC-NEXT-N2B-ASSEMBLY-PREVIEW / 2026-12-07-v1`）。

细则：[round363/detail.md](../../../reports/codex/TASK-00-15/20261207-round363/detail.md)。

覆盖：
- **样例**：随产品目录、`0.2.9`、`black` 已移出 `document.definitions`，
  `left/right` 仍 `definitionId=black`、`cost=3`、`right.home` 显式 `null`；
  配套包 `native-assembly-material`/revision 0/四依赖空/assets+files 空。
- **装配 `assemble_project`**：按精确 id 补回 `black`；同 id 同内容可共用、异内容拒并指位；
  素材/文件按精确 id/路径合并、冲突拒；快照非空依赖拒；非 0.2.9 拒且**不改版本**；
  **不改入参**、不留半成品、不把 `materialImports`/`format` 注入 document。
- **初态 `inspect_initial_state`**：真实 `build_package → compile_package(0.2.9) →
  initialize_match(两索引)`；从真实 state 读到 `cost=3`、`right.home=None`、
  `berth`/`depot` 的结构化 `LocationRef`、`regions`、`placements`；
  缺 `black` 时在**编译**阶段具名拒（`COMPILE-011` 悬空引用）。
- **窗口**：三个按钮可见；「装配并检查初态」只在 0.2.9 启用；
  检查**不改** applied/path/dirty；工程更换/快照更新后结果**过期清空**。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import copy
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


def _rebuilt(snapshot: dict) -> dict:
    """按 snapshot 当前内容重算 contentDigest，使其仍是**合法**快照。"""
    probe = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": snapshot["packageId"], "revision": snapshot["revision"],
        "materials": snapshot["materials"], "assets": snapshot["assets"],
        "files": snapshot["files"], "dependencies": snapshot["dependencies"],
    }
    fresh = md._deep_copy(snapshot)
    fresh["contentDigest"] = md.identity_of(probe)
    return fresh


class SampleTests(unittest.TestCase):
    """随包样例的形状。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()

    def test_samples_ship_inside_product_tree(self) -> None:
        self.assertTrue(ra.ASSEMBLY_EXAMPLE.is_file())
        self.assertTrue(ra.MATERIAL_EXAMPLE.is_file())
        self.assertNotIn("reports", str(ra.ASSEMBLY_EXAMPLE).replace("\\", "/"),
                         "样例必须在产品目录，不能从 reports 运行期加载")

    def test_document_is_0_2_9(self) -> None:
        self.assertEqual(self.project["document"]["schemaVersion"], "0.2.9")

    def test_black_is_moved_out_of_document(self) -> None:
        ids = [one["id"] for one in self.project["document"]["definitions"]]
        self.assertNotIn("black", ids, "black 应已移到配套物料包")
        self.assertIn("route", ids)
        snapshot = self.project["materialImports"][0]
        self.assertEqual([one["id"] for one in snapshot["materials"]], ["black"])

    def test_cards_still_reference_black(self) -> None:
        cards = self.project["document"]["initialSetup"]["cards"]
        by_id = {card["id"]: card for card in cards}
        self.assertEqual(by_id["left"]["definitionId"], "black")
        self.assertEqual(by_id["right"]["definitionId"], "black")

    def test_cost_default_and_explicit_null(self) -> None:
        snapshot = self.project["materialImports"][0]
        body = snapshot["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(body["cost"]["default"], 3)
        cards = self.project["document"]["initialSetup"]["cards"]
        right = next(card for card in cards if card["id"] == "right")
        self.assertIn("home", right["values"], "home 键必须在")
        self.assertIsNone(right["values"]["home"], "显式 null 必须保留")

    def test_material_package_shape(self) -> None:
        package = json.loads(ra.load_sample_material_text())
        self.assertEqual(package["packageId"], "native-assembly-material")
        self.assertEqual(package["revision"], 0)
        self.assertEqual(package["assets"], [])
        self.assertEqual(package["files"], [])
        for key in ("methods", "markers", "events", "definitions"):
            self.assertEqual(package["dependencies"][key], [])

    def test_both_files_pass_formal_validation(self) -> None:
        self.assertEqual(rd.validate_rules_project(self.project), [])
        self.assertEqual(md.validate_material_package(
            json.loads(ra.load_sample_material_text())), [])


class AssembleTests(unittest.TestCase):
    """装配候选：精确合并、冲突拒、无副作用。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()

    def test_black_is_merged_back(self) -> None:
        result = ra.assemble_project(self.project)
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["id"] for one in result.document["definitions"]]
        self.assertIn("black", ids, "装配后必须补回 black")
        self.assertEqual(ids[-1], "black", "按快照顺序追加")

    def test_input_is_not_mutated(self) -> None:
        before = json.dumps(self.project, sort_keys=True)
        ra.assemble_project(self.project)
        self.assertEqual(json.dumps(self.project, sort_keys=True), before)

    def test_no_author_metadata_in_document(self) -> None:
        result = ra.assemble_project(self.project)
        self.assertTrue(result.ok, result.diagnostics)
        for forbidden in ("materialImports", "format", "formatVersion"):
            self.assertNotIn(forbidden, result.document,
                             "作者元数据不得注入游戏 document")

    def test_other_version_rejected_without_rewrite(self) -> None:
        other = copy.deepcopy(self.project)
        other["document"]["schemaVersion"] = "0.2.6"
        result = ra.assemble_project(other)
        self.assertFalse(result.ok)
        self.assertIsNone(result.document, "失败不留半成品")
        message = str(result.diagnostics[0])
        self.assertIn("0.2.9", message)
        self.assertIn("未改版本", message)
        self.assertEqual(other["document"]["schemaVersion"], "0.2.6",
                         "不许自动升级")

    def test_same_id_same_content_is_shared(self) -> None:
        route = next(one for one in self.project["document"]["definitions"]
                     if one["id"] == "route")
        same = copy.deepcopy(self.project)
        same["materialImports"][0]["materials"].append(
            {"id": "route", "kind": "material", "body": route["body"]})
        same["materialImports"][0] = _rebuilt(same["materialImports"][0])
        result = ra.assemble_project(same)
        self.assertTrue(result.ok, result.diagnostics)
        routes = [one for one in result.document["definitions"]
                  if one["id"] == "route"]
        self.assertEqual(len(routes), 1, "同 id 同内容应共用，不该重复追加")

    def test_same_id_different_content_rejected_with_location(self) -> None:
        conflict = copy.deepcopy(self.project)
        conflict["materialImports"][0]["materials"].append(
            {"id": "route", "kind": "material",
             "body": {"cardAttributes": {"sneaky": {"type": "integer",
                                                   "default": 1}}}})
        conflict["materialImports"][0] = _rebuilt(
            conflict["materialImports"][0])
        result = ra.assemble_project(conflict)
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("route", message)
        self.assertIn("内容不同", message)

    def test_non_empty_dependencies_rejected(self) -> None:
        dependency = copy.deepcopy(self.project)
        dependency["materialImports"][0]["dependencies"]["methods"] = ["m1"]
        dependency["materialImports"][0] = _rebuilt(
            dependency["materialImports"][0])
        result = ra.assemble_project(dependency)
        self.assertFalse(result.ok)
        self.assertIn("依赖", str(result.diagnostics[0]))

    def test_incompatible_type_rejected_by_validation(self) -> None:
        bad = copy.deepcopy(self.project)
        bad["materialImports"][0]["materials"][0]["body"]["cardAttributes"][
            "cost"] = {"type": "integer", "default": "七"}
        bad["materialImports"][0] = _rebuilt(bad["materialImports"][0])
        result = ra.assemble_project(bad)
        self.assertFalse(result.ok)
        self.assertIsNone(result.document)

    def test_asset_contents_is_populated_when_present(self) -> None:
        result = ra.assemble_project(self.project)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.asset_contents, {},
                         "本样例没有素材，映射应为空")


class InitialStateTests(unittest.TestCase):
    """真实编译 + 初始化读初态。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()

    def test_initial_state_shows_real_values(self) -> None:
        result = ra.inspect_initial_state(self.project)
        self.assertTrue(result.ok, result.diagnostics)
        cards = {card["id"]: card["fields"] for card in result.summary["cards"]}
        self.assertEqual(set(cards), {"left", "right"})
        self.assertEqual(cards["left"]["cost"], 3)
        self.assertEqual(cards["right"]["cost"], 3)

    def test_explicit_null_is_preserved(self) -> None:
        result = ra.inspect_initial_state(self.project)
        cards = {card["id"]: card["fields"] for card in result.summary["cards"]}
        self.assertIsNone(cards["right"]["home"],
                          "显式 null 必须保留，不能变成'没有这个值'")

    def test_location_refs_keep_structure(self) -> None:
        result = ra.inspect_initial_state(self.project)
        cards = {card["id"]: card["fields"] for card in result.summary["cards"]}
        depot = cards["left"]["depot"]
        self.assertIsInstance(depot, dict, "LocationRef 要按真实结构展开")
        self.assertEqual(depot["locationId"], "camp")
        self.assertEqual(depot["mapRef"]["instanceId"], "boardB")
        self.assertEqual(depot["mapRef"]["kind"], "map")

    def test_regions_and_placements(self) -> None:
        result = ra.inspect_initial_state(self.project)
        regions = result.summary["regions"]
        self.assertEqual(sorted(regions["table"]), ["left", "pawnA"])
        self.assertEqual(regions["discard"], ["right"])
        self.assertEqual(sorted(result.summary["placements"]),
                         ["left", "pawnA", "right"])

    def test_note_states_scope(self) -> None:
        result = ra.inspect_initial_state(self.project)
        self.assertIn("未运行回合", result.summary["note"])
        self.assertIn("未导出完整游戏包", result.summary["note"])

    def test_missing_black_fails_at_compile_stage(self) -> None:
        missing = copy.deepcopy(self.project)
        missing["materialImports"][0]["materials"] = []
        missing["materialImports"][0] = _rebuilt(missing["materialImports"][0])
        result = ra.inspect_initial_state(missing)
        self.assertFalse(result.ok)
        self.assertEqual(result.stage, "compile",
                         "缺定义要在编译阶段具名拒，不能造成功摘要")
        self.assertIn("black", str(result.diagnostics[0]))

    def test_check_does_not_modify_project(self) -> None:
        before = json.dumps(self.project, sort_keys=True)
        ra.inspect_initial_state(self.project)
        self.assertEqual(json.dumps(self.project, sort_keys=True), before)

    def test_cost_update_propagates_to_both_cards(self) -> None:
        """物料改 cost=7 另存新版 → 快照更新 → 两牌都变 7、home 仍 null。"""
        snapshot = self.project["materialImports"][0]
        package = {
            "format": "cardgame-material-package", "formatVersion": "1.0.0",
            "packageId": snapshot["packageId"], "revision": snapshot["revision"],
            "materials": md._deep_copy(snapshot["materials"]),
            "assets": md._deep_copy(snapshot["assets"]),
            "files": md._deep_copy(snapshot["files"]),
            "dependencies": md._deep_copy(snapshot["dependencies"]),
        }
        changed = md.apply_card_field_changes(package, "black", [
            md.FieldChange("set", "cost", "integer", integer_text="7")])
        self.assertTrue(changed.ok, changed.diagnostics)
        advanced = md.prepare_next_revision(changed.package)
        self.assertTrue(advanced.ok, advanced.diagnostics)
        updated = rd.update_material_snapshot(
            self.project, snapshot["importId"],
            json.dumps(advanced.package, ensure_ascii=False))
        self.assertEqual(updated.status, "updated", updated.diagnostics)

        document_before = json.dumps(self.project["document"], sort_keys=True)
        result = ra.inspect_initial_state(updated.project)
        self.assertTrue(result.ok, result.diagnostics)
        cards = {card["id"]: card["fields"] for card in result.summary["cards"]}
        self.assertEqual(cards["left"]["cost"], 7)
        self.assertEqual(cards["right"]["cost"], 7, "两张牌都要继承新值")
        self.assertIsNone(cards["right"]["home"])
        self.assertEqual(
            json.dumps(updated.project["document"], sort_keys=True),
            document_before, "更新快照不许改 document")


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        self._question = QMessageBox.question
        self._save = QFileDialog.getSaveFileName
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        self.saves: list[str] = []
        QFileDialog.getSaveFileName = staticmethod(
            lambda *a, **k: (self.saves.pop(0) if self.saves else "", ""))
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
        QFileDialog.getSaveFileName = self._save
        QMessageBox.question = self._question

    def make_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window


class AssemblyWindowTests(_QtCase):
    """窗口：按钮可见、只允许 0.2.9、检查只读、结果过期。"""

    def test_three_buttons_visible(self) -> None:
        from PySide6.QtWidgets import QPushButton
        window = self.make_window()
        texts = [button.text() for button in window.findChildren(QPushButton)]
        for expected in ("新建可试玩样例", "保存配套物料样例…",
                         "检查开局"):
            self.assertIn(expected, texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.assembly_check_button.parent())

    def test_check_disabled_without_project(self) -> None:
        window = self.make_window()
        self.assertFalse(window.assembly_check_button.isEnabled(),
                         "没有工程时不许点检查")

    def test_new_sample_enables_check(self) -> None:
        window = self.make_window()
        self.assertTrue(window.new_assembly_sample())
        self.assertEqual(window.applied["document"]["schemaVersion"], "0.2.9")
        self.assertTrue(window.assembly_check_button.isEnabled())

    def test_check_shows_real_result_and_changes_nothing(self) -> None:
        window = self.make_window()
        window.new_assembly_sample()
        before = json.dumps(window.applied, sort_keys=True)
        dirty_before = window._unsaved_changes
        path_before = window.path
        self.assertTrue(window.run_assembly_check(), window.status_label.text())
        text = window.assembly_view.toPlainText()
        self.assertIn("cost=3", text)
        self.assertIn("native-preview", text)
        self.assertIn("未运行回合", text)
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "检查不许改工程")
        self.assertEqual(window._unsaved_changes, dirty_before)
        self.assertEqual(window.path, path_before)

    def test_zero_one_sample_disables_check(self) -> None:
        window = self.make_window()
        window.new_project()          # 0.1.0 空样例
        self.application.processEvents()
        self.assertFalse(window.assembly_check_button.isEnabled())
        self.assertFalse(window.run_assembly_check(), "非 0.2.9 必须拒")

    def test_result_expires_after_project_change(self) -> None:
        window = self.make_window()
        window.new_assembly_sample()
        self.assertTrue(window.run_assembly_check())
        self.assertTrue(window.assembly_view.toPlainText())
        window._unsaved_changes = False
        window.new_project()          # 换工程
        self.application.processEvents()
        self.assertEqual(window.assembly_view.toPlainText(), "",
                         "换工程后不许留着上次的通过结果")
        self.assertIn("重新", window.assembly_label.text())

    def test_save_material_sample_writes_file(self) -> None:
        import tempfile
        import shutil
        window = self.make_window()
        window.new_assembly_sample()
        directory = Path(tempfile.mkdtemp(prefix="asmsample_"))
        try:
            target = directory / "配套 物料.json"
            self.saves.append(str(target))
            self.assertTrue(window.save_material_sample())
            self.assertTrue(target.exists())
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(payload["packageId"], "native-assembly-material")
            self.assertEqual(md.validate_material_package(payload), [])
        finally:
            shutil.rmtree(directory, ignore_errors=True)


class IncludeDependenciesTests(unittest.TestCase):
    """M032-EXPORT-C444 第 1 点：`include_dependencies` 的两条路径。

    默认 `False` 必须**保持** M008 已签的 0.2.9 初态样例入口及其非空依赖原行为；
    完整模式先解析依赖再装配，失败按**来源路径**给诊断。
    """

    def _with_dependency(self, project: dict, pending: list) -> dict:
        """构造一个**带未解析依赖**的槽，并用校验自己的口径重算摘要。

        手改 `dependencies` 会让 `contentDigest` 对不上、校验先挂，测不到依赖分支；
        所以按 `_snapshot_as_package` + `md.identity_of` 这套**同一口径**补摘要。
        """
        from native_author import material_document as md
        from native_author import rules_document as rd
        changed = json.loads(json.dumps(project))
        slot = changed["materialImports"][0]
        # 四类依赖键都是**必需属性**，缺一个契约就拒
        full = {"methods": [], "markers": [], "events": [],
                "definitions": list(pending)}
        slot["dependencies"] = full
        package = rd._snapshot_as_package(
            slot, rd._read_geometry_version(changed)
            if hasattr(rd, "_read_geometry_version") else "1.0.0")
        slot["contentDigest"] = md.identity_of(package)
        return changed

    def test_default_keeps_rejecting_pending_dependencies(self) -> None:
        """默认模式：含未解析依赖的槽仍然**拒绝**（原行为不变）。"""
        from native_author import rules_assembly as ra
        project = self._with_dependency(ra.load_sample_project(),
                                        ["shared-card"])
        result = ra.assemble_project(project)
        self.assertFalse(result.ok)
        joined = " ".join(str(one.message) for one in result.diagnostics)
        self.assertIn("尚未解析的依赖", joined)

    def test_full_mode_resolves_then_assembles(self) -> None:
        """完整模式：依赖能解析掉就不再以"未解析"拒绝。"""
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertTrue(result.ok, result.diagnostics)
        joined = " ".join(str(one.message) for one in result.diagnostics)
        self.assertNotIn("尚未解析的依赖", joined)

    def test_full_mode_reports_unresolvable_dependency(self) -> None:
        """真解析不掉的依赖 → 按**来源路径**给诊断，不导出半个包。"""
        from native_author import rules_assembly as ra
        project = self._with_dependency(ra.load_sample_project(),
                                        ["no-such-definition-anywhere"])
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertFalse(result.ok)
        self.assertTrue(result.diagnostics)
        paths = " ".join(str(one.path) for one in result.diagnostics)
        self.assertIn("materialImports[0]", paths, "要指到具体槽")

    def test_full_mode_result_has_asset_contents(self) -> None:
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertIsInstance(result.asset_contents, dict)

    def test_default_signature_unchanged(self) -> None:
        """`include_dependencies` 是**仅关键字**且默认 `False`。"""
        import inspect
        from native_author import rules_assembly as ra
        signature = inspect.signature(ra.assemble_project)
        parameter = signature.parameters["include_dependencies"]
        self.assertEqual(parameter.default, False)
        self.assertEqual(parameter.kind, inspect.Parameter.KEYWORD_ONLY)

    def test_full_mode_does_not_mutate_input(self) -> None:
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        before = json.dumps(project, sort_keys=True)
        ra.assemble_project(project, include_dependencies=True)
        self.assertEqual(json.dumps(project, sort_keys=True), before,
                         "装配只在副本上做")


class C465DependencyDeclarationTests(unittest.TestCase):
    """C465：`dependencies` 数组是**快照声明**，非空并不表示未解析。

    C465 原文：「`assemble_project(project, include_dependencies=True)` 已通过
    `resolve_dependencies` 查明 route 的来源；dependencies 数组是快照声明，
    非空并不表示未解析。逐槽检查成功后继续合并，移除完整模式下后续两处
    「数组非空」拒绝，保留原数组、摘要及入参；缺源仍按原始依赖项路径返回。
    默认样例模式维持原约定。」
    """

    def _reseal(self, project: dict) -> dict:
        """改过快照内容就要重算 `contentDigest`，否则工程本身不合法。"""
        from native_author import material_document as md
        from native_author import rules_document as rd
        slot = project["materialImports"][0]
        slot["contentDigest"] = md.identity_of(
            rd._snapshot_as_package(slot, rd._read_geometry_version(project)))
        return project

    def _project_with_declared_route(self) -> dict:
        """保留一条**能解析**的依赖声明（原文里有该定义）。"""
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        existing = str((project["document"].get("definitions") or [{}])[0]
                       .get("id"))
        slot = project["materialImports"][0]
        slot.setdefault("dependencies", {})["definitions"] = [existing]
        return self._reseal(project)

    def test_declared_but_resolvable_dependencies_do_not_block_full_mode(self) -> None:
        """声明数组非空、但来源确实存在 → 完整模式必须放行（原会误拒）。"""
        from native_author import rules_assembly as ra
        project = self._project_with_declared_route()
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertTrue(result.ok,
                        "声明非空但已解析，不该再以「未解析」拒绝："
                        + " ".join(str(one) for one in result.diagnostics))
        # 原数组、摘要与入参都保留
        self.assertTrue(project["materialImports"][0]["dependencies"]
                        .get("definitions"), "入参的声明数组不许被改动")

    def test_missing_source_still_reported_by_original_path(self) -> None:
        """缺源仍按**原始依赖项路径**报出（不能因为放开就静默）。"""
        from native_author import rules_assembly as ra
        project = ra.load_sample_project()
        slot = project["materialImports"][0]
        slot.setdefault("dependencies", {})["definitions"] = ["c465_missing"]
        project = self._reseal(project)
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertFalse(result.ok, "缺源必须拒绝")
        joined = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("dependencies.definitions[0]", joined,
                      f"要指到原始依赖项路径：{joined[:160]}")

    def test_empty_new_project_assembles_in_full_mode(self) -> None:
        """新建的空槽工程（0.1.0）在完整模式下要能装配，不强制升级到 0.2.9。"""
        from native_author import rules_document as rd
        from native_author import rules_assembly as ra
        project = rd.new_rules_project()
        self.assertFalse(rd.validate_rules_project(project),
                         "新建工程本身应合法")
        result = ra.assemble_project(project, include_dependencies=True)
        self.assertTrue(result.ok,
                        "空槽工程应能完整装配："
                        + " ".join(str(one) for one in result.diagnostics))
        self.assertIsNotNone(result.document)

    def test_empty_project_still_rejected_in_default_mode(self) -> None:
        """默认样例模式维持原约定：没有快照就拒绝。"""
        from native_author import rules_document as rd
        from native_author import rules_assembly as ra
        result = ra.assemble_project(rd.new_rules_project())
        self.assertFalse(result.ok, "默认模式没有快照应拒绝")


if __name__ == "__main__":
    unittest.main()
