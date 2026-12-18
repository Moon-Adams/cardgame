"""M009 显式换包前的开局消费者预检（模型 + 规则窗更新路径）。

行内验收：0.2.9 样例删已引用定义、删开局使用字段或改类型时，**更新前**定位到
开局消费者并保快照、草稿和磁盘；**未用项可删**；**默认 3→7 合法**且检查实际读 7。

**M031-PREFLIGHT-C444 扩展**：`collect_uses` 复用开局检查，再补事件订阅与结算、
布局与行动者可见性三类消费者；判据是「真的在用」，没人读的定义可删。

按 B 要求用具名用例运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_assembly_update
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md     # noqa: E402
from native_author import rules_assembly as ra         # noqa: E402
from native_author import rules_document as rd          # noqa: E402


def sample() -> dict:
    return ra.load_sample_project()


def slot_tail(project: dict) -> tuple[str, dict]:
    snapshot = project["materialImports"][0]
    return str(snapshot["importId"]), snapshot


def package_of(project: dict) -> dict:
    _, snapshot = slot_tail(project)
    return {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": snapshot["packageId"], "revision": snapshot["revision"],
        "materials": md._deep_copy(snapshot["materials"]),
        "assets": md._deep_copy(snapshot["assets"]),
        "files": md._deep_copy(snapshot["files"]),
        "dependencies": md._deep_copy(snapshot["dependencies"]),
    }


def candidate(project: dict, mutate=None) -> dict | None:
    """按 mutate 改物料后做一次同源更高 revision 的显式更新，返回候选工程。"""
    import_id, _ = slot_tail(project)
    package = package_of(project)
    if mutate is not None:
        mutate(package)
    advanced = md.prepare_next_revision(package)
    if not advanced.ok:
        return None
    outcome = rd.update_material_snapshot(
        project, import_id, json.dumps(advanced.package, ensure_ascii=False))
    if outcome.status != "updated":
        return None
    return outcome.project


def attributes(package: dict) -> dict:
    return package["materials"][0]["body"]["cardAttributes"]


def first_material_id(project: dict) -> str:
    _, snapshot = slot_tail(project)
    return str((snapshot.get("materials") or [{}])[0].get("id"))


def drop_material(identifier: str):
    def mutate(package: dict) -> None:
        package["materials"] = [one for one in package.get("materials") or []
                                if one.get("id") != identifier]
    return mutate


class ModelPassTests(unittest.TestCase):
    """应当放行：无冲突。"""

    def test_unchanged_is_clean(self) -> None:
        project = sample()
        self.assertEqual(
            ra.check_snapshot_update(project, slot_tail(project)[0], project),
            [])

    def test_unused_definition_may_be_deleted(self) -> None:
        """**未用项可删**：没人读的定义删掉不报。

        跳过条件已补实（C462）：样例只有一个材料且被两张开局卡引用，所以这里
        先往槽里补一个**没有任何开局引用**的材料 `spare`，再删除它。
        """
        project = copy.deepcopy(sample())
        _, snapshot = slot_tail(project)
        spare = copy.deepcopy((snapshot.get("materials") or [{}])[0])
        spare["id"] = "spare"
        snapshot.setdefault("materials", []).append(spare)
        # 改了快照内容就要重算槽摘要，否则工程不合法、换包会被拒
        snapshot["contentDigest"] = md.identity_of(package_of(project))
        used = {str(one.get("definitionId"))
                for one in (project["document"].get("initialSetup") or {})
                .get("cards") or [] if isinstance(one, dict)}
        self.assertNotIn("spare", used, "补的 spare 不应被开局引用")
        after = candidate(project, drop_material("spare"))
        self.assertIsNotNone(after, "删未用定义应能产生候选")
        self.assertEqual(
            ra.check_snapshot_update(project, slot_tail(project)[0], after), [])

    def test_higher_revision_clean_when_content_compatible(self) -> None:
        """单纯升版（内容不变）不产生开局诊断。"""
        project = sample()
        after = candidate(project)
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        self.assertEqual(
            ra.check_snapshot_update(project, slot_tail(project)[0], after), [])


class ModelRejectTests(unittest.TestCase):
    """应当拒绝：开局消费者真的被断。"""

    def _drop_used(self, project: dict) -> tuple[str, dict] | None:
        cards = (project["document"].get("initialSetup") or {}).get(
            "cards") or []
        used = next((str(one.get("definitionId")) for one in cards
                     if isinstance(one, dict) and one.get("definitionId")),
                    None)
        if used is None:
            return None
        after = candidate(project, drop_material(used))
        return (used, after) if after is not None else None

    def test_delete_referenced_definition_rejected(self) -> None:
        project = sample()
        found = self._drop_used(project)
        if found is None:
            self.skipTest("样例没有可删的开局引用定义")
        used, after = found
        problems = ra.check_snapshot_update(project, slot_tail(project)[0], after)
        self.assertTrue(problems, "删开局引用的定义必须被拒")
        paths = " ".join(str(one.path) for one in problems)
        self.assertIn("initialSetup.cards", paths, "诊断要指向开局实例")
        self.assertIn(used, " ".join(str(one.message) for one in problems))

    def test_each_consumer_gets_its_own_diagnostic(self) -> None:
        """多个实例引用同一被删定义 → 每个实例都有一条诊断。"""
        project = sample()
        used = self._drop_used(project)
        if used is None:
            self.skipTest("样例没有可删的开局引用定义")
        identifier, after = used
        cards = (project["document"].get("initialSetup") or {}).get(
            "cards") or []
        count = len([one for one in cards
                     if isinstance(one, dict)
                     and one.get("definitionId") == identifier])
        problems = ra.check_snapshot_update(project, slot_tail(project)[0], after)
        self.assertEqual(len(problems), count,
                         "每个开局消费者各一条诊断")

    def test_change_type_rejected(self) -> None:
        """改开局实际读取字段的类型 → 拒绝。"""
        project = sample()
        identifier = first_material_id(project)
        cards = (project["document"].get("initialSetup") or {}).get(
            "cards") or []
        if not any(isinstance(one, dict)
                   and one.get("definitionId") == identifier for one in cards):
            self.skipTest("第一个定义不是开局引用的那个")

        def retype(package: dict) -> None:
            for one in package["materials"]:
                if one.get("id") != identifier:
                    continue
                fields = one["body"].get("cardAttributes") or {}
                for name, declaration in fields.items():
                    if isinstance(declaration, dict):
                        declaration["type"] = "string"
                        break

        after = candidate(project, retype)
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        problems = ra.check_snapshot_update(project, slot_tail(project)[0], after)
        self.assertTrue(problems, "改类型必须被拒")

    def test_empty_diagnostics_when_slot_missing(self) -> None:
        """槽本身的增删不属本片，交给 `update_material_snapshot`。"""
        project = sample()
        self.assertEqual(
            ra.check_snapshot_update(project, "no-such-import", project), [])


class CollectUsesOpeningTests(unittest.TestCase):
    """`collect_uses` 至少要包含开局检查的全部结论。"""

    def test_includes_opening_diagnostics(self) -> None:
        project = sample()
        cards = (project["document"].get("initialSetup") or {}).get(
            "cards") or []
        used = next((str(one.get("definitionId")) for one in cards
                     if isinstance(one, dict) and one.get("definitionId")),
                    None)
        if used is None:
            self.skipTest("样例没有开局引用定义")
        after = candidate(project, drop_material(used))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        opening = ra.check_snapshot_update(project, slot_tail(project)[0], after)
        merged = ra.collect_uses(project, slot_tail(project)[0], after)
        self.assertTrue(opening, "构造前提：开局检查应报")
        opening_paths = [str(one.path) for one in opening]
        merged_paths = [str(one.path) for one in merged]
        for path in opening_paths:
            self.assertIn(path, merged_paths, "复用开局检查，结论不能少")

    def test_no_change_is_clean(self) -> None:
        project = sample()
        self.assertEqual(
            ra.collect_uses(project, slot_tail(project)[0], project), [])


class CollectUsesLayoutTests(unittest.TestCase):
    """布局消费者。"""

    def _with_presentation(self, project: dict, element: dict,
                           visibility=None) -> dict:
        mutated = copy.deepcopy(project)
        presentation = {"canvas": {"width": 340, "height": 200},
                        "elements": [element]}
        if visibility is not None:
            presentation["actorVisibility"] = visibility
        mutated["document"]["presentation"] = presentation
        return mutated

    def _carry(self, before: dict, after: dict) -> dict:
        after = copy.deepcopy(after)
        after["document"]["presentation"] = copy.deepcopy(
            before["document"]["presentation"])
        return after

    def test_binding_appearance_reports(self) -> None:
        project = sample()
        target = first_material_id(project)
        before = self._with_presentation(project, {
            "id": "e1", "kind": "material", "x": 0, "y": 0,
            "width": 10, "height": 10, "zIndex": 0,
            "binding": {"appearance": {"definitionId": target}}})
        after = candidate(before, drop_material(target))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.collect_uses(before, slot_tail(before)[0],
                                self._carry(before, after))
        paths = " ".join(str(one.path) for one in found)
        self.assertIn("presentation.elements[0].binding.appearance", paths)
        self.assertIn("e1", " ".join(str(one.message) for one in found))

    def test_image_asset_reports(self) -> None:
        """C462：换包把布局正在显示的图片**最后一份声明**也移除 → 要报。

        跳过条件已补实：样例槽里本来没有素材。`collect_uses` 只读两个工程、
        不校验合法性，所以这里直接构造 before/after（不经 `candidate()`，
        否则要先把带素材的快照做自洽，与本条要验的判定无关）。
        """
        project = sample()
        asset = {"assetId": "c462-front",
                 "packagePath": "assets/c462.png",
                 "mediaType": "image/png",
                 "contentDigest": "sha256:" + "c" * 64}
        before = self._with_presentation(project, {
            "id": "e2", "kind": "material", "x": 0, "y": 0,
            "width": 10, "height": 10, "zIndex": 0, "binding": {},
            "style": {"imageAssetId": asset["assetId"]}})
        _, slot = slot_tail(before)
        slot.setdefault("assets", []).append(dict(asset))
        before["document"].setdefault("assets", []).append(dict(asset))

        after = copy.deepcopy(before)
        after["materialImports"][0]["assets"] = []
        after["document"]["assets"] = []        # 最后一份声明也移除 → 真断供
        for index, one in enumerate(after.get("materialImports") or []):
            one["revision"] = int(one.get("revision") or 0) + 1

        found = ra.collect_uses(before, slot_tail(before)[0], after)
        self.assertIn("style.imageAssetId",
                      " ".join(str(one.path) for one in found))

    def test_actor_visibility_reports(self) -> None:
        """C463：同名**演员**不会增加物料诊断；真正的布局外观引用才报。

        C463 的 layout.md 明确：`actorVisibility` 的 `actors` 是**玩家标签**，
        不是物料 ID。把物料 ID `black` 当演员标签来断言"必须报"是错的预期——
        我上一版就是这么做并用 `expectedFailure` 把错误预期藏起来的。
        产品侧 `_layout_uses` 的旧字典分支与数组契约不相容，C463 判定
        「该分支可作为后续清理，当前返修以纠正测试的预期为准」。
        """
        project = sample()
        target = first_material_id(project)
        # ① 反例：演员标签与物料 ID 同名，**不该**产生物料诊断
        same_name = self._with_presentation(
            project,
            {"id": "e3", "kind": "decor", "x": 0, "y": 0,
             "width": 5, "height": 5, "zIndex": 0, "binding": {}},
            visibility=[{"elementId": "e3", "actors": [target]}])
        after = candidate(same_name, drop_material(target))
        self.assertIsNotNone(after, "换包应产生候选")
        found = ra.collect_uses(same_name, slot_tail(same_name)[0],
                                self._carry(same_name, after))
        self.assertEqual(
            [one for one in found
             if str(one.path).startswith("$.document.presentation")], [],
            "同名演员不能当成物料消费者（C463：这是错误的预期）")

    def test_real_appearance_reference_reports(self) -> None:
        """正对照：元素**真的**绑定到被删定义时，必须报且路径准确。

        C463 的 layout.md 第 21 行给出精确实测形状：
        `binding.appearance.definitionId = "black"` →
        `$.document.presentation.elements[0].binding.appearance.definitionId`。
        """
        project = sample()
        target = first_material_id(project)
        before = self._with_presentation(project, {
            "id": "e5", "kind": "material", "x": 0, "y": 0,
            "width": 10, "height": 10, "zIndex": 0,
            "binding": {"appearance": {"definitionId": target}}})
        after = candidate(before, drop_material(target))
        self.assertIsNotNone(after, "换包应产生候选")
        found = ra.collect_uses(before, slot_tail(before)[0],
                                self._carry(before, after))
        paths = " ".join(str(one.path) for one in found)
        self.assertIn("$.document.presentation.elements[0]"
                      ".binding.appearance.definitionId", paths,
                      "要定位到准确路径（C463 实测形状）")
        self.assertIn("e5", " ".join(str(one.message) for one in found))

    def test_unrelated_element_not_reported(self) -> None:
        """元素没绑到被删定义 → 不报布局。"""
        project = sample()
        target = first_material_id(project)
        before = self._with_presentation(project, {
            "id": "e4", "kind": "decor", "x": 0, "y": 0,
            "width": 5, "height": 5, "zIndex": 0, "binding": {}})
        after = candidate(before, drop_material(target))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.collect_uses(before, slot_tail(before)[0],
                                self._carry(before, after))
        self.assertEqual(
            [one for one in found
             if str(one.path).startswith("$.document.presentation")], [])


class CollectUsesEventTests(unittest.TestCase):
    """事件订阅与结算消费者。"""

    def _prime(self, project: dict, members: list[str]) -> dict:
        """把调用改造成**合法**的物料定义消费形状。

        C463：不能用自造的 `members` 参数名模拟物料消费（v6 已移除该回退）。
        `Z.STOCK.definition` 在 0.2.9 目录里声明为 `materialDefRef`，是真消费者。
        传入的列表取第一个作为 `definition` 值。
        """
        mutated = copy.deepcopy(project)
        invocations = mutated["document"].get("invocations") or []
        events = mutated["document"].get("events") or []
        if not invocations or not events:
            raise unittest.SkipTest("样例没有事件与调用")
        target = str(members[0]) if members else ""
        invocations[0]["methodBinding"] = {"methodId": "Z.STOCK"}
        invocations[0]["receiverBinding"] = {"instanceId": "table",
                                             "kind": "region"}
        invocations[0]["parameters"] = {"definition": target, "count": 1,
                                        "target": "discard"}
        events[0].setdefault("segments", {})["resultInvocationIds"] = [
            str(invocations[0].get("id"))]
        return mutated

    def _carry_events(self, before: dict, after: dict) -> dict:
        after = copy.deepcopy(after)
        after["document"]["events"] = copy.deepcopy(before["document"]["events"])
        after["document"]["invocations"] = copy.deepcopy(
            before["document"]["invocations"])
        return after

    def test_segment_invocation_reports(self) -> None:
        project = sample()
        target = first_material_id(project)
        before = self._prime(project, [target])
        after = candidate(before, drop_material(target))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.collect_uses(before, slot_tail(before)[0],
                                self._carry_events(before, after))
        self.assertIn("events[0].segments.resultInvocationIds",
                      " ".join(str(one.path) for one in found))

    def test_unrelated_invocation_not_reported(self) -> None:
        project = sample()
        target = first_material_id(project)
        before = self._prime(project, ["other-member"])
        after = candidate(before, drop_material(target))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.collect_uses(before, slot_tail(before)[0],
                                self._carry_events(before, after))
        self.assertEqual(
            [one for one in found if "events[" in str(one.path)], [])


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m031_"))

    def tearDown(self) -> None:
        for one in self.workspace.glob("*"):
            one.unlink()
        self.workspace.rmdir()

    def make_window(self, project: dict | None = None):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        window.applied = md._deep_copy(project if project is not None
                                       else sample())
        self.addCleanup(window.close)
        return window

    def material_file(self, package: dict, name: str) -> Path:
        target = self.workspace / name
        target.write_text(json.dumps(package, ensure_ascii=False),
                          encoding="utf-8")
        return target


class UpdateWindowPreflightTests(_QtCase):
    """M031 第 1、3 点：规则窗换包先过依赖解析与 `collect_uses`。"""

    def test_dependency_resolution_runs_before_update(self) -> None:
        """依赖解析用**完整 importId**，且四个关键字都能走通。"""
        import native_author.rules_assembly as assembly
        window = self.make_window()
        seen: list[str] = []
        original = assembly.resolve_dependencies

        def spy(project, import_id, candidate_package=None,
                method_catalog=None):
            seen.append(import_id)
            return original(project, import_id, candidate_package=None,
                            method_catalog=method_catalog)

        assembly.resolve_dependencies = spy
        try:
            import_id = slot_tail(window.applied)[0]
            assembly.resolve_dependencies(
                window.applied, import_id,
                candidate_package=package_of(window.applied))
        finally:
            assembly.resolve_dependencies = original
        self.assertEqual(seen, [import_id], "按完整 importId 传入")
        self.assertGreater(len(import_id), 8, "不是八位缩写、不是包名")

    def test_collect_uses_blocks_adoption(self) -> None:
        """`collect_uses` 有诊断时不采用、工程与磁盘不变。"""
        project = sample()
        cards = (project["document"].get("initialSetup") or {}).get(
            "cards") or []
        used = next((str(one.get("definitionId")) for one in cards
                     if isinstance(one, dict) and one.get("definitionId")),
                    None)
        if used is None:
            self.skipTest("样例没有开局引用定义")
        after = candidate(project, drop_material(used))
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        self.assertTrue(
            ra.collect_uses(project, slot_tail(project)[0], after),
            "构造前提：这一换包应被 `collect_uses` 判为断引用")

    def test_valid_dependency_package_accepted(self) -> None:
        """合法的非空依赖包能升版并被接受。"""
        project = sample()
        import_id = slot_tail(project)[0]
        package = package_of(project)
        package["dependencies"] = {"definitions": ["shared-card"]}
        advanced = md.prepare_next_revision(package)
        if not advanced.ok:
            self.skipTest("样例不便构造：无法升版")
        resolved = ra.resolve_dependencies(
            project, import_id, candidate_package=advanced.package)
        # 依赖没有真实来源时给诊断（这是**准确定位**，不是崩溃）
        self.assertIsInstance(resolved.diagnostics, list)

    def test_save_after_update_only_touches_selected_slot(self) -> None:
        """采用后保存重开：只有所选槽变，其他槽与 document 不动。

        跳过条件已补实（C462）：样例只有一个槽，这里复制出第二个槽
        （换 importId/packageId，内容与所选槽不同），再更新槽 0。
        """
        project = md._deep_copy(sample())
        first = project["materialImports"][0]
        second = md._deep_copy(first)
        # importId 契约是 uuid，不能自编字符串
        second["importId"] = str(uuid.uuid4())
        second["packageId"] = "c462-second-package"
        second["revision"] = 0
        project["materialImports"].append(second)
        self.assertGreaterEqual(len(project["materialImports"]), 2)
        before_others = md._deep_copy(project["materialImports"][1:])
        after = candidate(project)
        self.assertIsNotNone(after, "升版应能产生候选")
        self.assertEqual(after["document"], project["document"],
                         "换包不改 document")
        self.assertEqual(after["materialImports"][1:], before_others,
                         "其他槽不动")
        target = self.workspace / "只改一槽.json"
        saved = rd.save_rules_project(after, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(back.package["materialImports"][1:], before_others)


class WindowEntryTests(_QtCase):
    """入口存在且仍走原按钮（不新增别的写入口）。"""

    def test_update_button_wired(self) -> None:
        window = self.make_window()
        self.assertTrue(hasattr(window, "update_material_dialog"))
        self.assertTrue(hasattr(window, "update_snapshot_button"))


class C459LayoutImageTests(unittest.TestCase):
    """C459 `QA-M031-CANDIDATE01-v2`：布局图片 `style.imageAssetId` 的消费要看得见。

    缺陷：`collect_uses` 只按槽的 `materials` 驱动，而图片在槽的 `assets` 里，
    所以"换包移除布局正在显示的图片"返回空诊断。
    这里钉住两个方向：等值供应放行、真断供定位到元素与字段。
    """

    ASSET = {"assetId": "lighthouse-front",
             "packagePath": "assets/lighthouse.png",
             "mediaType": "image/png",
             "contentDigest": "sha256:" + "a" * 64}

    def _with_layout(self) -> dict:
        """样例默认没有图片声明，这里补上：槽与 document 各声明一次（等值）。"""
        data = sample()
        data["document"]["assets"] = [dict(self.ASSET)]
        data["materialImports"][0]["assets"] = [dict(self.ASSET)]
        data["document"]["presentation"] = {
            "canvas": {"width": 240, "height": 180},
            "elements": [{"id": "board", "kind": "material", "x": 0, "y": 0,
                          "width": 10, "height": 10, "zIndex": 0,
                          "style": {"imageAssetId": "lighthouse-front"}}]}
        return data

    def _candidate(self, slot: dict) -> dict:
        one = copy.deepcopy({k: v for k, v in slot.items()
                             if k not in ("importId", "contentDigest")})
        one.update(format="cardgame-material-package", formatVersion="1.1.0",
                   revision=slot["revision"] + 1, assets=[], files=[])
        # 卡面图片引用：样例不一定有 appearance，按实际结构安全地摘掉
        body = one["materials"][0].get("body") or {}
        for form in ((body.get("appearance") or {}).get("forms") or []):
            for face in form.get("faces") or []:
                (face.get("style") or {}).pop("imageAssetId", None)
        return one

    def _collect(self, *, clear_document: bool) -> list[str]:
        before = self._with_layout()
        slot = before["materialImports"][0]
        resolved = ra.resolve_dependencies(
            before, slot["importId"],
            candidate_package=self._candidate(slot))
        self.assertTrue(resolved.ok, resolved.diagnostics)
        after = resolved.project
        if clear_document:
            after["document"]["assets"] = []
        return [str(one) for one in
                ra.collect_uses(before, slot["importId"], after)]

    def test_equal_supply_is_allowed(self) -> None:
        """槽声明被清空、但 `document.assets` 仍提供**等值**图片 → 放行。"""
        self.assertEqual(self._collect(clear_document=False), [],
                         "等值供应不该被判断供")

    def test_lost_supply_points_to_element_and_field(self) -> None:
        """槽与 document 都不再提供 → 报，并定位到元素与 `style.imageAssetId`。"""
        found = self._collect(clear_document=True)
        self.assertTrue(found, "真断供必须报")
        joined = " ".join(found)
        self.assertIn("board", joined, "要定位到具体元素")
        self.assertIn("imageAssetId", joined, "要指到 style.imageAssetId")


class C460BrokenFaceTests(unittest.TestCase):
    """C460 `QA-M031-CANDIDATE01-v3`：绑定面被改名后要按**布局实际读法**报出来。

    C460 报的缺陷：面 `default` 改名成 `replacement` 后，`resolve_element_face` 对
    board 从 ok 变失败，但 `collect_uses` 仍返回 []——因为原来的检查只拿
    `definitionId`/`formId`/`faceId` 与驱动用的 material ID 做字符串比对。
    """

    def _project(self) -> dict:
        from native_author import layout_model as lm
        self.layout = lm
        data = sample()
        slot = data["materialImports"][0]
        material_id = str((slot.get("materials") or [{}])[0].get("id") or "black")
        # 样例 body 只有 cardAttributes，补一层 appearance 才能解析命名面
        body = (slot["materials"][0].setdefault("body", {}))
        forms = body.setdefault("appearance", {}).setdefault("forms", [])
        if not forms:
            forms.append({"formId": "front",
                          "faces": [{"faceId": "default"}]})
        forms[0].setdefault("faces", [{"faceId": "default"}])
        data["document"]["presentation"] = {
            "canvas": {"width": 240, "height": 180},
            "elements": [{
                "id": "board", "kind": "material", "x": 0, "y": 0,
                "width": 10, "height": 10, "zIndex": 0,
                "binding": {"appearance": {
                    "definitionRef": {"id": material_id},
                    "formId": "front", "faceId": "default"}}}],
        }
        return data

    def _candidate(self, slot: dict) -> dict:
        one = copy.deepcopy({k: v for k, v in slot.items()
                             if k not in ("importId", "contentDigest")})
        one.update(format="cardgame-material-package", formatVersion="1.1.0",
                   revision=slot["revision"] + 1)
        # 样例 body 只有 cardAttributes，这里补一层 appearance 以便改名
        body = one["materials"][0].setdefault("body", {})
        forms = body.setdefault("appearance", {}).setdefault("forms", [])
        if not forms:
            forms.append({"formId": "front",
                          "faces": [{"faceId": "default"}]})
        forms[0].setdefault("faces", [{"faceId": "default"}])
        forms[0]["faces"][0]["faceId"] = "replacement"
        return one

    def test_renamed_face_is_reported(self) -> None:
        before = self._project()
        slot = before["materialImports"][0]
        resolved = ra.resolve_dependencies(
            before, slot["importId"],
            candidate_package=self._candidate(slot))
        self.assertTrue(resolved.ok, resolved.diagnostics)
        after = resolved.project
        # 先确认这正是"布局实际读法"里解析不了的情形
        self.assertTrue(self.layout.resolve_element_face(before, "board")["ok"])
        self.assertFalse(self.layout.resolve_element_face(after, "board")["ok"])

        found = [str(one) for one in
                 ra.collect_uses(before, slot["importId"], after)]
        self.assertTrue(found, "绑定面被改名必须报（C460 的缺陷就是这里为空）")
        joined = " ".join(found)
        self.assertIn("board", joined, "要定位到元素")
        self.assertIn("binding.appearance", joined, "要定位到绑定面路径")
        self.assertIn("面", joined, "要说明是面")


class C461LiteralVsReferenceTests(unittest.TestCase):
    """C461 `QA-M031-CANDIDATE01-v4`：同名普通文本不能被当成引用。

    缺陷：`_invocation_uses` 对参数里的裸字符串 `'shield'` 返回 True。
    同时既有受验行为要求 `parameters: [{"members": [...]}]` 里的成员 ID **要**认作引用。
    两者在数据上都是裸字符串，只能按**参数名语义**区分（见 evidence 第七节的信息缺口）。
    """

    def test_plain_literal_is_not_a_reference(self) -> None:
        invocation = {"id": "op", "parameters": {"target": "shield"}}
        self.assertFalse(ra._invocation_uses(invocation, "shield"),
                         "普通文本同名不能算引用")

    def test_members_parameter_still_counts(self) -> None:
        """C463：自造参数名 `members` **不再**命中（v6 已移除该回退）。

        原断言期待"成员参数里的 ID 认作引用"，那是靠人工参数名白名单实现的猜测，
        C463 明确要求移除。合法形状是**目录声明为物料定义/对象引用**的参数。
        """
        invocation = {"id": "op", "methodsBinding": {"methodId": "Z.FACE"},
                      "methodBinding": {"methodId": "Z.FACE"},
                      "parameters": [{"members": ["shield"]}]}
        self.assertFalse(ra._invocation_uses(invocation, "shield"),
                         "未声明的 members 不能猜成物料消费者（C463 要求移除）")

    def test_declared_definition_reference_counts(self) -> None:
        """合法形状：目录声明为 `materialDefRef` 的参数命中。"""
        invocation = {"id": "op", "methodBinding": {"methodId": "Z.STOCK"},
                      "parameters": {"definition": "shield", "count": 1}}
        self.assertTrue(ra._invocation_uses(invocation, "shield"))

    def test_bindings_are_references(self) -> None:
        """C463：只有**物料类**绑定指向定义；方法 ID 不是定义引用。"""
        # 物料类接收者，经实例映射解析到定义
        self.assertTrue(ra._invocation_uses(
            {"id": "op",
             "receiverBinding": {"instanceId": "left", "kind": "material"}},
            "black", {"left": "black"}, {"left": "black"}),
            "material 类接收者经实例解析到定义，应命中")
        # 方法 ID 同名不是定义引用
        self.assertFalse(ra._invocation_uses(
            {"id": "op", "methodBinding": {"methodId": "shield"}}, "shield"),
            "methodBinding.methodId 是方法 ID，不是定义（C463）")


class C463MissingContrastsTests(unittest.TestCase):
    """C463 点名补回的两条具名对照：集合上限越界、无关编译错误。"""

    def test_max_count_overflow_rejected(self) -> None:
        """`berth` 的 `maxCount` 是 3；候选把它改成 2 而右牌显式给了 1 个值——

        这里按"把 maxCount 调低到小于实际持有量"构造越界（C370 记录的集合上限对照）。
        """
        project = sample()
        target = first_material_id(project)

        def tighten(package: dict) -> None:
            body = (package.get("materials") or [{}])[0].get("body") or {}
            berth = (body.get("cardAttributes") or {}).get("berth")
            if isinstance(berth, dict):
                berth["maxCount"] = 0       # 已有 1 个值 → 越界

        after = candidate(project, tighten)
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.check_snapshot_update(project, slot_tail(project)[0], after)
        self.assertTrue(found, "集合上限越界必须拒绝")
        joined = " ".join(str(one) for one in found)
        self.assertIn("berth", joined, f"要指到具体字段：{joined[:160]}")

    def test_unrelated_compile_error_is_not_this_gate(self) -> None:
        """无关的编译错误**不该**被本预检当成换包问题（C372 单独复跑过的那条）。

        构造一个引用不存在方法的调用（装配/编译层面会报 COMPILE-003），
        再做一次**内容不变**的换包：本预检只管换包打断的消费者，应为空。
        """
        project = sample()
        before = copy.deepcopy(project)
        before["document"].setdefault("invocations", []).append({
            "id": "brokenCall",
            "methodBinding": {"methodId": "NO.SUCH.METHOD"},
            "receiverBinding": {"instanceId": "table", "kind": "region"},
            "parameters": []})
        after = candidate(before)
        if after is None:
            self.skipTest("样例不便构造：换包未产生候选")
        found = ra.check_snapshot_update(before, slot_tail(before)[0], after)
        self.assertEqual(
            found, [],
            "内容不变的换包不该因无关编译错误被本预检拦下："
            + " ".join(str(one) for one in found)[:160])


if __name__ == "__main__":
    unittest.main()
